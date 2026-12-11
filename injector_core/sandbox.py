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

from . import runtime, sandbox_inventory
from .observation import _plan_observation, _write_artifact
from .observation_contract import MAX_OBSERVATION_BYTES, read_document
from .registry import (RegistryError, SourceProjectError, partitioned_runtime_directory, registry_path,
                       runtime_directory, source_project)
from .sandbox_logs import container_logger, read as read_logs


ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = ("capabilities", "check", "start", "restart", "restart-target", "cancel", "list", "doctor",
              "status", "logs", "verify", "stop", "reset")
STARTING = ("queued", "starting")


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


class StartupCancelled(Exception):
    pass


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

    @property
    def attempt(self):
        return (self.state or {}).get("attempt", 1)

    @property
    def attempt_directory(self):
        directory = self.directory if self.attempt == 1 else self.directory / f"attempt-{self.attempt}"
        runtime._artifact_path(self.directory, directory)
        return directory

    @property
    def cancel_path(self):
        return self.attempt_directory / "cancel.json"

    def check_cancel(self):
        if self.cancel_path.is_file():
            raise StartupCancelled()

    @contextmanager
    def control(self):
        directory = self.attempt_directory / "control"
        runtime._artifact_path(self.directory, directory)
        directory.mkdir(exist_ok=True)
        with _launch_lock(directory, timeout=5):
            yield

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
        previous = self.state.get("engine")
        if previous is not None and engine is not None and engine != previous:
            raise SandboxError("engine_changed", "select the Podman connection that owns this sandbox's data")
        if engine is not None:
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
    except psutil.AccessDenied:
        # A worker with unverifiable identity must not be replaced during startup.
        return psutil.pid_exists(worker["pid"])


def _status(session, inspection=None):
    state = {key: value for key, value in session.state.items()
             if key not in ("worker", "engine", "anonymousVolumes", "projects", "planFingerprint")}
    state.setdefault("attempt", 1)
    if state["status"] in STARTING:
        if not _worker_alive(session.state):
            latest = _read(session.state_path)
            if latest and latest != session.state:
                session.state = latest
                return _status(session)
            state.update(status="interrupted", error={"code": "worker_exited", "message": "startup worker exited"})
        elif session.cancel_path.is_file():
            state["status"] = "cancelling"
    if state["status"] in ("ready", "debug-ready"):
        active = runtime._session(session.directory)
        if active is None:
            state["status"] = "interrupted"
        elif active["id"] != session.id:
            state.update(status="interrupted", issues=[{"code": "manifest_identity_mismatch"}])
        else:
            resources, issues, _ = inspection or sandbox_inventory.inspect(session.id, active)
            expected = {node for node, info in state["nodes"].items() if info["runner"] in ("process", "compose")}
            dead = expected - {resource["node"] for resource in resources if resource["state"] == "running"}
            if dead or issues:
                state.update(status="degraded", affectedNodes=sorted(dead), issues=issues)
        if state["status"] == "ready" and state["input"]["scenario"] and not _worker_alive(session.state):
            state.update(status="degraded", issues=[{"code": "observation_worker_exited"}])
    return state


def _variant_ports(variant):
    if variant["execution"]["type"] in ("process", "compose"):
        return [{"protocol": "udp" if endpoint["protocol"] == "udp" else "tcp", **endpoint["addresses"]["host"]}
                for endpoint in variant["endpoints"].values() if "host" in endpoint["addresses"]]
    return []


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
                       "ports": _variant_ports(variant),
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


def _begin(session, mode):
    if "status" in session.state:
        _write(session.attempt_directory / "outcome.json", session.state)
    for key in ("worker", "lastEvent", "order", "result", "error", "cleanupErrors", "verification", "waitingForPort"):
        session.state.pop(key, None)
    attempt = session.attempt + 1 if "status" in session.state else 1
    session.state.update(status="queued", attempt=attempt, launchMode=mode)
    session.attempt_directory.mkdir(exist_ok=True)
    flags = subprocess.DETACHED_PROCESS if os.name == "nt" else 0
    # The worker waits for admission to persist its identity before reading the request.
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


def start(registry, target, profile=None, project=None, request_id=None, scenario=None, variant=None, retry=False):
    spec = _inputs(registry, target, profile, project, scenario, variant)
    if retry and not request_id:
        raise SandboxError("request_id_required", "retry requires the original request ID")
    session_id = sha256(request_id.encode("utf-8")).hexdigest()[:32] if request_id else uuid.uuid4().hex
    session = Session(session_id)
    if retry and not session.state:
        raise SandboxError("unknown_request", "no sandbox exists for this request ID")
    session.directory.mkdir(parents=True, exist_ok=True)
    # Reconnecting to a known request does not acquire the startup lock.
    if session.state and not retry:
        if session.state["input"] != spec:
            raise SandboxError("request_conflict", "request ID already identifies a different sandbox input")
        return _status(session)
    with runtime._lock(session.directory):
        session.state = _read(session.state_path)
        if session.state:
            if session.state["input"] != spec:
                raise SandboxError("request_conflict", "request ID already identifies a different sandbox input")
            if retry and _status(session)["status"] in ("failed", "cancelled", "interrupted"):
                return _begin(session, "full")
            return _status(session)
        if retry:
            raise SandboxError("unknown_request", "no sandbox exists for this request ID")
        session.state = {"sessionId": session.id, "input": spec, "nodes": {},
                         "projects": [], "anonymousVolumes": {}, "createdAt": _now()}
        return _begin(session, "full")


def restart(session, *, target_only=False):
    if session.state["status"] in STARTING and _worker_alive(session.state):
        return _status(session)
    with runtime._lock(session.directory):
        session = _session(session.id)
        status = _status(session)["status"]
        if status in (*STARTING, "cancelling"):
            return _status(session)
        if status == "reset":
            raise SandboxError("session_reset", "use a new start request after reset")
        if target_only and (not session.state.get("planFingerprint") or not runtime._session(session.directory)
                            or session.state["nodes"].get(session.state["input"]["target"], {}).get("runner")
                            not in ("process", "compose")):
            raise SandboxError("restart_target_unavailable", "start a full sandbox with a process or Compose target first")
        return _begin(session, "target" if target_only else "full")


def cancel(session):
    with session.control():
        current = _session(session.id)
        if current.attempt != session.attempt:
            raise SandboxError("attempt_changed", "read the current sandbox attempt before cancelling")
        status = _status(current)["status"]
        if status in ("cancelling", "cancelled"):
            return _status(current)
        if status not in STARTING:
            raise SandboxError("cancel_unavailable", "cancel applies to queued or starting attempts")
        _write(current.cancel_path, {"attempt": current.attempt})
        return {"status": "cancelling", "attempt": current.attempt}


def _worker(session_id):
    if sys.stdin.buffer.read(1) != b"1":
        return
    session = _session(session_id)
    spec = session.state["input"]
    prepared = False
    restart_node = spec["target"] if session.state["launchMode"] == "target" else None
    try:
        with _launch_lock(session.directory, timeout=5):
            session.check_cancel()
            session.update(status="starting")
        nodes, projects, observation = _launch_plan(session, spec)
        data, plan = session.plan
        fingerprint = sha256(json.dumps([data, plan], sort_keys=True).encode()).hexdigest()
        if restart_node is not None:
            if session.state["planFingerprint"] != fingerprint:
                raise SandboxError("plan_changed", "selected registry or plan changed; use a full restart")
            for node in nodes.keys() - {restart_node}:
                nodes[node]["phase"] = session.state["nodes"][node]["phase"]
        session.update(nodes=nodes, projects=sorted(set(session.state["projects"]) | set(projects)), order=plan["order"])
        with (observation.proxy(data, plan) if observation is not None else nullcontext()) as urls:
            session.injection_urls = urls
            with _port_locks(session, restart_node):
                result = runtime.prepare(spec["project"], spec["target"], emit=session.emit, sandbox=session)
                prepared = True
                with session.control():
                    session.check_cancel()
                    session.update(status="debug-ready" if "runConfiguration" in result else "ready", result=result,
                                   planFingerprint=fingerprint)
            if observation is not None:
                _await_verification(session, observation, plan)
        # Keep Podman log subprocess handles until their containers exit.
        for logger in session.loggers:
            logger.wait()
    except StartupCancelled:
        try:
            if prepared:
                with _launch_lock(session.directory, timeout=5):
                    runtime._stop(session.directory, session.emit, node=restart_node)
            session.state.pop("waitingForPort", None)
            session.update(status="cancelled")
        except (RegistryError, OSError, psutil.Error) as error:
            session.update(status="cleanup_failed", error=_diagnostic(error, "rollback_failed"))
    except (RegistryError, OSError, ValueError, psutil.Error) as error:
        if _session(session.id).attempt == session.attempt:
            session.update(status="cleanup_failed" if getattr(error, "code", None) == "rollback_failed" else "failed",
                           error=_diagnostic(error, "startup_failed"))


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


@contextmanager
def _port_locks(session, target):
    claims = {(port["protocol"], port["port"]) for node, info in session.state["nodes"].items()
              if target is None or node == target for port in info["ports"]}
    base = session.directory.parent / ".ports"
    for protocol, port in claims:
        directory = base / f"{protocol}-{port}"
        runtime._artifact_path(ROOT, directory)
        directory.mkdir(parents=True, exist_ok=True)
    while True:
        session.check_cancel()
        with ExitStack() as stack:
            try:
                for protocol, port in sorted(claims):
                    stack.enter_context(runtime._lock(base / f"{protocol}-{port}"))
            except RegistryError:
                waiting = {"protocol": protocol, "port": port}
                if session.state.get("waitingForPort") != waiting:
                    session.update(status="queued", waitingForPort=waiting)
            else:
                if session.state.pop("waitingForPort", None) is not None:
                    session.update(status="starting")
                yield
                return
        time.sleep(0.2)


def _await_verification(session, observation, plan):
    from verifier.compare_observations import compare_observations

    directory = session.attempt_directory
    request = directory / "verify-request.json"
    verified = False
    while (manifest := runtime._session(session.directory)) and manifest.get("attempt", 1) == session.attempt:
        if verified or (pending := _read(request)) is None or _session(session.id).attempt != session.attempt:
            time.sleep(0.2)
            continue
        try:
            with _launch_lock(session.directory, timeout=5):
                if _session(session.id).attempt != session.attempt:
                    continue
                baseline = read_document(Path(pending["baseline"]), "observation") if pending["baseline"] else None
                recording = observation.capture(plan)
                destination = directory / "observation.json"
                _write_artifact(destination, recording, limit=MAX_OBSERVATION_BYTES)
                if baseline is not None:
                    report = compare_observations(baseline, recording)
                elif recording.get("checks"):
                    report = compare_observations(recording, recording)
                else:
                    report = {"verdict": "INCONCLUSIVE", "reason": "a baseline is required for this observation"}
                path = directory / "report.json"
                _write_artifact(path, {**report, "observation": str(destination)})
                session.update(verification={"status": "complete", "verdict": report["verdict"],
                                             "report": str(path), "observation": str(destination),
                                             "baseline": pending["baseline"]})
        except (OSError, ValueError) as error:
            with _launch_lock(session.directory, timeout=5):
                if _session(session.id).attempt == session.attempt:
                    session.update(verification={"status": "failed", "error": str(error)})
        verified = True


def verify(session, baseline=None):
    value = {"baseline": str(Path(baseline).resolve()) if baseline else None}
    with runtime._lock(session.directory):
        session = _session(session.id)
        if "verification" in session.state:
            original = _read(session.attempt_directory / "verify-request.json")
            if original != value:
                raise SandboxError("request_conflict", "this session has a verification for different inputs")
            return session.state["verification"]
        if (_status(session)["status"] != "ready" or not session.state["input"]["scenario"]
                or not _worker_alive(session.state)):
            raise SandboxError("verification_unavailable", "start a ready sandbox with a reviewed scenario")
        request = session.attempt_directory / "verify-request.json"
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


def _inventory_filters(registry, project, scope):
    filters = dict(scope or {})
    if registry:
        filters.setdefault("registry", str(registry_path(None, registry)))
    if project:
        filters.setdefault("project", str(Path(project).resolve()))
    return filters


def _inventory_sessions(filters, session_id):
    if session_id:
        yield _session(session_id, filters)
        return
    base = ROOT / ".local" / "sandboxes"
    runtime._artifact_path(ROOT, base)
    for directory in sorted(base.glob("*")):
        if not re.fullmatch(r"[0-9a-f]{32}", directory.name):
            continue
        session = Session(directory.name)
        if session.state and all(session.state["input"].get(key) == value for key, value in filters.items()):
            yield session


def _legacy_inventory(locations):
    seen = set()
    for project, registry in sorted(locations):
        root, path = Path(project), Path(registry)
        directories = [runtime_directory(root, path)]
        if path == registry_path(root):
            directories.append(partitioned_runtime_directory(root, path))
        for directory in directories:
            if directory in seen:
                continue
            seen.add(directory)
            runtime._artifact_path(path.parent, directory / "session.json")
            manifest = runtime._session(directory)
            if not manifest:
                continue
            resources, issues, processes = sandbox_inventory.inspect(manifest["id"], manifest)
            ports = []
            try:
                data, plan = runtime.select_plan(root, manifest["target"], manifest["profile"], registry=path)
                nodes = {node["id"]: node for node in data["nodes"]}
                for step in plan["steps"]:
                    ports.extend(_variant_ports(nodes[step["node"]]["variants"][step["variant"]]))
            except (RegistryError, OSError) as error:
                issues.append({"code": "legacy_plan_unavailable", "message": str(error)})
            yield {"sessionId": manifest["id"], "project": project, "registry": registry,
                   "manifest": str(directory / "session.json"), "resources": resources, "issues": issues,
                   "ports": ports, "actions": ["stop", "recover"]}, processes


def inventory(*, doctor, scope=None, registry=None, project=None, session_id=None):
    filters = _inventory_filters(registry, project, scope)
    records, locations, process_ids, claims = [], set(), set(), set()
    for session in _inventory_sessions(filters, session_id):
        state = session.state
        spec = state["input"]
        locations.add((spec["project"], spec["registry"]))
        manifest = runtime._session(session.directory)
        mismatched = manifest and manifest["id"] != session.id
        # A stopped or reset session can still be inspected explicitly for leftovers.
        engine = state.get("engine") if doctor or (manifest and manifest.get("containerIdentity")) else None
        inspection = (([], [{"code": "manifest_identity_mismatch"}], set()) if mismatched
                      else sandbox_inventory.inspect(session.id, manifest, engine))
        resources, issues, processes = inspection
        status = _status(session, inspection)["status"]
        if state["status"] in ("ready", "debug-ready") and manifest is None:
            issues.append({"code": "missing_manifest"})
        if not _worker_alive(state) and state["status"] in STARTING:
            issues.append({"code": "worker_exited"})
        expected = {node for node, entry in state["nodes"].items() if entry["runner"] in ("process", "compose")}
        if state["status"] in ("ready", "debug-ready") and manifest and not mismatched:
            for node in sorted(expected - {item["node"] for item in resources}):
                issues.append({"code": "missing_resource_record", "node": node})
        ports = [port for node in sorted(expected) for port in state["nodes"][node].get("ports", [
            {"protocol": "tcp", **address} for address in state["nodes"][node]["endpoints"].values()])]
        records.append({"sessionId": session.id, "attempt": session.attempt, "status": status,
                        "recordedStatus": state["status"], "input": spec, "resources": resources, "issues": issues,
                        "endpoints": {node: entry["endpoints"] for node, entry in state["nodes"].items()}, "ports": ports})
        if doctor and (session_id or state["status"] != "reset"):
            claims.update((port["protocol"], port["port"]) for port in ports)
            process_ids.update(processes)
    result = {"status": "ok", "sessions": records}
    if doctor:
        if "project" in filters or not filters or not locations:
            path = filters.get("registry")
            try:
                root = Path(filters["project"]) if "project" in filters else source_project(registry=path)
                locations.add((str(root), str(registry_path(root, path))))
            except RegistryError as error:
                result["issues"] = [_diagnostic(error, "legacy_scope_unavailable")]
        legacy = []
        for row, processes in _legacy_inventory(locations):
            legacy.append(row)
            claims.update((port["protocol"], port["port"]) for port in row["ports"])
            process_ids.update(processes)
        listeners, available = sandbox_inventory.port_listeners(claims, process_ids)
        result.update(legacySessions=legacy, portListeners=listeners, portInspectionAvailable=available)
    return result


def cleanup(session, *, reset=False, preview=False):
    if session.state["status"] in STARTING and _worker_alive(session.state):
        raise SandboxError("busy", "cancel startup and wait for rollback before stopping or resetting")
    with runtime._lock(session.directory):
        session = _session(session.id)
        if session.state["status"] in STARTING and _worker_alive(session.state):
            raise SandboxError("busy", "cancel startup and wait for rollback before stopping or resetting")
        if session.state["status"] == "reset" and not preview:
            return {"status": "reset", "errors": []}
        active = runtime._session(session.directory) or {}
        if active and active["id"] != session.id:
            raise SandboxError("manifest_identity_mismatch", "manifest identity does not match this sandbox")
        engine = session.state.get("engine") or active.get("containerIdentity")
        if engine is not None and runtime._podman_identity() != engine:
            raise SandboxError("engine_changed", "select the original Podman connection")
        objects = _reset_resources(session) if reset and engine else {"volumes": [], "networks": []}
        storage = session.directory / "data"
        runtime._artifact_path(session.directory, storage)
        orphans = []
        if engine:
            expected = {item["node"] for item in active.get("resources", []) if item["type"] == "compose"}
            ids = runtime._containers("io.injector.session=" + session.id)
            orphans = [item["Id"] for item in runtime._podman_inspect(ids)
                       if item["Config"]["Labels"].get("io.injector.node") not in expected]
        if preview:
            return {"status": "preview", "resources": [item["node"] for item in active.get("resources", [])],
                    "orphanedContainers": orphans, "scratch": str(storage) if storage.is_dir() else None, **objects}
        try:
            if engine and not session.state.get("engine"):
                session.set_engine(engine)
            runtime._stop(session.directory, session.emit)
            if orphans:
                runtime._podman(["rm", "-f", *orphans])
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
        session.state.pop("error", None)
        session.state.pop("waitingForPort", None)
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
        elif operation in ("list", "doctor"):
            result = inventory(doctor=operation == "doctor", scope=scope, session_id=session_id, **options)
        else:
            session = _session(session_id, scope)
            if operation == "status":
                result = _status(session)
            elif operation == "logs":
                result = logs(session, **options)
            elif operation == "verify":
                result = verify(session, **options)
            elif operation in ("stop", "reset"):
                result = cleanup(session, reset=operation == "reset", **options)
            elif operation in ("restart", "restart-target"):
                result = restart(session, target_only=operation == "restart-target")
            elif operation == "cancel":
                result = cancel(session)
            else:
                raise SandboxError("unknown_operation", "unknown sandbox operation")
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
            begin.add_argument("--retry", action="store_true")
    for operation in ("list", "doctor"):
        command = sub.add_parser(operation)
        command.add_argument("--registry")
        command.add_argument("--project")
        if operation == "doctor":
            command.add_argument("--session")
    for operation in ("status", "logs", "verify", "stop", "reset", "cancel", "restart", "restart-target"):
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
