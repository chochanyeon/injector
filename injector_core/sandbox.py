"""Session lifecycle for the local agent CLI and MCP adapter."""
import argparse
from contextlib import ExitStack, contextmanager, nullcontext
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from threading import RLock, Thread
import time
import traceback
import uuid

import psutil

from . import runtime, sandbox_inventory, sandbox_snapshots
from .observation import _plan_observation, _write_artifact
from .observation_contract import MAX_OBSERVATION_BYTES, decode_document, read_document, read_document_bytes, validate_document
from .process_identity import is_same_process, record_process
from .registry import (RegistryError, SourceProjectError, load_registry, partitioned_runtime_directory, registry_path,
                       runtime_directory, source_project)
from .resolution import _SECRET_NAME
from .sandbox_diagnostics import PENDING_RUN, REMEDIATIONS, STARTING, _compact_status, _diagnostic
from .sandbox_logs import CAPTURE_ISSUES, container_logger, read as read_logs
from .state_io import file_digest
from .strict_json import decode_json


ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = ("capabilities", "check", "start", "reuse", "restart", "restart-target", "cancel", "list", "doctor",
              "status", "logs", "verify", "verifications", "scenario-draft", "kafka-offsets",
              "record-start", "record-status", "record-stop", "stop", "reset", "spring-values",
              "snapshot", "snapshots", "restore", "snapshot-delete", "data-status", "storage", "prune-logs")
WAITABLE_ACTIONS = ("start", "reuse", "restart", "restart-target", "verify")
DEFAULT_JOBS = 4


def _now():
    return time.time()


def _read(path):
    try:
        return decode_json(runtime._state_io(lambda: path.read_text(encoding="utf-8")))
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


class Session:
    def __init__(self, session_id):
        if not isinstance(session_id, str) or not re.fullmatch(r"[0-9a-f]{32}", session_id):
            raise SandboxError("invalid_session", "expected a sandbox session ID")
        base = ROOT / ".local" / "sandboxes"
        self.id = session_id
        self.directory = base / session_id
        self.state_path = self.directory / "status.json"
        runtime._state_io(lambda: runtime._artifact_path(ROOT, self.state_path))
        self.state = self.read_state()
        self.loggers = []
        self.injection_urls = None
        self.state_lock = RLock()
        self._startup_phases = {}

    def read_state(self):
        try:
            state = _read(self.state_path)
            if state is None:
                if not self.state_path.exists():
                    return None
                # A concurrent atomic replacement can race the first lookup
                # on a Windows-mounted filesystem. Still reject JSON null.
                state = _read(self.state_path)
        except (ValueError, RecursionError):
            raise SandboxError("invalid_session_record", "cannot decode sandbox status.json") from None
        if (not isinstance(state, dict) or state.get("sessionId") != self.id
                or not isinstance(state.get("status"), str) or not isinstance(state.get("input"), dict)
                or not all(isinstance(state["input"].get(key), str) for key in ("project", "registry"))
                or type(state.get("attempt", 1)) is not int or state.get("attempt", 1) < 1
                or type(state.get("logEpoch", 0)) is not int or state.get("logEpoch", 0) < 0
                or type(state.get("jobs", 4)) is not int or not 1 <= state.get("jobs", 4) <= 16
                or not isinstance(state.get("nodes"), dict)
                or any(not isinstance(info, dict) or not isinstance(info.get("runner"), str)
                       or not isinstance(info.get("endpoints"), dict) for info in state["nodes"].values())):
            raise SandboxError("invalid_session_record", "invalid sandbox status.json")
        worker = state.get("worker")
        if worker is not None and (not isinstance(worker, dict) or type(worker.get("pid")) is not int
                                   or worker["pid"] <= 0 or type(worker.get("createdAt")) not in (int, float)):
            raise SandboxError("invalid_session_record", "invalid sandbox worker identity")
        pending = state.get("restorePending")
        if pending is not None and (not isinstance(pending, dict) or set(pending) != {"snapshotId", "backupSnapshot"}
                                    or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value)
                                           for value in pending.values())):
            raise SandboxError("invalid_session_record", "invalid data restore record")
        job = state.get("dataJob")
        if job is not None and (not isinstance(job, str) or not re.fullmatch(r"[0-9a-f]{32}", job)):
            raise SandboxError("invalid_session_record", "invalid data job identity")
        return state

    @property
    def attempt(self):
        return (self.state or {}).get("attempt", 1)

    @property
    def attempt_directory(self):
        return self.directory_for_attempt(self.attempt)

    def directory_for_attempt(self, attempt):
        directory = self.directory if attempt == 1 else self.directory / f"attempt-{attempt}"
        runtime._artifact_path(self.directory, directory)
        return directory

    @property
    def cancel_path(self):
        return self.attempt_directory / "cancel.json"

    @property
    def health_directory(self):
        directory = self.attempt_directory / "health"
        runtime._artifact_path(self.directory, directory)
        return directory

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
        with self.state_lock:
            self.state.update(fields, updatedAt=_now())
            _write(self.state_path, self.state)

    def log_path(self, node):
        path = self.directory / f"log-{node}.sqlite"
        runtime._artifact_path(self.directory, path)
        runtime._artifact_path(self.directory, path.with_suffix(".txt"))
        for code in CAPTURE_ISSUES:
            runtime._artifact_path(self.directory, path.with_suffix("." + code))
        for suffix in ("-wal", "-shm"):
            runtime._artifact_path(self.directory, path.with_name(path.name + suffix))
        return path

    def write_spring_config(self, node, settings):
        path = self.attempt_directory / "spring" / f"{node}.yml"
        runtime._artifact_path(self.directory, path)
        runtime._replace_file(path, runtime.spring_yaml(settings))
        with self.state_lock:
            self.update(springConfigs={**self.state.get("springConfigs", {}), node: str(path)})
        return path

    def emit(self, event):
        with self.state_lock:
            now = time.monotonic()
            node = event.get("node")
            closing = list(self._startup_phases) if event["phase"] == "rollback" else [node]
            for name in closing:
                if previous := self._startup_phases.pop(name, None):
                    phase, since = previous
                    times = self.state.setdefault("startupTimingsMs", {}).setdefault(name, {})
                    times[phase] = times.get(phase, 0) + round((now - since) * 1000)
            if node in self.state["nodes"]:
                self.state["nodes"][node]["phase"] = event["phase"]
                if event["phase"] in ("starting", "building", "waiting"):
                    self._startup_phases[node] = (event["phase"], now)
            self.update(lastEvent=event)

    def set_engine(self, engine):
        previous = self.state.get("engine")
        if previous is not None and engine is not None and engine != previous:
            raise SandboxError("engine_changed", "select the Podman connection that owns this sandbox's data")
        if engine is not None:
            self.update(engine=engine)

    def check_compose(self, config, service, fixture_directory=None):
        fixtures = []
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
                if kind == "tmpfs" or (kind == "volume" and (not source or source in (config.get("volumes") or {}))):
                    continue
                read_only = kind == "bind" and mount.get("read_only") is True and not mount.get("bind")
            else:
                parts = mount.rsplit(":", 2)
                source = parts[0]
                if len(parts) == 1 or source in (config.get("volumes") or {}):
                    continue
                read_only = len(parts) == 3 and parts[-1] == "ro"
            if not read_only:
                raise RegistryError("sandbox requires a disposable volume or a read-only bind mount")
            if fixture_directory is not None and (not source or not (fixture_directory / source).exists()):
                raise SandboxError("fixture_path", "a declared Compose read-only bind source is missing")
            if fixture_directory is not None:
                fixtures.append(fixture_directory / source)
        return fixtures

    def dependency_signatures(self, prepared, plan, compose_configs, restart_node, input_digests=None):
        self.recording_masks = {mask for _, _, settings, _, _, environment in prepared if settings
                                for mask in self.masks(settings, environment)}
        key_path = self.directory / "reuse.key"
        runtime._artifact_path(self.directory, key_path)
        if not key_path.exists():
            with open(key_path, "xb", opener=_private_file) as stream:
                stream.write(os.urandom(32))
        key = key_path.read_bytes()
        if len(key) != 32:
            raise SandboxError("reuse_metadata_missing", "invalid dependency fingerprint key")
        choices = {step["node"]: step["variant"] for step in plan["steps"]}
        def digest(value):
            return hmac.digest(key, json.dumps(value, sort_keys=True).encode(), "sha256").hex()

        result = {}
        for node, variant, settings, command, working, _ in prepared:
            resolved = None if settings is None else [settings.env, settings.jvm_arguments(), settings.spring_properties]
            config = compose_configs.get(node)
            if input_digests and node in input_digests:
                config = {**(config or {"service": {}}), "inputDigests": input_digests[node]}
            result[node] = digest([choices[node], variant, command, str(working), resolved, config])
        # A target-only edit may change values it explicitly reads through fromEnv.
        # Declared dependency settings and Compose interpolation are fingerprinted above.
        normalize = str.upper if os.name == "nt" else str
        target_settings = next(settings for node, _, settings, *_ in prepared if node == restart_node)
        protected = {name.upper() for name in (
            *runtime._podman_connection_keys, "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "CLASSPATH",
            "SSL_CERT_FILE", "SSL_CERT_DIR", "TMP", "TEMP", "TMPDIR")}
        prefixes = ("JAVA_", "JDK_", "_JAVA_", "JVM_", "GRADLE_", "PYTHON", "SPRING_", "COMPOSE_", "PODMAN_",
                    "CONTAINER_", "LD_", "DYLD_", "INJECTOR_")
        references = {normalize(name) for name in target_settings.environment_references} if target_settings else set()
        target_references = sorted(name for name in references
                                   if name.upper() not in protected and not name.upper().startswith(prefixes))
        ambient = {normalize(name): digest([normalize(name), value]) for name, value in os.environ.items()}
        return {"version": 3, "nodes": result, "ambient": ambient, "targetReferences": target_references,
                "interfaces": {node: digest(variant["endpoints"]) for node, variant, *_ in prepared}}

    @staticmethod
    def masks(settings, environment=None):
        values = settings.secret_values | {value for key, value in (environment or {}).items() if _SECRET_NAME.search(key)}
        return sorted({line for value in values for line in value.splitlines() if line}, key=len, reverse=True)

    def process_environment(self, node, settings, environment):
        data = self.directory / "data" / node
        normalize = str.casefold if os.name == "nt" else str
        overridden = {normalize(name) for name in settings.env} | {normalize("INJECTOR_SANDBOX_DATA")}
        configured = {channel: {key: {"source": origin, "sensitive": key in settings.secret_keys[channel]}
                               for key, origin in settings.origins[channel].items()}
                      for channel in ("env", "vmProperties", "springProperties")}
        with self.state_lock:
            runtime._artifact_path(self.directory, data)
            data.mkdir(parents=True, exist_ok=True)
            evidence = self.attempt_directory / "environment.json"
            runtime._artifact_path(self.directory, evidence)
            report = _read(evidence) or {"schemaVersion": 1, "attempt": self.attempt, "source": self.state["environmentSource"],
                                         "policy": "inherit", "processes": {}}
            report["processes"][node] = {"inheritedVariables": sorted(name for name in environment if normalize(name) not in overridden),
                                         **configured, "vmOptions": settings.describe()["vmOptions"],
                                         "managedVariables": ["INJECTOR_SANDBOX_DATA"]}
            _write(evidence, report)
            if self.state.get("environmentEvidence") != str(evidence):
                self.update(environmentEvidence=str(evidence))
        return {**environment, "INJECTOR_SANDBOX_DATA": str(data)}

    def collect(self, node, service, container, settings):
        self.loggers.append(container_logger(self.log_path(node), container, os.environ, self.masks(settings)))
        for mount in next(runtime._podman_inspect([container])).get("Mounts", []):
            if mount["Type"] == "volume":
                volume, = json.loads(runtime._podman(["volume", "inspect", mount["Name"]]))
                owner = {"node": node, "service": service, "destination": mount["Destination"]}
                with self.state_lock:
                    if volume.get("Anonymous") and volume.get("CreatedAt"):
                        self.state["anonymousVolumes"][volume["Name"]] = volume["CreatedAt"]
                    owners = self.state.setdefault("volumeMounts", {}).setdefault(volume["Name"], [])
                    if owner not in owners:
                        owners.append(owner)
                    self.update()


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
        return is_same_process(process, worker, "createdAt") and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        # A worker with unverifiable identity must not be replaced during startup.
        return psutil.pid_exists(worker["pid"])


def _runtime_graph(session, manifest):
    attempt = manifest.get("attempt", 1)
    if attempt == session.attempt:
        return session.state
    graph = _read(session.directory_for_attempt(attempt) / "outcome.json")
    if graph and graph.get("sessionId") == session.id and graph.get("attempt", 1) == attempt:
        return graph
    raise SandboxError("runtime_graph_unavailable", "the active attempt is missing its graph; use a full restart")


def scope_id(spec):
    scope = [str(ROOT), spec.get("registry"), spec.get("project")]
    return sha256(json.dumps(scope).encode()).hexdigest()[:16]


def _session_identity(session, resources):
    identity = {"sessionId": session.id, "attempt": session.attempt,
                "scopeId": scope_id(session.state["input"]),
                "processes": [{key: item[key] for key in ("node", "pid", "createdAt", "state") if key in item}
                              for item in resources if item.get("type") == "process"]}
    if worker := session.state.get("worker"):
        identity["worker"] = {"pid": worker["pid"], "createdAt": worker["createdAt"],
                              "alive": _worker_alive(session.state)}
    return identity


def _status(session, inspection=None, *, probe=False, manifest=None):
    state = {key: value for key, value in session.state.items()
             if key not in ("worker", "engine", "anonymousVolumes", "volumeMounts", "projects", "planFingerprint")}
    state.setdefault("attempt", 1)
    if state.get("dataJob") and state.get("dataJobOperation") in ("stop", "reset"):
        from . import sandbox_data_jobs

        try:
            job = sandbox_data_jobs.status(session)
        except (OSError, RegistryError, ValueError) as error:
            state.update(status="cleanup_failed", error=_diagnostic(error, "unknown_data_job"),
                         nextAction={"tool": "sandbox_doctor", "arguments": {"session": session.id}})
            return state
        else:
            state["dataJobStatus"] = job["jobStatus"]
            if job["jobStatus"] in sandbox_data_jobs.PENDING:
                state.update(status="stopping" if job["dataOperation"] == "stop" else "resetting",
                             nextAction=job["nextAction"])
                return state
            if job["jobStatus"] in ("interrupted", "failed"):
                state.update(status="cleanup_failed", error=job.get("error", {"code": "cleanup_failed", "message": "inspect owned resources before retrying cleanup"}),
                             nextAction={"tool": "sandbox_doctor", "arguments": {"session": session.id}})
                return state
    if state.get("archivedAt") is not None:
        return {**state, "recordedStatus": state["status"], "status": "archived"}
    if state["status"] in STARTING:
        if not _worker_alive(session.state):
            latest = session.read_state()
            if latest and latest != session.state:
                session.state = latest
                return _status(session, probe=probe)
            state.update(status="interrupted", error={"code": "worker_exited", "message": "startup worker exited"})
        elif session.cancel_path.is_file():
            state["status"] = "cancelling"
    if state["status"] in ("failed", "ready", "debug-ready"):
        active = manifest if inspection is not None else runtime._session(session.directory)
    if state["status"] == "failed":
        if active and active["id"] == session.id and active.get("resources"):
            attempt = active.get("attempt", 1)
            if attempt < state["attempt"]:
                state["runtimeAttempt"] = attempt
                try:
                    graph = _runtime_graph(session, active)
                    state["runtimeGraph"] = {"nodes": {node: {key: value for key, value in info.items() if key != "readiness"}
                                                       for node, info in graph["nodes"].items()},
                                             "order": graph.get("order", list(graph["nodes"]))}
                except SandboxError as error:
                    state.setdefault("issues", []).append(_diagnostic(error, "runtime_graph_unavailable"))
    if state["status"] in ("ready", "debug-ready"):
        if active is None:
            state["status"] = "interrupted"
        elif active["id"] != session.id:
            state.update(status="interrupted", issues=[{"code": "manifest_identity_mismatch"}])
        else:
            resources, issues, _ = inspection or sandbox_inventory.inspect(session.id, active, include_children=False)
            state["sessionIdentity"] = _session_identity(session, resources)
            expected = {node for node, info in state["nodes"].items() if info["runner"] in ("process", "compose")}
            affected = expected - {resource["node"] for resource in resources if resource["state"] == "running"}
            issues = list(issues)
            if probe:
                order = state.get("order", list(state["nodes"]))
                state["health"] = sandbox_inventory.probe_health({node: state["nodes"][node] for node in order}, resources)
                for node, health in state["health"].items():
                    if health["status"] in ("unready", "unknown"):
                        affected.add(node)
                        issues.append({"node": node, **health})
            else:
                for resource in resources:
                    if resource.get("composeHealth") == "unhealthy":
                        affected.add(resource["node"])
                        issues.append({"node": resource["node"], "code": "compose_health", "composeHealth": "unhealthy"})
            if affected or issues:
                state.update(status="degraded", affectedNodes=sorted(affected), issues=issues)
        if (state["status"] in ("ready", "degraded") and (state.get("verificationRuns") or state.get("observationEdge")
                or state["input"].get("scenario")) and not _worker_alive(session.state)):
            state["status"] = "degraded"
            state.setdefault("issues", []).append({"code": "observation_worker_exited"})
    result = state.get("result") or {}
    if state["status"] == "debug-ready" and result.get("runConfiguration"):
        message = ("Import the generated run configuration into the IntelliJ project, then Run or Debug it."
                   if result.get("externalRunConfiguration") else
                   "Select the generated run configuration in IntelliJ and press Run or Debug.")
        state["nextAction"] = {"code": "launch_intellij_configuration", "message": message,
                               "runConfiguration": result["runConfiguration"],
                               "runConfigurationName": result.get("runConfigurationName")}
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
                       "readiness": variant["readiness"], "dependencies": step["dependencies"],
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


def check(registry, target, profile=None, project=None, scenario=None, variant=None, *,
          java_runtimes=None, owner_scope=None, spring_sources=None, spring_vdc=None):
    from . import spring_config_check

    if spring_vdc is not None and (not isinstance(spring_vdc, list) or not 1 <= len(spring_vdc) <= 16
            or not all(isinstance(item, str) and re.fullmatch(r"VDC_[A-Z0-9_]{1,60}", item) for item in spring_vdc)):
        raise SandboxError("invalid_spring_vdc", "select 1 to 16 VDC names such as VDC_KR or VDC_GLOBAL")

    spec = _inputs(registry, target, profile, project, scenario, variant)
    session = Session(uuid.uuid4().hex)
    _launch_plan(session, spec)
    data, plan = session.plan
    root = Path(spec["project"])
    compose = {}
    prepared, _, _, _ = runtime._preflight(data, plan, root, target, spec["registry"], check_hosts=True,
                                           sandbox=session, java_runtimes=java_runtimes, reuse_configs=compose)
    report = {"status": "ready", "project": str(root), "plan": plan}
    if compose:
        report["snapshotCapability"] = sandbox_snapshots.check_compose(prepared, compose)
    spring = {}
    simulations = {key: {} for key in spring_vdc or []}
    for node, choice, settings, command, working, environment in prepared:
        project_root = runtime._node_project(root, data, node, None)
        try:
            arguments = (project_root, choice, working, settings, environment, command, compose.get(node, {}).get("service"))
            sources = spring_sources if node == target and project_root == root else None
            source_cache = {} if simulations else None
            result = spring_config_check.inspect(*arguments, sources_override=sources, source_cache=source_cache)
            if result is not None:
                for region, results in simulations.items():
                    results[node] = spring_config_check.inspect(*arguments, sources_override=sources, vdc=region,
                                                               source_cache=source_cache)
        except (OSError, RegistryError) as error:
            raise runtime.ExecutionRequirementError(node, str(error), code="spring_config_preflight") from error
        if result is not None:
            spring[node] = result
    if simulations:
        if not spring:
            raise SandboxError("spring_config_unavailable", "select a Spring node with source resource roots")
        report["springVdcChecks"] = simulations
    if spring:
        report["springConfig"] = spring
        if any(item["status"] == "blocked" for group in (spring, *simulations.values()) for item in group.values()):
            report.update(status="blocked", error={"code": "spring_config_preflight",
                                                  "message": "Review springConfig and springVdcChecks for missing or unverified inputs."})
            return report
    engine = runtime._compose_conflicts(prepared, None, root, bulk=True)
    try:
        runtime._check_host_ports(prepared, None)
    except runtime.ExecutionRequirementError as error:
        if error.code == "port_in_use" and error.transport:
            error.port_ownership = _port_ownership(error, owner_scope, engine)
        raise
    return report


def _variant_info(variant):
    return {"runner": variant["execution"]["type"], "dependencies": variant["dependencies"], "endpoints": {
        name: {"protocol": endpoint["protocol"], "addresses": {
            context: {key: value for key, value in address.items() if key != "path" or not any(c in value for c in "?#")}
            for context, address in endpoint["addresses"].items()}}
        for name, endpoint in variant["endpoints"].items()}}


def capabilities(registry=None, project=None, target=None, profile=None, variant=None, compact=False):
    result = {"variantSyntax": "NODE=VARIANT", "launchJobs": {"default": DEFAULT_JOBS, "min": 1, "max": 16},
              "reuse": {"operation": "reuse", "scope": "target-only", "groupMember": "node"},
              "httpRecording": {"start": "record-start", "status": "record-status", "stop": "record-stop",
                                "defaultSeconds": 300, "maxSeconds": 1800, "maxCases": 16,
                                "requiresScenario": False, "includeJson": False, "reviewRequired": True},
              "restartTarget": {"variantScope": "selected-node", "groupMemberArgument": "node"},
              "cleanupJobs": {"operations": ["stop", "reset"], "backgroundWaitMaxMs": 20000,
                              "statusOperation": "data-status", "resetRequiresConfirmation": True},
              "storage": {"measurement": "logical-local-file-bytes", "pruneOperation": "prune-logs",
                          "pruneRequiresStop": True, "pruneRequiresPreviewToken": True},
              "dataSnapshots": {"capture": "stopped", "restore": ["stopped", "reset"],
                                "storage": ["named-local-volumes", "scratch"], "restoreRequiresConfirmation": True,
                                "backgroundWaitMaxMs": 20000, "statusOperation": "data-status",
                                "volumeMetadataHelperEnvironment": "INJECTOR_SNAPSHOT_HELPER_IMAGE"}}
    if not compact or registry is None and project is None and target is None:
        result.update(operations=OPERATIONS, remediations=REMEDIATIONS,
                      actionWait={"operations": WAITABLE_ACTIONS, "maxMs": 20000, "defaultMs": 0})
    if registry is None and project is None and target is None and profile is None and not variant:
        return result
    root = source_project(project, registry=registry)
    path = registry_path(root, registry)
    data = load_registry(root, profile, registry=path)
    profiles = {name: {"targets": runtime._applications(data, selection),
                       **({} if compact else {"recommendedVariants": selection["selections"]})}
                for name, selection in data["profiles"].items() if profile is None or profile == name}
    result.update(status="ready", project=str(root), registry=str(path), registryVersion=data["schemaVersion"],
                  defaultProfile=data.get("defaultProfile") or (next(iter(data["profiles"])) if len(data["profiles"]) == 1 else None),
                  profiles=profiles)
    if not compact:
        result["nodes"] = {node["id"]: {"kind": node["kind"], "variants": {
            name: _variant_info(choice) for name, choice in node["variants"].items()}} for node in data["nodes"]}
    if target is not None:
        expanded, plan = runtime._plan_from_registry(data, root, target, profile,
                                                     variants=runtime.parse_variants(variant or []))
        nodes = {node["id"]: node for node in expanded["nodes"]}
        for step in plan["steps"]:
            choice = nodes[step["node"]]["variants"][step["variant"]]
            step["endpoints"] = _variant_info(choice)["endpoints"]
        result["plan"] = plan
        local = {node["id"]: node for node in data["nodes"]}
        selections = data["profiles"][plan["profile"]]["selections"]
        result["variantChoices"] = {
            step["node"]: {"default": selections[step["node"]], "selected": step["variant"], "options": {
                name: {"runner": variant["execution"]["type"], "dependencies": variant["dependencies"], **(
                    {"gradleBootJar": variant["execution"]["gradleBootJar"]}
                    if "gradleBootJar" in variant["execution"] else {})}
                for name, variant in local[step["node"]]["variants"].items()
            }}
            for step in plan["steps"] if step["node"] in local and step["node"] in selections
        }
    elif variant:
        raise SandboxError("invalid_plan", "select a target before overriding variants")
    return result


def doctor(*, scope=None, session_id=None, registry=None, project=None, host=False, java_min=None,
           port=None, fixture=None, target=None, profile=None, variant=None, scenario=None):
    host_requested = host or target or java_min is not None or port or fixture or profile or variant or scenario
    if not host_requested:
        return inventory(doctor=True, scope=scope, registry=registry, project=project, session_id=session_id)
    if session_id:
        raise SandboxError("invalid_plan", "choose session inspection or host and target diagnostics")
    if not target and (variant or scenario):
        raise SandboxError("invalid_plan", "select a target to check a variant or scenario")
    from .sandbox_broker import broker_health
    from .sandbox_health import host_report

    parameters = {"project": project, "registry": registry, **(scope or {})}
    fixture_root = parameters["project"]
    if not fixture_root and parameters["registry"]:
        try:
            fixture_root = source_project(registry=parameters["registry"])
        except (OSError, RegistryError):
            pass
    result = host_report(java_min=java_min, ports=port or [], fixtures=fixture or [], project=fixture_root)
    result["broker"] = broker_health()
    if target or registry or scope and not host:
        java_runtimes = []
        try:
            if target:
                report = check(**parameters, target=target, profile=profile, variant=variant, scenario=scenario,
                               java_runtimes=java_runtimes, owner_scope=scope)
            else:
                root = source_project(parameters["project"], registry=parameters["registry"])
                data = load_registry(root, profile, registry=parameters["registry"])
                report = {"status": "ready", "registryVersion": data["schemaVersion"], "project": str(root)}
        except (OSError, ValueError, psutil.Error) as error:
            report = {"status": "blocked", "error": _diagnostic(error, "invalid_plan")}
            result["status"] = "blocked"
        if target:
            report["javaRuntimes"] = java_runtimes
        if report["status"] == "blocked":
            result["status"] = "blocked"
        result["registryCheck"] = report
    return result


def _begin(session, mode, launch_source, **selection):
    _require_idle_data(session)
    if session.state.get("dataJobOperation") in ("stop", "reset"):
        from . import sandbox_data_jobs

        sandbox_data_jobs.require_cleanup_resolved(session)
    if session.state.get("restorePending"):
        raise SandboxError("restore_pending", "finish or roll back the pending data restore before launching")
    if "status" in session.state:
        _write(session.attempt_directory / "outcome.json", session.state)
    for key in ("worker", "lastEvent", "order", "result", "error", "cleanupErrors", "verification", "waitingForPort",
                "environmentEvidence", "springConfigs", "startupTimingsMs", "dataJob", "dataJobOperation", "restartNode"):
        session.state.pop(key, None)
    attempt = session.attempt + 1 if "status" in session.state else 1
    session.state.update(status="queued", attempt=attempt, launchMode=mode, environmentSource=launch_source)
    session.state.update(selection)
    session.attempt_directory.mkdir(exist_ok=True)
    session.health_directory.mkdir(exist_ok=True)
    with runtime._lock(session.health_directory):
        pass
    diagnostic = session.attempt_directory / "worker.log"
    runtime._artifact_path(session.directory, diagnostic)
    session.state["diagnostics"] = {"workerLog": str(diagnostic)}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    # The worker waits for admission to persist its identity before reading the request.
    try:
        with open(diagnostic, "ab", opener=_private_file) as output:
            worker = subprocess.Popen([sys.executable, str(ROOT / "injector.py"), "sandbox", "_worker", session.id],
                                      cwd=ROOT, creationflags=flags, start_new_session=os.name != "nt",
                                      env=dict(os.environ), stdin=subprocess.PIPE, stdout=output, stderr=subprocess.STDOUT)
        Thread(target=worker.wait, daemon=True).start()
        with worker.stdin:
            session.update(worker=record_process(worker.pid, "createdAt"))
            worker.stdin.write(b"1")
    except (OSError, psutil.Error):
        session.update(status="failed", error={"code": "worker_start", "message": "could not start sandbox worker"})
    return _status(session)


def _validate_jobs(jobs):
    if jobs is not None and (type(jobs) is not int or not 1 <= jobs <= 16):
        raise SandboxError("invalid_jobs", "choose between 1 and 16 parallel launch jobs")


def start(registry, target, profile=None, project=None, request_id=None, scenario=None, variant=None, retry=False,
          launch_source="cli", jobs=None):
    _validate_jobs(jobs)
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
        session.state = session.read_state()
        if session.state:
            if session.state["input"] != spec:
                raise SandboxError("request_conflict", "request ID already identifies a different sandbox input")
            current = _status(session)
            if retry and current["status"] in ("failed", "cancelled", "interrupted"):
                if jobs is not None:
                    session.state["jobs"] = jobs
                return _begin(session, "full", launch_source)
            return current
        if retry:
            raise SandboxError("unknown_request", "no sandbox exists for this request ID")
        session.state = {"sessionId": session.id, "input": spec, "nodes": {},
                         "projects": [], "anonymousVolumes": {}, "createdAt": _now(), "jobs": jobs or DEFAULT_JOBS}
        return _begin(session, "full", launch_source)


def restart(session, *, target_only=False, scenario=None, launch_source="cli", jobs=None, node=None, variant=None,
            reuse_variants=None):
    _validate_jobs(jobs)
    overrides = runtime.parse_variants(variant or [])
    changing = node is not None or overrides or reuse_variants is not None
    if changing and not target_only:
        raise SandboxError("restart_target_unavailable", "select a node or variant with restart-target")
    _require_idle_data(session)
    if session.state["status"] in STARTING and _worker_alive(session.state):
        if changing:
            raise SandboxError("busy", "wait for the current attempt before changing the restart selection")
        return _status(session)
    attempt = session.attempt
    with runtime._lock(session.directory):
        session = _session(session.id)
        if session.attempt != attempt and changing:
            raise SandboxError("attempt_changed", "read sandbox status before changing the restart selection")
        status = _status(session)["status"]
        if status in (*STARTING, "cancelling"):
            if changing:
                raise SandboxError("busy", "wait for the current attempt before changing the restart selection")
            return _status(session)
        if status == "reset":
            raise SandboxError("session_reset", "use a new start request after reset")
        if status == "archived":
            raise SandboxError("session_archived", "use a new start request for an archived session")
        selection = {}
        if target_only:
            manifest = runtime._session(session.directory)
            graph = _runtime_graph(session, manifest) if manifest and manifest["id"] == session.id else {}
            target = session.state["input"]["target"]
            node = node or target
            graph_nodes = graph.get("nodes", {})
            if node == target and graph_nodes.get(target, {}).get("runner") == "group":
                raise SandboxError("restart_target_unavailable", "select a running group member with --node")
            if (not graph.get("planFingerprint") or graph_nodes.get(node, {}).get("runner") not in ("process", "compose")
                    or node != target and graph_nodes.get(target, {}).get("runner") != "group"):
                raise SandboxError("restart_target_unavailable", "start a full sandbox with a process or Compose target first")
            if overrides.keys() - {node}:
                raise SandboxError("invalid_restart_variant", "override only the node being restarted")
            selection["restartNode"] = node
            if overrides or reuse_variants is not None:
                current = _effective_input(session.state)
                variants = {**current["variants"], **overrides}
                if reuse_variants is not None:
                    if _retained_variants(current["variants"], node) != _retained_variants(reuse_variants, node):
                        raise SandboxError("attempt_changed", "read sandbox status before switching variants")
                    variants = reuse_variants
                selection["variants"] = variants
                spec = {**current, **selection}
                runtime.select_plan(spec["project"], target, spec["profile"],
                                    registry=spec["registry"], variants=spec["variants"])
        if scenario is not None:
            selection["scenario"] = str(Path(scenario).resolve())
        if jobs is not None:
            session.state["jobs"] = jobs
        return _begin(session, "target" if target_only else "full", launch_source, **selection)


def _effective_input(state):
    selection = state["input"]
    return {**selection, **{field: state[field] for field in ("variants", "scenario") if field in state}}


def _retained_variants(variants, replacement):
    return {key: value for key, value in variants.items() if key != replacement}


def reuse(registry, target, profile=None, project=None, scenario=None, variant=None, launch_source="cli", jobs=None,
          node=None):
    """Prefer an exact session, then a warm stack differing only at the replacement node."""
    _validate_jobs(jobs)
    spec = _inputs(registry, target, profile, project, scenario, variant)
    if node is not None:
        _, plan = runtime.select_plan(spec["project"], target, profile, registry=spec["registry"],
                                      variants=spec["variants"])
        runners = {step["node"]: step["runner"] for step in plan["steps"]}
        if runners.get(target) != "group" or runners.get(node) not in ("process", "compose"):
            raise SandboxError("restart_target_unavailable", "select a managed process or Compose member of the group")
    scope = spec.copy()
    variants = scope.pop("variants")
    replacement = node or target
    retained = _retained_variants(variants, replacement)
    key = sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    lock = ROOT / ".local" / "sandboxes" / ".reuse" / key
    runtime._artifact_path(ROOT, lock)
    lock.mkdir(parents=True, exist_ok=True)
    with _launch_lock(lock, timeout=5):
        matches = []
        active = []
        switches = []
        for session in _inventory_sessions({"registry": spec["registry"], "project": spec["project"]}, None):
            state = session.state
            if state["status"] == "reset" or state.get("archivedAt") is not None:
                continue
            current = _effective_input(state)
            selected = current.pop("variants")
            if current != scope:
                continue
            if selected != variants:
                if _retained_variants(selected, replacement) == retained and runtime._session(session.directory):
                    switches.append(session)
                continue
            matches.append(session)
            if state["status"] in STARTING or runtime._session(session.directory):
                active.append(session)
        candidates = active or switches or matches
        if len(candidates) > 1:
            return {"status": "blocked", "error": {"code": "reuse_ambiguous",
                    "message": "select a session explicitly"}, "reuseCandidates": [item.id for item in candidates]}
        if not candidates:
            result = start(registry, target, profile, project, scenario=scenario, variant=variant,
                           launch_source=launch_source, jobs=jobs)
            return {**result, "reuseDecision": "new"}
        session = candidates[0]
        switching = candidates is switches
        if session.state["status"] in STARTING and _worker_alive(session.state):
            if switching:
                raise SandboxError("busy", "wait for the current attempt before switching variants")
            return {**_status(session), "reuseDecision": "pending"}
        manifest = runtime._session(session.directory)
        target_only = bool(manifest and manifest.get("resources"))
        if switching:
            result = restart(session, target_only=True, launch_source=launch_source, jobs=jobs,
                             node=node, reuse_variants=variants)
            return {**result, "reuseDecision": "variant-switch"}
        result = restart(session, target_only=target_only, launch_source=launch_source, jobs=jobs,
                         node=node if target_only else None)
        return {**result, "reuseDecision": "target-restart" if target_only else "resume"}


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
    print(f"Worker start session={session.id} attempt={session.attempt}", file=sys.stderr, flush=True)
    spec = _effective_input(session.state)
    prepared = False
    restart_node = session.state.get("restartNode", spec["target"]) if session.state["launchMode"] == "target" else None
    try:
        with _launch_lock(session.directory, timeout=5):
            session.check_cancel()
            session.update(status="starting")
        nodes, projects, observation = _launch_plan(session, spec)
        data, plan = session.plan
        fingerprint = sha256(json.dumps([data, plan], sort_keys=True).encode()).hexdigest()
        if restart_node is not None:
            manifest = runtime._session(session.directory)
            if manifest is None or manifest["id"] != session.id:
                raise SandboxError("restart_target_unavailable", "start a full sandbox first")
            graph = _runtime_graph(session, manifest)
            if nodes.get(restart_node, {}).get("runner") not in ("process", "compose"):
                raise SandboxError("restart_target_unavailable", "target reuse requires a managed process or Compose target")
            if set(graph["nodes"]) - {restart_node} != nodes.keys() - {restart_node}:
                raise SandboxError("dependency_settings_changed", "dependency graph changed; use a full restart")
            for node in nodes.keys() - {restart_node}:
                nodes[node]["phase"] = graph["nodes"][node]["phase"]
        session.update(nodes=nodes, projects=sorted(set(session.state["projects"]) | set(projects)), order=plan["order"],
                       observationEdge=getattr(observation, "edge", None))
        with (observation.proxy(data, plan) if observation is not None else nullcontext()) as urls:
            session.injection_urls = urls
            can_verify = plan["steps"][-1]["runner"] in ("process", "compose", "group")
            with _port_locks(session, restart_node):
                result = runtime.prepare(spec["project"], spec["target"], emit=session.emit, sandbox=session)
                prepared = True
                with session.control():
                    session.check_cancel()
                    session.update(status="debug-ready" if "runConfiguration" in result else "ready", result=result,
                                   planFingerprint=fingerprint, verificationRuns=can_verify, httpRecording=can_verify)
            if can_verify:
                from .sandbox_recording import LiveRecorder

                with LiveRecorder(session, data, plan) as recorder:
                    _await_verifications(session, observation, data, plan, recorder)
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
    except Exception:
        traceback.print_exc()
        if _session(session.id).attempt == session.attempt:
            session.update(status="failed", error={"code": "worker_exception", "message": "inspect the worker log"})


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


def _run_directories(directory, excluding=()):
    parent = directory / "verifications"
    runtime._artifact_path(directory, parent)
    for run in parent.glob("*"):
        if run.name not in excluding and re.fullmatch(r"[0-9a-f]{32}", run.name):
            runtime._artifact_path(directory, run)
            yield run


def _publish_verification(run, request):
    # Admissions hold session.control(). Invalidate before publication so a
    # crash can only leave a slower history scan, never a stale success.
    latest = run.parent / "latest.json"
    runtime._artifact_path(run.parent, latest)
    runtime._state_io(lambda: latest.unlink(missing_ok=True))
    _write(run / "request.json", request)
    try:
        _write(latest, {"runId": run.name})
    except OSError:
        # The worker can already see this request. Do not invite resubmission.
        pass


def _indexed_run(directory):
    latest = directory / "verifications" / "latest.json"
    runtime._artifact_path(directory, latest)
    entry = _read(latest)
    if entry is None:
        if not latest.exists():
            return None
        entry = _read(latest)
    run_id = entry.get("runId") if isinstance(entry, dict) else None
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise SandboxError("verification_request_invalid", REMEDIATIONS["verification_request_invalid"])
    return run_id


def _verification_request(run, attempt):
    path = run / "request.json"
    try:
        runtime._artifact_path(run, path)
        request = _read(path)
        if request is None:
            if not path.exists() and not (run / "result.json").exists():
                return None
            request = _read(path)
        if (isinstance(request, dict) and request.get("attempt") == attempt
                and type(request.get("createdAt")) in (int, float)
                and isinstance(request.get("scenario"), str) and "baseline" in request):
            return request
    except (OSError, ValueError):
        pass
    raise SandboxError("verification_request_invalid", REMEDIATIONS["verification_request_invalid"])


def _invalid_request(attempt, run_id):
    return {"runId": run_id, "attempt": attempt, "createdAt": 0, "status": "failed",
            "verdict": "INCONCLUSIVE", "evidenceStatus": "invalid",
            "error": {"code": "verification_request_invalid", "message": REMEDIATIONS["verification_request_invalid"]}}


def _evidence_binding(run, pending, verdict, files):
    payload = json.dumps([run.name, pending, verdict, files], sort_keys=True, allow_nan=False)
    return sha256(payload.encode()).hexdigest()


def _intact_evidence(run, pending, record):
    files = record.get("evidence")
    if not isinstance(files, dict) or record.get("evidenceSha256") != _evidence_binding(
            run, pending, record.get("verdict"), files):
        return False
    paths = {"report": "report.json", "observation": "observation.json"}
    if pending.get("baselineSha256"):
        paths["baselineSnapshot"] = "baseline.json"
    for key, name in paths.items():
        path = run / name
        runtime._artifact_path(run, path)
        expected = files.get(key)
        if (record.get(key) != str(path) or not isinstance(expected, dict) or not path.is_file()
                or path.stat().st_size != expected.get("bytes") or file_digest(path) != expected):
            return False
    return True


def _unconfirmed(record, state):
    return {**record, "evidenceStatus": state, "recordedVerdict": record.get("verdict"),
            "verdict": "INCONCLUSIVE", "error": {"code": "verification_evidence_invalid",
                                                 "message": REMEDIATIONS["verification_evidence_invalid"]}}


def _run_record(session, run, pending):
    result = {"runId": run.name, "attempt": pending["attempt"], "scenario": pending["scenario"],
              "baseline": pending.get("baselineSource", pending["baseline"]), "createdAt": pending["createdAt"]}
    if pending.get("baselineSha256"):
        result.update(baselineSnapshot=str(run / "baseline.json"), baselineSha256=pending["baselineSha256"])
    try:
        path = run / "result.json"
        runtime._artifact_path(run, path)
        outcome = _read(path)
        if outcome is None:
            # The worker publishes "running" before creating any observation.
            outcome = _read(path) if path.exists() or (run / "observation.json").exists() else {"status": "queued"}
        if not isinstance(outcome, dict) or outcome.get("status") not in (*PENDING_RUN, "complete", "failed"):
            return _unconfirmed({**result, "status": "failed"}, "invalid")
        result = {**outcome, **result}
        if result["status"] == "complete":
            if "evidenceSha256" not in result:
                return _unconfirmed(result, "unverified")
            if not _intact_evidence(run, pending, result):
                return _unconfirmed(result, "invalid")
            result["evidenceStatus"] = "intact"
    except (OSError, ValueError, RecursionError):
        return _unconfirmed({"status": "failed", **result}, "invalid")
    if result["status"] in PENDING_RUN and (
            pending["attempt"] != session.attempt or not _worker_alive(session.state) or session.state["status"] != "ready"):
        result.update(status="interrupted", error={"code": "attempt_ended", "message": "the verification attempt ended"})
    return result


def _attempt_verifications(session, directory, attempt, only=None):
    results = []
    if only is None:
        runs = _run_directories(directory)
    elif only.startswith("legacy-"):
        runs = ()
    else:
        run = directory / "verifications" / only
        runtime._artifact_path(directory, run)
        runs = (run,)
    for run in runs:
        try:
            pending = _verification_request(run, attempt)
        except SandboxError:
            results.append(_invalid_request(attempt, run.name))
            continue
        if pending:
            results.append(_run_record(session, run, pending))
    # Keep results written by the single-run session contract readable.
    if only is None or only == f"legacy-{attempt}":
        previous = session.state if attempt == session.attempt else _read(directory / "outcome.json") or {}
        if legacy := previous.get("verification"):
            record = {"runId": f"legacy-{attempt}", "attempt": attempt, "createdAt": previous.get("createdAt", 0), **legacy}
            results.append(_unconfirmed(record, "unverified") if record.get("status") == "complete" else record)
    try:
        latest = _indexed_run(directory) if only is None else None
    except (OSError, ValueError):
        latest = None
        results.append(_invalid_request(attempt, None))
    if latest and not any(item["runId"] == latest for item in results):
        # A concurrent submission may have landed after directory enumeration.
        selected = _attempt_verifications(session, directory, attempt, only=latest)
        results.extend(selected or [_invalid_request(attempt, latest)])
    return sorted(results, key=lambda item: (item["runId"] == latest, item["createdAt"], item["runId"]))


def _validate_wait(wait_ms):
    if type(wait_ms) is not int or not 0 <= wait_ms <= 20000:
        raise SandboxError("invalid_wait", "use a wait of 0–20000 ms")


def _wait_for(session, wait_ms, read, pending):
    _validate_wait(wait_ms)
    deadline = time.monotonic() + wait_ms / 1000
    while True:
        result = read(session)
        remaining = deadline - time.monotonic()
        if result["status"] not in pending or remaining <= 0:
            return session, result
        time.sleep(min(0.2, remaining))
        session = _session(session.id)


def verifications(session, run=None, wait_ms=0):
    if run:
        if not re.fullmatch(r"[0-9a-f]{32}|legacy-[1-9][0-9]*", run):
            raise SandboxError("unknown_verification", "verification run not found in this session")

        def selected(current):
            for attempt in range(current.attempt, 0, -1):
                records = _attempt_verifications(current, current.directory_for_attempt(attempt), attempt, only=run)
                if records:
                    return records[0]
            raise SandboxError("unknown_verification", "verification run not found in this session")

        return _wait_for(session, wait_ms, selected, PENDING_RUN)[1]
    if wait_ms:
        raise SandboxError("invalid_wait", "select a verification run ID to wait for its result")
    records = [record for attempt in range(1, session.attempt + 1)
               for record in _attempt_verifications(session, session.directory_for_attempt(attempt), attempt)]
    return {"status": "ok", "runs": records, "latest": records[-1]["runId"] if records else None}


def scenario_draft(session, run, name=None):
    if not isinstance(run, str) or not re.fullmatch(r"[0-9a-f]{32}", run):
        raise SandboxError("unknown_verification", "select a completed verification run ID")
    record = verifications(session, run)
    if record.get("evidenceStatus") != "intact":
        raise SandboxError("scenario_draft_unavailable", "complete a verification run with intact evidence")
    directory = session.directory_for_attempt(record["attempt"]) / "verifications" / run
    pending = _verification_request(directory, record["attempt"])
    if (not pending or record["evidenceSha256"] != _evidence_binding(
            directory, pending, record["verdict"], record["evidence"])):
        raise SandboxError("scenario_draft_unavailable", "verification inputs changed during export")
    observed = directory / "observation.json"
    runtime._artifact_path(directory, observed)
    content = read_document_bytes(observed, "observation")
    if sha256(content).hexdigest() != record["evidence"]["observation"]["sha256"]:
        raise SandboxError("scenario_draft_unavailable", "verification observation changed during export")
    observation = decode_document(content.decode("utf-8"), "observation")
    target = observation["target"]
    if observation["coverage"] != "observed" or target is None:
        raise SandboxError("scenario_draft_unavailable", "the run needs a recorded response and complete observation")
    draft = {**pending["document"], "expect": {"status": target["status"], "fields": target["fields"]}}
    if name is not None:
        draft["name"] = name
    validate_document(draft, "scenario")
    return {"status": "draft", "runId": run, "attempt": record["attempt"], "reviewRequired": True,
            "draft": draft}


def _latest_verification(session):
    directory = session.attempt_directory
    try:
        if run_id := _indexed_run(directory):
            records = _attempt_verifications(session, directory, session.attempt, only=run_id)
            return records[0] if records else _invalid_request(session.attempt, run_id)
        candidates = [(pending["createdAt"], run.name) for run in _run_directories(directory)
                      if (pending := _verification_request(run, session.attempt))]
    except (OSError, ValueError):
        return _invalid_request(session.attempt, None)
    if session.state.get("verification"):
        candidates.append((session.state.get("createdAt", 0), f"legacy-{session.attempt}"))
    if candidates:
        records = _attempt_verifications(session, directory, session.attempt, only=max(candidates)[1])
        if records:
            return records[0]
    return None


def status(session, wait_ms=0, compact=False):
    if wait_ms:
        def startup(current):
            if current.state["status"] in STARTING:
                return _status(current)
            return current.state

        session, _ = _wait_for(session, wait_ms, startup, (*STARTING, "cancelling"))
    with ExitStack() as locks:
        try:
            locks.enter_context(runtime._lock(session.health_directory, create=False))
        except RegistryError:
            result = {**_status(session), "healthProbeDeferred": True}
        else:
            result = _status(session, probe=True)
    if latest := _latest_verification(session):
        result["verification"] = latest
    if session.state.get("dataJob") and "dataJobStatus" not in result:
        from . import sandbox_data_jobs

        try:
            job = sandbox_data_jobs.status(session)
            result["dataJobStatus"] = job["jobStatus"]
        except (OSError, RegistryError, ValueError) as error:
            result.setdefault("issues", []).append(_diagnostic(error, "unknown_data_job"))
    result["nodes"] = {node: {key: value for key, value in info.items() if key != "readiness"}
                       for node, info in result["nodes"].items()}
    if "sessionIdentity" not in result:
        result["sessionIdentity"] = _session_identity(session, [])
    return _compact_status(result) if compact else result


def _capture_run(observation, data, plan, run, pending):
    from verifier.compare_observations import compare_observations
    active = _plan_observation(pending["document"], data, plan)
    if active.scenario["schemaVersion"] == 1:
        if getattr(observation, "edge", None) != active.edge:
            raise SandboxError("scenario_rewire_required", "restart the target with this HTTP scenario first")
        capture = observation.recording_with(active)
    else:
        capture = nullcontext()
    baseline = None
    files = {}
    if pending["baseline"]:
        snapshot = run / "baseline.json"
        runtime._artifact_path(run, snapshot)
        if not pending.get("baselineSha256") or not snapshot.is_file():
            raise SandboxError("baseline_snapshot_missing", "submit a new verification request with the reviewed baseline")
        content = read_document_bytes(snapshot, "observation")
        if sha256(content).hexdigest() != pending["baselineSha256"]:
            raise SandboxError("baseline_snapshot_changed", "the saved baseline no longer matches the request")
        baseline = decode_document(content.decode("utf-8"), "observation")
        if not _baseline_matches(baseline, active, plan):
            raise SandboxError("baseline_mismatch", "select a baseline for this scenario, profile, variants and route")
        files["baselineSnapshot"] = {"sha256": pending["baselineSha256"], "bytes": len(content)}
    with capture:
        recording = active.capture(plan)
    destination = run / "observation.json"
    files["observation"] = _write_artifact(destination, recording, limit=MAX_OBSERVATION_BYTES)
    if baseline is not None:
        report = compare_observations(baseline, recording)
    elif recording.get("checks"):
        report = compare_observations(recording, recording)
    else:
        report = {"verdict": "INCONCLUSIVE", "reason": "a baseline is required for this observation"}
    path = run / "report.json"
    files["report"] = _write_artifact(path, {**report, "observation": str(destination)})
    return {"status": "complete", "verdict": report["verdict"], "report": str(path), "observation": str(destination),
            "evidence": files, "evidenceSha256": _evidence_binding(run, pending, report["verdict"], files)}


def _await_verifications(session, observation, data, plan, recorder):
    directory = session.attempt_directory
    completed = set()
    while (manifest := runtime._session(session.directory)) and manifest.get("attempt", 1) == session.attempt:
        recorder.poll()
        queued = []
        for run in _run_directories(directory, excluding=completed):
            try:
                pending = _verification_request(run, session.attempt)
            except SandboxError:
                continue
            if pending:
                queued.append((pending["createdAt"], run, pending))
        if not queued or _session(session.id).attempt != session.attempt:
            time.sleep(0.2)
            continue
        _, run, pending = min(queued)
        try:
            with _launch_lock(session.directory, timeout=5), _launch_lock(session.health_directory, timeout=5):
                current = _session(session.id)
                if current.attempt != session.attempt or not runtime._session(session.directory):
                    continue
                _write(run / "result.json", {"status": "running"})
                try:
                    if _status(current, probe=True)["status"] != "ready":
                        raise SandboxError("verification_unavailable", "the sandbox must pass readiness before verification")
                    outcome = _capture_run(observation, data, plan, run, pending)
                except (OSError, ValueError) as error:
                    outcome = {"status": "failed", "error": _diagnostic(error, "verification_failed")}
                except Exception:
                    traceback.print_exc()
                    outcome = {"status": "failed", "error": {"code": "verification_exception", "message": "inspect the worker log"}}
                _write(run / "result.json", outcome)
                completed.add(run.name)
        except SandboxError as error:
            if error.code != "busy":
                raise


def _baseline_matches(baseline, active, plan):
    if (baseline["schemaVersion"] != active.scenario["schemaVersion"]
            or baseline["scenarioDigest"] != active.digest or baseline["scenario"] != active.scenario["name"]
            or baseline["profile"] != plan["profile"]
            or baseline["variants"] != {step["node"]: step["variant"] for step in plan["steps"]}):
        return False
    if baseline["schemaVersion"] == 1:
        return baseline["edge"] == active.edge
    return baseline["targetNode"] == active.target_node


def verify(session, baseline=None, scenario=None, request_id=None, allowed_scenarios=None):
    with session.control():
        current = _session(session.id)
        if current.attempt != session.attempt:
            raise SandboxError("attempt_changed", "read the current sandbox attempt before verifying")
        session = current
        path = scenario or session.state.get("scenario", session.state["input"]["scenario"])
        if not path:
            raise SandboxError("scenario_required", "select a reviewed verification scenario")
        path = Path(path).resolve()
        if allowed_scenarios is not None and str(path) not in allowed_scenarios:
            raise SandboxError("scenario_not_approved", "this scenario is outside the configured MCP scenario list")
        try:
            document = read_document(path, "scenario")
        except (OSError, ValueError) as error:
            raise SandboxError("invalid_scenario", str(error)) from error
        value = {"scenario": str(path), "baseline": None, "document": document}
        baseline_source = str(Path(baseline).resolve()) if baseline else None
        if baseline:
            try:
                baseline_bytes = read_document_bytes(Path(baseline_source), "observation")
                decode_document(baseline_bytes.decode("utf-8"), "observation")
            except (OSError, ValueError) as error:
                raise SandboxError("invalid_baseline", str(error)) from error
            value["baselineSha256"] = sha256(baseline_bytes).hexdigest()
        run_id = sha256(f"{session.attempt}:{request_id}".encode()).hexdigest()[:32] if request_id else uuid.uuid4().hex
        run = session.attempt_directory / "verifications" / run_id
        runtime._artifact_path(session.directory, run)
        snapshot = run / "baseline.json"
        if baseline:
            # Older workers also read the preserved bytes using the existing baseline field.
            value.update(baseline=str(snapshot), baselineSource=baseline_source)
        if existing := _verification_request(run, session.attempt):
            saved = {key: existing.get(key) for key in value}
            if json.dumps(saved, sort_keys=True) != json.dumps(value, sort_keys=True):
                raise SandboxError("request_conflict", "the verification request ID already identifies different inputs")
            return _run_record(session, run, existing)
        if not session.state.get("verificationRuns") or not _worker_alive(session.state) or _status(session)["status"] != "ready":
            raise SandboxError("verification_unavailable", "start or restart a ready headless sandbox before verification")
        if document["schemaVersion"] == 1:
            edge = session.state.get("observationEdge") or {}
            if (edge.get("dependency"), edge.get("endpoint")) != (document["dependency"], document["dependencyEndpoint"]):
                raise SandboxError("scenario_rewire_required", "restart the target with this HTTP scenario first")
        run.mkdir(parents=True, exist_ok=True)
        if baseline:
            runtime._artifact_path(run, snapshot)
            with open(snapshot, "wb", opener=_private_file) as stream:
                stream.write(baseline_bytes)
        request = {**value, "attempt": session.attempt, "createdAt": _now()}
        _publish_verification(run, request)
        return _run_record(session, run, request)


def logs(session, node=None, cursor=None, limit=100, wait_ms=0, tail=False, contains=None):
    if not 1 <= limit <= 200 or not 0 <= wait_ms <= 5000:
        raise SandboxError("invalid_log_query", "use a log limit of 1–200 and wait of 0–5000 ms")
    if tail and cursor:
        raise SandboxError("invalid_log_query", "choose either tail or an existing cursor")
    if contains is not None and (not isinstance(contains, str) or not 1 <= len(contains) <= 256):
        raise SandboxError("invalid_log_query", "use a literal log search of 1–256 characters")
    selection = {"session": session.id}
    epoch = session.state.get("logEpoch", 0)
    if epoch:
        selection["epoch"] = epoch
    if contains:
        selection["filter"] = sha256(contains.casefold().encode()).hexdigest()
    nodes = list(session.state["nodes"]) if node is None else [node]
    if any(item not in session.state["nodes"] for item in nodes):
        raise SandboxError("unknown_node", "node is outside this sandbox")
    paths = {name: session.log_path(name) for name in nodes}
    try:
        decoded = json.loads(cursor) if cursor else {**selection, "offsets": {}}
        if (not isinstance(decoded, dict) or decoded.get("session") != session.id
                or decoded.get("filter") != selection.get("filter") or decoded.get("epoch", 0) != epoch):
            raise ValueError
        offsets = decoded.get("offsets")
        if (not isinstance(offsets, dict) or any(key not in nodes or type(value) is not int or value < 0
                                                for key, value in offsets.items())):
            raise ValueError
    except ValueError as error:
        raise SandboxError("invalid_cursor", "log cursor does not match this selection") from error
    deadline = time.monotonic() + wait_ms / 1000
    expired = set()
    while True:
        records, missing = [], []
        for name, path in paths.items():
            try:
                rows, truncated, high = read_logs(path, offsets.get(name, 0), limit + 1, tail=tail, contains=contains)
            except sqlite3.Error:
                missing.append(name)
                continue
            if not path.is_file():
                missing.append(name)
            if truncated:
                expired.add(name)
            if tail or not rows:
                offsets[name] = high
            records.extend((when, name, seq, message) for seq, when, message in rows)
        if records or time.monotonic() >= deadline:
            break
        time.sleep(min(0.15, max(0, deadline - time.monotonic())))
    events = []
    size = 0
    for when, name, seq, message in sorted(records, reverse=tail)[:limit]:
        size += len(message.encode("utf-8")) + 100
        if size > 65536:
            break
        if not tail:
            offsets[name] = seq
        events.append({"time": when, "node": name, "stream": "combined", "text": message})
    if tail:
        events.reverse()
    artifacts = {name: str(path.with_suffix(".txt")) for name, path in paths.items() if path.with_suffix(".txt").is_file()}
    capture_issues = {name: codes for name, path in paths.items()
                      if (codes := [code for code in CAPTURE_ISSUES if path.with_suffix("." + code).is_file()])}
    return {"events": events, "cursor": json.dumps({**selection, "offsets": offsets}, separators=(",", ":")),
            "hasMore": not tail and len(records) > len(events), "tailTruncated": tail and len(records) > len(events),
            "expiredNodes": sorted(expired), "unavailableNodes": missing, "artifacts": artifacts,
            "captureIssues": capture_issues}


def _reset_resources(session, *, kinds=("volumes", "networks")):
    projects = session.state["projects"]
    objects = {kind: [] for kind in kinds}
    for kind in objects:
        for project in projects:
            command = "volume" if kind == "volumes" else "network"
            names = runtime._podman([command, "ls", "--format", "{{.Name}}", "--filter",
                                     "label=com.docker.compose.project=" + project])
            objects[kind].extend(name for name in names.splitlines() if name.startswith(project + "_"))
    if "volumes" in objects:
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


def _inventory_sessions(filters, session_id, *, issues=None):
    if session_id:
        yield _session(session_id, filters)
        return
    base = ROOT / ".local" / "sandboxes"
    runtime._artifact_path(ROOT, base)
    for directory in sorted(base.glob("*")):
        if not re.fullmatch(r"[0-9a-f]{32}", directory.name):
            continue
        try:
            session = Session(directory.name)
            if session.state and all(session.state["input"].get(key) == value for key, value in filters.items()):
                yield session
        except (OSError, ValueError, RuntimeError):
            # Unreadable metadata cannot establish that this session is in MCP scope.
            if issues is not None and not filters:
                issues.append({"code": "invalid_session_record", "sessionId": directory.name})


def _port_ownership(error, scope, engine):
    candidates, visible = [], set()
    for session in _inventory_sessions({}, None):
        try:
            nodes = {node for node, info in session.state["nodes"].items()
                     if any(entry["port"] == error.port and entry["protocol"] == error.transport
                            for entry in _recorded_ports(info))}
            if not nodes:
                continue
            manifest = runtime._session(session.directory)
            if manifest and manifest.get("id") == session.id:
                candidates.append((manifest, nodes))
                if not scope or all(session.state["input"].get(key) == value for key, value in scope.items()):
                    visible.add(session.id)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            continue
    matches = set(sandbox_inventory.port_owners(candidates, error.address, error.port, error.transport, engine))
    owners = [{"sessionId": session_id, "node": node, "runner": runner}
              for session_id, node, runner in sorted(matches) if session_id in visible]
    return {"kind": "injector_sandbox" if matches else "unattributed", "owners": owners,
            "hasOutOfScopeOwner": any(session_id not in visible for session_id, _, _ in matches),
            "nextAction": "inspect_existing_session" if owners else "choose_another_port"}


def _recorded_ports(info):
    if "ports" in info:
        return info["ports"]
    return [{"protocol": "tcp", **address} for address in info.get("endpoints", {}).values()]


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
            try:
                manifest = runtime._session(directory)
            except runtime.InvalidManifest as error:
                yield {"project": project, "registry": registry, "manifest": str(directory / "session.json"),
                       "resources": [], "issues": [{"code": error.code}], "ports": [], "actions": []}, set()
                continue
            if not manifest:
                continue
            resources, issues, processes = sandbox_inventory.inspect(manifest["id"], manifest)
            ports = []
            try:
                if not all(isinstance(manifest.get(key), str) for key in ("target", "profile")):
                    raise RegistryError("missing target or profile")
                data, plan = runtime.select_plan(root, manifest["target"], manifest["profile"], registry=path)
                nodes = {node["id"]: node for node in data["nodes"]}
                for step in plan["steps"]:
                    ports.extend(_variant_ports(nodes[step["node"]]["variants"][step["variant"]]))
            except (RegistryError, OSError) as error:
                issues.append({"code": "legacy_plan_unavailable", "message": str(error)})
            yield {"sessionId": manifest["id"], "project": project, "registry": registry,
                   "manifest": str(directory / "session.json"), "resources": resources, "issues": issues,
                   "ports": ports, "actions": ["stop", "recover"]}, processes


def inventory(*, doctor, scope=None, registry=None, project=None, session_id=None, include_archived=False):
    filters = _inventory_filters(registry, project, scope)
    records, locations, process_ids, claims = [], set(), set(), set()
    inventory_issues = []
    for session in _inventory_sessions(filters, session_id, issues=inventory_issues):
        state = session.state
        if state.get("archivedAt") is not None and not (doctor or session_id or include_archived):
            continue
        spec = state["input"]
        locations.add((spec["project"], spec["registry"]))
        try:
            manifest = runtime._session(session.directory)
        except runtime.InvalidManifest as error:
            inventory_issues.append({"code": error.code, "sessionId": session.id})
            continue
        mismatched = manifest and manifest["id"] != session.id
        # A stopped or reset session can still be inspected explicitly for leftovers.
        engine = state.get("engine") if doctor or (manifest and manifest.get("containerIdentity")) else None
        inspection = (([], [{"code": "manifest_identity_mismatch"}], set()) if mismatched
                      else sandbox_inventory.inspect(session.id, manifest, engine, include_children=doctor))
        resources, issues, processes = inspection
        current = _status(session, inspection, manifest=manifest)
        issues = current.get("issues", issues)
        if state["status"] in ("ready", "debug-ready") and manifest is None:
            issues.append({"code": "missing_manifest"})
        if state["status"] in STARTING and not _worker_alive(state):
            issues.append({"code": "worker_exited"})
        expected = {node for node, entry in state["nodes"].items() if entry["runner"] in ("process", "compose")}
        if state["status"] in ("ready", "debug-ready") and manifest and not mismatched:
            for node in sorted(expected - {item["node"] for item in resources}):
                issues.append({"code": "missing_resource_record", "node": node})
        ports = [port for node in sorted(expected) for port in _recorded_ports(state["nodes"][node])]
        records.append({"sessionId": session.id, "attempt": session.attempt, "status": current["status"],
                        "sessionIdentity": _session_identity(session, resources),
                        "recordedStatus": state["status"], "input": spec, "resources": resources, "issues": issues,
                        "endpoints": {node: entry["endpoints"] for node, entry in state["nodes"].items()}, "ports": ports})
        if "archivedAt" in state:
            records[-1]["archivedAt"] = state["archivedAt"]
        for field in ("dataJob", "restorePending"):
            if field in state:
                records[-1][field] = state[field]
        if doctor and (session_id or state["status"] != "reset"):
            claims.update((port["protocol"], port["port"]) for port in ports)
            process_ids.update(processes)
    result = {"status": "ok", "sessions": records}
    if inventory_issues:
        result.update(issues=inventory_issues, partial=True)
    if doctor:
        from .sandbox_broker import broker_health

        result["broker"] = broker_health()
        if "project" in filters or not filters or not locations:
            path = filters.get("registry")
            try:
                root = Path(filters["project"]) if "project" in filters else source_project(registry=path)
                locations.add((str(root), str(registry_path(root, path))))
            except RegistryError as error:
                result.setdefault("issues", []).append(_diagnostic(error, "legacy_scope_unavailable"))
        legacy = []
        for row, processes in _legacy_inventory(locations):
            legacy.append(row)
            claims.update((port["protocol"], port["port"]) for port in row["ports"])
            process_ids.update(processes)
        listeners, available = sandbox_inventory.port_listeners(claims, process_ids)
        result.update(legacySessions=legacy, portListeners=listeners, portInspectionAvailable=available)
    return result


def _spring_directories(session):
    for attempt in range(1, session.attempt + 1):
        path = session.directory_for_attempt(attempt) / "spring"
        runtime._artifact_path(session.directory, path)
        if path.exists():
            yield attempt, path


def _current_data_session(session):
    current = _session(session.id)
    if current.attempt != session.attempt:
        raise SandboxError("attempt_changed", "read sandbox status before submitting a data operation")
    return current


def _archive_session(session):
    _require_idle_data(session)
    if session.state["status"] in STARTING and _worker_alive(session.state):
        raise SandboxError("busy", "cancel startup and wait for rollback before archiving")
    with runtime._lock(session.directory), session.control():
        session = _current_data_session(session)
        _require_idle_data(session)
        if session.state["status"] in STARTING and _worker_alive(session.state):
            raise SandboxError("busy", "cancel startup and wait for rollback before archiving")
        if not session.state.get("archivedAt"):
            runs = _attempt_verifications(session, session.attempt_directory, session.attempt)
            if any(run["status"] in PENDING_RUN for run in runs):
                raise SandboxError("busy", "wait for verification to finish before archiving")
            session.update(archivedAt=_now())
        return {"status": "archived", "archivedAt": session.state["archivedAt"],
                "nextAction": {"code": "inspect_retained_resources",
                               "message": "Use sandbox doctor with this session ID to inspect retained resources."}}


def cleanup(session, *, reset=False, preview=False):
    _require_idle_data(session)
    if session.state["status"] in STARTING and _worker_alive(session.state):
        raise SandboxError("busy", "cancel startup and wait for rollback before stopping or resetting")
    with runtime._lock(session.directory):
        session = _current_data_session(session)
        _require_idle_data(session)
        if session.state["status"] in STARTING and _worker_alive(session.state):
            raise SandboxError("busy", "cancel startup and wait for rollback before stopping or resetting")
        result = _cleanup_locked(session, reset=reset, preview=preview)
        if not preview and result["status"] in ("stopped", "reset") and session.state.get("dataJobOperation") in ("stop", "reset"):
            # The synchronous retry supersedes the previous cleanup job. Its saved result remains addressable by ID.
            session.state.pop("dataJob", None)
            session.state.pop("dataJobOperation", None)
            session.update()
        return result


def _cleanup_locked(session, *, reset=False, preview=False, progress=lambda event: None):
    progress({"phase": "inspect-owned-resources"})
    restore_work = sandbox_snapshots.restore_workspace(session)
    if session.state["status"] == "reset" and not preview and not session.state.get("restorePending") and not restore_work.exists():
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
    spring = list(_spring_directories(session)) if reset else []
    orphans = []
    if engine:
        expected = {item["node"] for item in active.get("resources", []) if item["type"] == "compose"}
        ids = runtime._containers("io.injector.session=" + session.id)
        orphans = [item["Id"] for item in runtime._podman_inspect(ids)
                   if item["Config"]["Labels"].get("io.injector.node") not in expected]
    if preview:
        return {"status": "preview", "resources": [item["node"] for item in active.get("resources", [])],
                "orphanedContainers": orphans, "scratch": str(storage) if storage.is_dir() else None,
                "springDirectories": [str(path) for _, path in spring],
                "restoreStaging": str(restore_work) if restore_work.exists() else None,
                "snapshotsRetained": [item["snapshotId"] for item in sandbox_snapshots.snapshots(session)["snapshots"]],
                **objects}
    try:
        if engine and not session.state.get("engine"):
            session.set_engine(engine)
        def stopping(event):
            session.emit(event)
            progress(event)

        runtime._stop(session.directory, stopping)
        if orphans:
            runtime._podman(["rm", "-f", *orphans])
    except (RegistryError, OSError, psutil.Error) as error:
        failures = [{"kind": "workload", "message": str(error)}]
        session.update(status="cleanup_failed", cleanupErrors=failures)
        return {"status": "cleanup_failed", "errors": failures}
    failures = []
    progress({"phase": "remove-owned-data" if reset else "finalize-stop"})
    if reset and storage.is_dir():
        try:
            shutil.rmtree(storage)
        except OSError:
            failures.append({"resource": str(storage), "kind": "scratch", "message": "scratch removal failed"})
    if reset and restore_work.is_dir():
        try:
            shutil.rmtree(restore_work)
        except OSError:
            failures.append({"resource": str(restore_work), "kind": "restore_staging", "message": "restore staging removal failed"})
    if reset:
        for attempt, configs in spring:
            try:
                shutil.rmtree(configs)
            except OSError:
                failures.append({"kind": "spring_config", "attempt": attempt,
                                 "message": "Spring configuration removal failed"})
        if not any(item["kind"] == "spring_config" for item in failures):
            session.state.pop("springConfigs", None)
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
    if state == "reset":
        session.state.pop("restorePending", None)
    for node in session.state["nodes"].values():
        if node["runner"] in ("alias", "group"):
            node["phase"] = "stopped"
    session.state.pop("error", None)
    session.state.pop("waitingForPort", None)
    session.update(status=state, cleanupErrors=failures)
    return {"status": state, "errors": failures}


def _require_idle_data(session):
    if session.state and session.state.get("dataJob"):
        from . import sandbox_data_jobs

        sandbox_data_jobs.require_idle(session)


def cleanup_action(session, operation, *, wait_ms=None, request_id=None):
    if wait_ms is not None or request_id is not None:
        from . import sandbox_data_jobs

        return sandbox_data_jobs.submit(session, operation, {}, request_id=request_id, wait_ms=wait_ms or 0)
    return cleanup(session, reset=operation == "reset")


def _execute_snapshot_action(session, operation, *, progress=lambda event: None, **options):
    if operation == "snapshot":
        return sandbox_snapshots.capture(session, _reset_resources, progress=progress, **options)
    if operation == "restore":
        result = sandbox_snapshots.restore(session, _reset_resources, progress=progress, **options)
        if result["status"] == "restored":
            result["nextAction"] = {"tool": "sandbox_restart", "arguments": {"session": session.id, "wait_ms": 10000}}
        elif result["status"] == "restore_failed":
            result["nextAction"] = {"tool": "sandbox_snapshots", "arguments": {"session": session.id}}
        return result
    return sandbox_snapshots.delete(session, progress=progress, **options)


def snapshot_action(session, operation, *, wait_ms=None, request_id=None, **options):
    if operation == "snapshots":
        return {**sandbox_snapshots.snapshots(session), "dataJob": session.state.get("dataJob")}
    if wait_ms is not None:
        _validate_wait(wait_ms)
    if operation == "snapshot" or options.get("confirm"):
        if wait_ms is not None or request_id is not None:
            from . import sandbox_data_jobs

            return sandbox_data_jobs.submit(session, operation, options, request_id=request_id, wait_ms=wait_ms or 0)
    _require_idle_data(session)
    with runtime._lock(session.directory):
        current = _current_data_session(session)
        _require_idle_data(current)
        if operation == "snapshot" or options.get("confirm"):
            from . import sandbox_data_jobs

            sandbox_data_jobs.require_cleanup_resolved(current)
        return _execute_snapshot_action(current, operation, **options)


def dispatch(operation, *, scope=None, **options):
    reply = {"schemaVersion": 1, "operation": operation}
    session_id = options.pop("session", None)
    if session_id is not None:
        reply["sessionId"] = session_id
    try:
        wait_ms = options.pop("wait_ms", 0) if operation in WAITABLE_ACTIONS else 0
        _validate_wait(wait_ms)
        sources = options.pop("spring_source", None) if operation in ("check", "spring-values") else None
        if sources:
            from .spring_values import scan

            paths = {**options, **(scope or {})}
            project = source_project(paths.get("project"), registry=paths.get("registry"))
            reply["springValues"] = scan(project, sources, inventory=options.pop("inventory", False)
                                         if operation == "spring-values" else False)
        if operation == "spring-values":
            if "springValues" not in reply:
                raise SandboxError("source_scope_required", "select at least one Spring source path")
            return {**reply, "status": "ok"}
        if operation == "capabilities":
            result = capabilities(**{**options, **(scope or {})})
        elif operation == "check":
            result = check(**{**options, **(scope or {})}, owner_scope=scope, spring_sources=sources)
        elif operation in ("start", "reuse"):
            result = (start if operation == "start" else reuse)(**{**options, **(scope or {})})
        elif operation == "list":
            result = inventory(doctor=False, scope=scope, session_id=session_id, **options)
        elif operation == "doctor":
            result = doctor(scope=scope, session_id=session_id, **options)
        elif operation == "storage":
            from . import sandbox_storage

            result = sandbox_storage.storage(scope=scope, session_id=session_id, **options)
        else:
            session = _session(session_id, scope)
            if operation == "status":
                result = status(session, **options)
            elif operation == "logs":
                result = logs(session, **options)
            elif operation == "prune-logs":
                from . import sandbox_storage

                result = sandbox_storage.prune_logs(session, **options)
            elif operation == "verify":
                result = verify(session, **options)
            elif operation == "verifications":
                result = verifications(session, **options)
            elif operation == "scenario-draft":
                result = scenario_draft(session, **options)
            elif operation in ("record-start", "record-status", "record-stop"):
                from .sandbox_recording import control

                result = control(session, operation, **options)
            elif operation == "kafka-offsets":
                from .kafka_offsets import capture

                result = capture(session, **options)
            elif operation == "stop":
                result = _archive_session(session) if options.pop("abandon", False) else cleanup_action(session, operation, **options)
            elif operation == "reset":
                confirm, preview = options.get("confirm", False), options.get("preview")
                if preview is False and confirm is not True:
                    raise SandboxError("confirmation_required", "RESET requires explicit confirmation")
                if preview is True and confirm is True:
                    raise SandboxError("conflicting_reset_options", "choose preview or confirmation")
                if confirm is True:
                    result = cleanup_action(session, operation, wait_ms=options.get("wait_ms"), request_id=options.get("request_id"))
                else:
                    result = cleanup(session, reset=True, preview=True)
            elif operation in ("restart", "restart-target"):
                result = restart(session, target_only=operation == "restart-target", **options)
            elif operation == "cancel":
                result = cancel(session)
            elif operation in ("snapshot", "snapshots", "restore", "snapshot-delete"):
                result = snapshot_action(session, operation, **options)
            elif operation == "data-status":
                from . import sandbox_data_jobs

                result = sandbox_data_jobs.status(session, **options)
            else:
                raise SandboxError("unknown_operation", "unknown sandbox operation")
        if wait_ms and result.get("status") != "blocked":
            if operation == "verify":
                reply["runId"] = result["runId"]
                if result["status"] in PENDING_RUN:
                    result = verifications(session, result["runId"], wait_ms)
                if result["status"] in PENDING_RUN:
                    result["nextAction"] = {"tool": "sandbox_verifications", "arguments": {
                        "session": session_id, "run": result["runId"], "wait_ms": wait_ms}}
            else:
                reply["sessionId"] = result["sessionId"]
                if "reuseDecision" in result:
                    reply["reuseDecision"] = result["reuseDecision"]
                current = status(_session(result["sessionId"], scope), wait_ms, compact=True)
                if current["attempt"] != result["attempt"]:
                    raise SandboxError("attempt_changed", "another attempt started while waiting; read sandbox status")
                result = current
        return {**reply, **result}
    except (OSError, RegistryError, ValueError, sqlite3.Error, psutil.Error) as error:
        diagnostic = _diagnostic(error, "invalid_plan" if operation in ("check", "capabilities") else "runtime_error")
        if operation == "capabilities":
            reply["remediations"] = REMEDIATIONS
        if diagnostic["code"] == "data_operation_busy":
            reply["nextAction"] = {"tool": "sandbox_data_status", "arguments": {
                "session": diagnostic["sessionId"], "job": diagnostic["jobId"], "wait_ms": 10000}}
        elif diagnostic["code"] == "data_request_stale":
            reply["nextAction"] = {"tool": "sandbox_status", "arguments": {"session": diagnostic["sessionId"]}}
        return {**reply, "status": "error", "error": diagnostic}


def argument_parser():
    parser = argparse.ArgumentParser(prog="injector.py sandbox",
                                     epilog="MCP setup: sandbox broker --help and sandbox mcp --help")
    sub = parser.add_subparsers(dest="operation", required=True)
    catalog = sub.add_parser("capabilities")
    for flag in ("registry", "project", "target", "profile"):
        catalog.add_argument("--" + flag)
    catalog.add_argument("--variant", action="append")
    catalog.add_argument("--compact", action="store_true", help="show profiles and targets with an optional selected plan")
    spring = sub.add_parser("spring-values")
    spring.add_argument("--project", required=True)
    spring.add_argument("--spring-source", action="append", required=True)
    spring.add_argument("--inventory", action="store_true", help="classify literal VDC_KR defaults and mandatory keys")
    for operation in ("check", "start", "reuse"):
        begin = sub.add_parser(operation)
        begin.add_argument("--registry", required=True)
        begin.add_argument("--target", required=True)
        for argument in ("--project", "--profile", "--scenario"):
            begin.add_argument(argument)
        begin.add_argument("--variant", action="append")
        if operation == "reuse":
            begin.add_argument("--node", help="refresh this member when reusing a running group")
        if operation in ("start", "reuse"):
            begin.add_argument("--jobs", type=int, help="parallel launch jobs (1–16, default 4)")
            begin.add_argument("--wait-ms", type=int, default=0, help="wait up to 20000 ms and return compact status")
        if operation == "start":
            begin.add_argument("--request-id")
            begin.add_argument("--retry", action="store_true")
        elif operation == "check":
            begin.add_argument("--spring-vdc", action="append", help="also simulate _COUPANG_VDC for each selected VDC")
            begin.add_argument("--spring-source", action="append", help="scan a checkout-relative Java or Kotlin source path")
    for operation in ("list", "doctor"):
        command = sub.add_parser(operation)
        command.add_argument("--registry")
        command.add_argument("--project")
        if operation == "list":
            command.add_argument("--include-archived", action="store_true")
        if operation == "doctor":
            command.add_argument("--session")
            command.add_argument("--host", action="store_true")
            command.add_argument("--java-min", type=int)
            for flag in ("port", "fixture", "variant"):
                command.add_argument("--" + flag, action="append")
            for flag in ("target", "profile", "scenario"):
                command.add_argument("--" + flag)
    storage = sub.add_parser("storage")
    for flag in ("registry", "project", "session"):
        storage.add_argument("--" + flag)
    storage.add_argument("--limit", type=int, default=20)
    draft = sub.add_parser("scenario-draft", help="draft expectations from a recorded HTTP verification")
    draft.add_argument("--session", required=True)
    draft.add_argument("--run", required=True)
    draft.add_argument("--name")
    draft.add_argument("--output", type=Path, help="write a new scenario JSON file")
    begin_recording = sub.add_parser("record-start", help="open a temporary local HTTP recording URL on a ready sandbox")
    begin_recording.add_argument("--session", required=True)
    begin_recording.add_argument("--sequence", action="store_true", help="export one ordered replay for sequential requests")
    begin_recording.add_argument("--header", action="append", help="retain a reviewed business header, e.g. x-vdc")
    begin_recording.add_argument("--node", help="select an app within a group")
    begin_recording.add_argument("--endpoint", default="http")
    begin_recording.add_argument("--seconds", type=int, default=300)
    begin_recording.add_argument("--limit", type=int, default=16)
    begin_recording.add_argument("--include-json", action="store_true", help="save reviewed JSON request bodies for replay")
    begin_recording.add_argument("--response-field", action="append", help="response JSON pointer to assert")
    begin_recording.add_argument("--query-key", action="append", help="allow a query parameter in saved requests")
    begin_recording.add_argument("--origin", help="allow a local frontend origin that calls the recording URL")
    begin_recording.add_argument("--wait-ms", type=int, default=5000)
    for operation in ("record-status", "record-stop"):
        command = sub.add_parser(operation)
        command.add_argument("--session", required=True)
        command.add_argument("--recording", required=operation == "record-stop")
        if operation == "record-stop":
            command.add_argument("--wait-ms", type=int, default=10000)
    kafka = sub.add_parser("kafka-offsets", help="capture or compare log-end offsets for an owned broker")
    kafka.add_argument("--session", required=True)
    kafka.add_argument("--node", required=True)
    kafka.add_argument("--topic", required=True)
    kafka.add_argument("--port", type=int, default=9092, help="plaintext listener port inside the broker container")
    kafka.add_argument("--layout", choices=("apache", "bitnami"), default="apache")
    kafka.add_argument("--since", help="previous Kafka checkpoint ID")
    kafka.add_argument("--record-partition", type=int, help="sample committed record offsets in one changed partition")
    kafka.add_argument("--record-limit", type=int, default=20, help="show up to 100 record offsets")
    for operation in ("status", "logs", "verify", "verifications", "stop", "reset", "cancel", "restart", "restart-target",
                      "snapshot", "snapshots", "restore", "snapshot-delete", "data-status", "prune-logs"):
        command = sub.add_parser(operation)
        command.add_argument("--session", required=True)
        if operation in ("status", "verifications", "data-status", *WAITABLE_ACTIONS):
            command.add_argument("--wait-ms", type=int, default=0, help="wait up to 20000 ms for startup or a selected run")
        if operation == "status":
            command.add_argument("--compact", action="store_true", help="show progress, diagnostics and the next action")
        if operation == "logs":
            command.add_argument("--node")
            command.add_argument("--contains", help="case-insensitive literal search in retained masked lines")
            command.add_argument("--cursor")
            command.add_argument("--tail", action="store_true", help="read the latest retained events and return a live cursor")
            command.add_argument("--limit", type=int, default=100)
            command.add_argument("--wait-ms", type=int, default=0)
        elif operation == "verify":
            command.add_argument("--baseline")
            command.add_argument("--scenario")
            command.add_argument("--request-id")
        elif operation == "prune-logs":
            command.add_argument("--confirm", action="store_true", help="delete the exact previewed node logs")
            command.add_argument("--token", help="previewToken from the previous prune-logs result")
        elif operation == "verifications":
            command.add_argument("--run")
        elif operation in ("restart", "restart-target"):
            command.add_argument("--scenario")
            command.add_argument("--jobs", type=int, help="parallel launch jobs for this attempt")
            if operation == "restart-target":
                command.add_argument("--node", help="process or Compose member of a group target")
                command.add_argument("--variant", action="append", help="NODE=VARIANT for the node being restarted")
        elif operation == "stop":
            command.add_argument("--abandon", action="store_true", help="archive the session and retain its resource ownership")
        elif operation == "reset":
            reset = command.add_mutually_exclusive_group()
            reset.add_argument("--preview", action="store_true", default=None)
            reset.add_argument("--confirm", action="store_true", help="apply the reset to session-owned resources")
        elif operation == "snapshot":
            command.add_argument("--name", help="snapshot label")
        elif operation in ("restore", "snapshot-delete"):
            command.add_argument("--snapshot", required=True)
            command.add_argument("--confirm", action="store_true", help="apply the previewed data change")
        elif operation == "data-status":
            command.add_argument("--job", help="data operation ID; defaults to the latest job")
        if operation in ("snapshot", "restore", "snapshot-delete"):
            command.add_argument("--wait-ms", type=int, help="submit a durable job and wait up to 20000 ms")
            command.add_argument("--request-id", help="idempotency key for a durable data operation")
        if operation in ("stop", "reset"):
            command.add_argument("--wait-ms", type=int, help="submit durable cleanup and wait up to 20000 ms")
            command.add_argument("--request-id", help="idempotency key for durable cleanup")
    return parser


def main(argv):
    if argv[:1] == ["_worker"] and len(argv) == 2:
        return _worker(argv[1])
    if argv[:1] == ["_data-worker"] and len(argv) == 3:
        from . import sandbox_data_jobs

        return sandbox_data_jobs.worker(argv[1], argv[2])
    if argv[:1] == ["mcp"]:
        from .sandbox_mcp import main as mcp_main
        return mcp_main(argv[1:])
    if argv[:1] == ["broker"]:
        from .sandbox_broker import main as broker_main
        return broker_main(argv[1:])
    options = vars(argument_parser().parse_args(argv))
    output = options.pop("output", None)
    result = dispatch(options.pop("operation"), **options)
    if output is not None and result["status"] == "draft":
        try:
            _write_artifact(output, result["draft"], limit=MAX_OBSERVATION_BYTES)
            result["output"] = str(output.resolve())
        except (OSError, RegistryError) as error:
            result.update(status="error", error={"code": "scenario_output_unavailable", "message": str(error)})
    print(json.dumps(result, ensure_ascii=True))
    return int(result.get("status") in ("error", "failed", "cleanup_failed", "restore_failed", "blocked"))
