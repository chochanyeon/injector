"""Session lifecycle for the local agent CLI and MCP adapter."""
import argparse
from contextlib import ExitStack, contextmanager, nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from threading import Thread
import time
import uuid

import psutil

from . import runtime
from .observation import _plan_observation, _write_artifact
from .observation_contract import MAX_OBSERVATION_BYTES, read_document
from .registry import RegistryError, SourceProjectError, registry_path, source_project
from .sandbox_logs import container_logger, read as read_logs


ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = ("capabilities", "check", "start", "status", "logs", "verify", "stop", "reset")


def _now():
    return time.time()


def _read(path):
    try:
        return json.loads(runtime._state_io(lambda: path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None


def _write(path, result):
    temp = path.with_name(path.name + ".tmp")
    runtime._artifact_path(path.parent, temp)
    runtime._artifact_path(path.parent, path)
    with open(temp, "w", encoding="utf-8", opener=_private_file) as stream:
        json.dump(result, stream, ensure_ascii=False)
    runtime._state_io(lambda: temp.replace(path))


def _private_file(path, flags):
    return os.open(path, flags, 0o600)


class SandboxError(RegistryError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _diagnostic(error, default):
    result = {"code": getattr(error, "code", default), "message": str(error)}
    if isinstance(error, runtime.ExecutionRequirementError):
        if error.node is not None:
            result["node"] = error.node
        if error.port is not None:
            result["port"] = error.port
    return result


class Session:
    def __init__(self, session_id):
        if not isinstance(session_id, str) or not re.fullmatch(r"[0-9a-f]{32}", session_id):
            raise SandboxError("invalid_session", "expected a sandbox session ID")
        base = ROOT / ".local" / "sandboxes"
        self.id = session_id
        self.directory = base / session_id
        runtime._artifact_path(ROOT, self.directory / "status.json")
        self.state_path = self.directory / "status.json"
        self.state = _read(self.state_path)
        self.loggers = []
        self.injection_urls = None

    def update(self, **fields):
        self.state.update(fields, updatedAt=_now())
        _write(self.state_path, self.state)

    def log_path(self, node):
        path = self.directory / f"log-{node}.sqlite"
        runtime._artifact_path(self.directory, path)
        return path

    def emit(self, event):
        if "node" in event:
            self.state["nodes"][event["node"]]["phase"] = event["phase"]
        self.update(lastEvent=event)

    def set_engine(self, engine):
        self.update(engine=engine)

    def check_compose(self, config, service):
        # Names and default drivers must be determined by the unique Compose project.
        for kind in ("networks", "volumes"):
            for settings in (config.get(kind) or {}).values():
                settings = settings or {}
                if (settings.get("external") or settings.get("name") or settings.get("driver_opts")
                        or settings.get("driver") not in (None, "bridge" if kind == "networks" else "local")):
                    raise RegistryError(f"sandbox needs project-owned {kind} with the default driver")
        if service.get("container_name") or service.get("network_mode") or service.get("volumes_from"):
            raise RegistryError("sandbox needs an isolated Compose service")
        for mount in service.get("volumes") or ():
            if isinstance(mount, dict):
                kind, source = mount.get("type"), mount.get("source")
                if (kind == "tmpfs" or (kind == "volume" and (not source or source in (config.get("volumes") or {})))
                        or (kind == "bind" and mount.get("read_only") is True and not mount.get("bind"))):
                    continue
            else:
                parts = mount.rsplit(":", 2)
                if len(parts) == 1 or parts[0] in (config.get("volumes") or {}):
                    continue
                if len(parts) == 3 and parts[-1] == "ro":
                    continue
            raise RegistryError("sandbox requires a disposable volume or a read-only bind mount")

    @staticmethod
    def masks(settings):
        secret_key = re.compile(r"password|secret|token|credential", re.I)
        values = {value for channel, entries in (("env", settings.env), ("vmProperties", settings.vm_properties))
                  for key, value in entries.items()
                  if value and (" via environment/" in settings.origins[channel][key]
                                or secret_key.search(key))}

        def spring_values(value, key, sensitive):
            if isinstance(value, dict):
                for name, child in value.items():
                    spring_values(child, f"{key}.{name}", sensitive)
            elif isinstance(value, list):
                for child in value:
                    spring_values(child, key, sensitive)
            elif value is not None and (sensitive or secret_key.search(key)):
                values.add(value if isinstance(value, str) else json.dumps(value))

        for key, value in settings.spring_properties.items():
            spring_values(value, key, " via environment/" in settings.origins["springProperties"][key])
        return sorted({line for value in values for line in value.splitlines() if line}, key=len, reverse=True)

    def process_environment(self, node, settings, environment):
        data = self.directory / "data" / node
        runtime._artifact_path(self.directory, data)
        data.mkdir(parents=True, exist_ok=True)
        return {**environment, "INJECTOR_INTERNAL_LOG_MASKS": json.dumps(self.masks(settings)),
                "INJECTOR_SANDBOX_DATA": str(data)}

    def collect(self, node, container, settings):
        self.loggers.append(container_logger(self.log_path(node), container, os.environ, self.masks(settings)))
        anonymous = self.state["anonymousVolumes"]
        for mount in next(runtime._podman_inspect([container])).get("Mounts", []):
            if mount["Type"] == "volume":
                volume, = json.loads(runtime._podman(["volume", "inspect", mount["Name"]]))
                if volume.get("Anonymous") and volume.get("CreatedAt"):
                    anonymous[volume["Name"]] = volume["CreatedAt"]
                    self.update(anonymousVolumes=anonymous)


def _session(session_id, scope=None):
    session = Session(session_id)
    if not session.state or (scope and any(session.state["input"][key] != value for key, value in scope.items())):
        raise SandboxError("unknown_session", "sandbox session not found")
    return session


def _worker_alive(state):
    worker = state.get("worker")
    if not worker:
        return False
    try:
        process = psutil.Process(worker["pid"])
        return process.create_time() == worker["createdAt"] and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _status(session):
    state = {key: value for key, value in session.state.items()
             if key not in ("worker", "engine", "anonymousVolumes", "projects")}
    if state["status"] in ("queued", "starting") and not _worker_alive(session.state):
        state.update(status="failed", error={"code": "worker_exited", "message": "startup worker exited"})
    if state["status"] in ("ready", "debug-ready"):
        active = runtime._session(session.directory)
        if active is None:
            state["status"] = "interrupted"
        else:
            dead = []
            containers = None
            for resource in active["resources"]:
                if resource["type"] == "process":
                    if not _worker_alive({"worker": {"pid": resource["pid"], "createdAt": resource["created"]}}):
                        dead.append(resource["node"])
                else:
                    if containers is None:
                        if runtime._podman_identity() != session.state["engine"]:
                            raise SandboxError("engine_changed", "select the original Podman connection")
                        ids = runtime._podman(["ps", "-q", "--filter", "label=io.injector.session=" + session.id]).split()
                        containers = {item["Config"]["Labels"].get("io.injector.node")
                                      for item in runtime._podman_inspect(ids)}
                    if resource["node"] not in containers:
                        dead.append(resource["node"])
            if dead:
                state.update(status="degraded", affectedNodes=dead)
    return state


def _inputs(registry, target, profile, project, scenario, variant):
    try:
        root = source_project(project, registry=registry)
        if not root.is_dir():
            raise SourceProjectError("source project folder does not exist")
    except SourceProjectError as error:
        raise SandboxError("project_path", str(error)) from error
    return {"project": str(root), "registry": str(registry_path(root, registry)), "target": target, "profile": profile,
            "variants": runtime.parse_variants(variant or []), "scenario": str(Path(scenario).resolve()) if scenario else None}


def _launch_plan(session, spec):
    target = spec["target"]
    data, plan = runtime.select_plan(spec["project"], target, spec["profile"],
                                     registry=spec["registry"], variants=spec["variants"])
    nodes = {item["id"]: item for item in data["nodes"]}
    projects, state = set(), {}
    for step in plan["steps"]:
        node, runner = step["node"], step["runner"]
        if runner == "external":
            raise runtime.ExecutionRequirementError(node, "sandbox requires an owned workload, alias or group",
                                                     code="unmanaged_external")
        if runner == "intellij":
            if node != target:
                raise runtime.ExecutionRequirementError(node, "an IntelliJ dependency needs a process or Compose variant",
                                                         code="unsupported_runner")
            if spec["scenario"]:
                raise runtime.ExecutionRequirementError(node, "running a scenario requires a headless target variant",
                                                         code="unsupported_runner")
        variant = nodes[node]["variants"][step["variant"]]
        if runner == "compose":
            execution = variant["execution"]
            key = sha256(execution["projectName"].encode()).hexdigest()[:8]
            execution["projectName"] = f"injector-sbx-{session.id}-{key}"
            projects.add(execution["projectName"])
        state[node] = {"runner": runner, "variant": step["variant"], "phase": "pending",
                       "endpoints": {key: value["addresses"]["host"] for key, value in variant["endpoints"].items()
                                     if "host" in value["addresses"]}}
    try:
        observation = (_plan_observation(read_document(Path(spec["scenario"]), "scenario"), data, plan)
                       if spec["scenario"] else None)
    except (OSError, RegistryError, ValueError) as error:
        raise SandboxError("invalid_scenario", str(error)) from error
    session.plan = (data, plan)
    return state, sorted(projects), observation


def check(registry, target, profile=None, project=None, scenario=None, variant=None):
    spec = _inputs(registry, target, profile, project, scenario, variant)
    session = Session(uuid.uuid4().hex)
    _launch_plan(session, spec)
    data, plan = session.plan
    root = Path(spec["project"])
    prepared, _, _, _ = runtime._preflight(data, plan, root, target, spec["registry"], check_hosts=True, sandbox=session)
    runtime._compose_conflicts(prepared, None, root)
    runtime._check_launch_ports(prepared, None, session)
    return {"status": "ready", "project": str(root), "plan": plan}


def start(registry, target, profile=None, project=None, request_id=None, scenario=None, variant=None):
    spec = _inputs(registry, target, profile, project, scenario, variant)
    session_id = sha256(request_id.encode("utf-8")).hexdigest()[:32] if request_id else uuid.uuid4().hex
    session = Session(session_id)
    session.directory.mkdir(parents=True, exist_ok=True)
    with runtime._lock(session.directory):
        session.state = _read(session.state_path)
        if session.state:
            if session.state["input"] != spec:
                raise SandboxError("request_conflict", "request ID already identifies a different sandbox input")
            return _status(session)
        session.state = {"sessionId": session.id, "input": spec, "status": "queued", "nodes": {},
                         "projects": [], "anonymousVolumes": {}, "createdAt": _now()}
        flags = subprocess.DETACHED_PROCESS if os.name == "nt" else 0
        # The worker waits for admission to persist its PID before reading the request.
        try:
            worker = subprocess.Popen([sys.executable, str(ROOT / "injector.py"), "sandbox", "_worker", session.id],
                                      cwd=ROOT, creationflags=flags, start_new_session=os.name != "nt",
                                      stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            Thread(target=worker.wait, daemon=True).start()
            with worker.stdin:
                session.update(worker={"pid": worker.pid, "createdAt": psutil.Process(worker.pid).create_time()})
                worker.stdin.write(b"1")
        except (OSError, psutil.Error):
            session.update(status="failed", error={"code": "worker_start", "message": "could not start sandbox worker"})
        return _status(session)


def _worker(session_id):
    if sys.stdin.buffer.read(1) != b"1":
        return
    session = _session(session_id)
    spec = session.state["input"]
    try:
        with _launch_lock(session.directory, timeout=5):
            session.update(status="starting")
        nodes, projects, observation = _launch_plan(session, spec)
        data, plan = session.plan
        session.update(nodes=nodes, projects=projects, order=plan["order"])
        with (observation.proxy(data, plan) if observation is not None else nullcontext()) as urls:
            session.injection_urls = urls
            with _launch_lock(session.directory.parent, timeout=300):
                result = runtime.prepare(spec["project"], spec["target"], emit=session.emit, sandbox=session)
            session.update(status="debug-ready" if "runConfiguration" in result else "ready", result=result)
            if observation is not None:
                _await_verification(session, observation, plan)
        # Keep Podman log subprocess handles until their containers exit.
        for logger in session.loggers:
            logger.wait()
    except (RegistryError, OSError, ValueError, psutil.Error) as error:
        session.update(status="failed", error=_diagnostic(error, "startup_failed"))


@contextmanager
def _launch_lock(directory, timeout):
    deadline = time.monotonic() + timeout
    with ExitStack() as stack:
        while True:
            try:
                stack.enter_context(runtime._lock(directory))
                break
            except RegistryError:
                if time.monotonic() >= deadline:
                    raise SandboxError("busy", "another sandbox startup is still in progress")
                time.sleep(0.2)
        yield


def _await_verification(session, observation, plan):
    from verifier.compare_observations import compare_observations

    request = session.directory / "verify-request.json"
    while (session.directory / "session.json").is_file():
        if (pending := _read(request)) is None:
            time.sleep(0.2)
            continue
        try:
            with _launch_lock(session.directory, timeout=5):
                if not (session.directory / "session.json").is_file():
                    return
                baseline = read_document(Path(pending["baseline"]), "observation") if pending["baseline"] else None
                recording = observation.capture(plan)
                destination = session.directory / "observation.json"
                _write_artifact(destination, recording, limit=MAX_OBSERVATION_BYTES)
                if baseline is not None:
                    report = compare_observations(baseline, recording)
                elif recording.get("checks"):
                    report = compare_observations(recording, recording)
                else:
                    report = {"verdict": "INCONCLUSIVE", "reason": "a baseline is required for this observation"}
                path = session.directory / "report.json"
                _write_artifact(path, {**report, "observation": str(destination)})
                session.update(verification={"status": "complete", "verdict": report["verdict"],
                                             "report": str(path), "observation": str(destination),
                                             "baseline": pending["baseline"]})
        except (OSError, ValueError) as error:
            session.update(verification={"status": "failed", "error": str(error)})
        return


def verify(session, baseline=None):
    value = {"baseline": str(Path(baseline).resolve()) if baseline else None}
    with runtime._lock(session.directory):
        session = _session(session.id)
        if "verification" in session.state:
            original = _read(session.directory / "verify-request.json")
            if original != value:
                raise SandboxError("request_conflict", "this session has a verification for different inputs")
            return session.state["verification"]
        if (_status(session)["status"] != "ready" or not session.state["input"]["scenario"]
                or not _worker_alive(session.state)):
            raise SandboxError("verification_unavailable", "start a ready sandbox with a reviewed scenario")
        request = session.directory / "verify-request.json"
        existing = _read(request)
        if existing and existing != value:
            raise SandboxError("request_conflict", "a verification is already queued with different inputs")
        if not existing:
            _write(request, value)
        return {"status": "queued"}


def logs(session, node=None, cursor=None, limit=100, wait_ms=0):
    if not 1 <= limit <= 200 or not 0 <= wait_ms <= 5000:
        raise SandboxError("invalid_log_query", "use a log limit of 1–200 and wait of 0–5000 ms")
    nodes = list(session.state["nodes"]) if node is None else [node]
    if any(item not in session.state["nodes"] for item in nodes):
        raise SandboxError("unknown_node", "node is outside this sandbox")
    try:
        decoded = json.loads(cursor) if cursor else {"session": session.id, "offsets": {}}
        if not isinstance(decoded, dict) or decoded.get("session") != session.id:
            raise ValueError
        offsets = decoded.get("offsets")
        if (not isinstance(offsets, dict) or any(key not in nodes or type(value) is not int or value < 0
                                                for key, value in offsets.items())):
            raise ValueError
    except ValueError as error:
        raise SandboxError("invalid_cursor", "log cursor does not match this selection") from error
    deadline = time.monotonic() + wait_ms / 1000
    while True:
        records, expired, missing = [], [], []
        for name in nodes:
            path = session.log_path(name)
            if not path.is_file():
                missing.append(name)
            rows, truncated = read_logs(path, offsets.get(name, 0), limit)
            if truncated:
                expired.append(name)
            records.extend((when, name, seq, message) for seq, when, message in rows)
        if records or time.monotonic() >= deadline:
            break
        time.sleep(0.15)
    events = []
    size = 0
    for when, name, seq, message in sorted(records)[:limit]:
        size += len(message.encode("utf-8")) + 100
        if size > 65536:
            break
        offsets[name] = seq
        events.append({"time": when, "node": name, "stream": "combined", "text": message})
    return {"events": events, "cursor": json.dumps({"session": session.id, "offsets": offsets}, separators=(",", ":")),
            "expiredNodes": expired, "unavailableNodes": missing}


def _reset_resources(session):
    projects = session.state["projects"]
    objects = {"volumes": [], "networks": []}
    for kind in objects:
        for project in projects:
            command = "volume" if kind == "volumes" else "network"
            names = runtime._podman([command, "ls", "--format", "{{.Name}}", "--filter",
                                     "label=com.docker.compose.project=" + project])
            objects[kind].extend(name for name in names.splitlines() if name.startswith(project + "_"))
    for name, created in session.state["anonymousVolumes"].items():
        if name in runtime._podman(["volume", "ls", "-q", "--filter", "name=" + name]).splitlines():
            current, = json.loads(runtime._podman(["volume", "inspect", name]))
            if current.get("Anonymous") and current.get("CreatedAt") == created:
                objects["volumes"].append(name)
    return objects


def cleanup(session, *, reset=False, preview=False):
    with runtime._lock(session.directory):
        session = _session(session.id)
        if session.state["status"] in ("queued", "starting") and _worker_alive(session.state):
            raise SandboxError("busy", "startup is still in progress")
        if session.state["status"] == "reset" and not preview:
            return {"status": "reset", "errors": []}
        engine = session.state.get("engine")
        if engine is not None and runtime._podman_identity() != engine:
            raise SandboxError("engine_changed", "select the original Podman connection")
        objects = _reset_resources(session) if reset and engine else {"volumes": [], "networks": []}
        storage = session.directory / "data"
        runtime._artifact_path(session.directory, storage)
        active = runtime._session(session.directory) or {}
        if preview:
            return {"status": "preview", "resources": [item["node"] for item in active.get("resources", [])],
                    "scratch": str(storage) if storage.is_dir() else None, **objects}
        try:
            runtime._stop(session.directory, session.emit)
        except (RegistryError, OSError, psutil.Error) as error:
            failures = [{"kind": "workload", "message": str(error)}]
            session.update(status="cleanup_failed", cleanupErrors=failures)
            return {"status": "cleanup_failed", "errors": failures}
        failures = []
        if reset and storage.is_dir():
            try:
                shutil.rmtree(storage)
            except OSError:
                failures.append({"resource": str(storage), "kind": "scratch", "message": "scratch removal failed"})
        for kind, names in objects.items():
            command = "volume" if kind == "volumes" else "network"
            for name in names:
                try:
                    runtime._podman([command, "rm", name])
                except RegistryError as error:
                    failures.append({"resource": name, "kind": kind, "message": str(error)})
        if reset and engine:
            remaining = _reset_resources(session)
            if any(remaining.values()) and not failures:
                failures.append({"code": "resources_remain", **remaining})
        state = "cleanup_failed" if failures else "reset" if reset else "stopped"
        for node in session.state["nodes"].values():
            if node["runner"] in ("alias", "group"):
                node["phase"] = "stopped"
        session.update(status=state, cleanupErrors=failures)
        return {"status": state, "errors": failures}


def dispatch(operation, *, scope=None, **options):
    reply = {"schemaVersion": 1, "operation": operation}
    session_id = options.pop("session", None)
    if session_id is not None:
        reply["sessionId"] = session_id
    try:
        if operation == "capabilities":
            result = {"operations": OPERATIONS}
        elif operation == "check":
            result = check(**{**options, **(scope or {})})
        elif operation == "start":
            result = start(**{**options, **(scope or {})})
        else:
            session = _session(session_id, scope)
            if operation == "status":
                result = _status(session)
            elif operation == "logs":
                result = logs(session, **options)
            elif operation == "verify":
                result = verify(session, **options)
            else:
                result = cleanup(session, reset=operation == "reset", **options)
        return {**reply, **result}
    except (OSError, RegistryError, ValueError, sqlite3.Error, psutil.Error) as error:
        return {**reply, "status": "error", "error": _diagnostic(error, "invalid_plan" if operation == "check" else "runtime_error")}


def main(argv):
    if argv[:1] == ["_worker"] and len(argv) == 2:
        return _worker(argv[1])
    if argv[:1] == ["mcp"]:
        from .sandbox_mcp import main as mcp_main
        return mcp_main(argv[1:])
    if argv[:1] == ["broker"]:
        from .sandbox_broker import main as broker_main
        return broker_main(argv[1:])
    parser = argparse.ArgumentParser(prog="injector.py sandbox",
                                     epilog="MCP setup: sandbox broker --help and sandbox mcp --help")
    sub = parser.add_subparsers(dest="operation", required=True)
    sub.add_parser("capabilities")
    for operation in ("check", "start"):
        begin = sub.add_parser(operation)
        begin.add_argument("--registry", required=True)
        begin.add_argument("--target", required=True)
        for argument in ("--project", "--profile", "--scenario"):
            begin.add_argument(argument)
        begin.add_argument("--variant", action="append")
        if operation == "start":
            begin.add_argument("--request-id")
    for operation in ("status", "logs", "verify", "stop", "reset"):
        command = sub.add_parser(operation)
        command.add_argument("--session", required=True)
        if operation == "logs":
            command.add_argument("--node")
            command.add_argument("--cursor")
            command.add_argument("--limit", type=int, default=100)
            command.add_argument("--wait-ms", type=int, default=0)
        elif operation == "verify":
            command.add_argument("--baseline")
        elif operation == "reset":
            command.add_argument("--preview", action="store_true")
    options = vars(parser.parse_args(argv))
    result = dispatch(options.pop("operation"), **options)
    print(json.dumps(result, ensure_ascii=True))
    return int(result.get("status") in ("error", "failed", "cleanup_failed"))
