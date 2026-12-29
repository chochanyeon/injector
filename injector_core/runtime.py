"""Execute a validated dependency plan. Persist identities, never resolved values."""
from contextlib import contextmanager, ExitStack, nullcontext
from copy import deepcopy
import errno
from hashlib import sha256
from http.client import HTTPException
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
from threading import RLock
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener
import uuid
import psutil
import yaml

from .container_cli import compose_environment
from .federation import expand_registry
from .hostnames import check_resolution
from .planning import build_plan
from .ports import duplicate_claim, published_targets, publishes_host_port
from .process_identity import is_same_process, record_process
from .process_runner import terminate_job
from .registry import (RegistryError, _project_path, _validate_references, load_registry,
                       partitioned_runtime_directory, registry_path, registry_profile, runtime_directory, source_project)
from .rendering import SPRING_LOCATION, _artifact_path, _replace_file, plan_render, spring_yaml, validate_spring_config
from .resolution import MissingEnvironmentReference, resolve_node, selected_variant
from .strict_json import decode_json
from .state_io import state_io as _state_io
from .startup import launch_graph, mutation_keys

_processes = {}
_active_observation_error = "stop the active Injector session before recording an observation"
_podman_connection_keys = ("CONTAINER_HOST", "CONTAINER_CONNECTION", "CONTAINER_SSHKEY", "PODMAN_CONNECTIONS_CONF",
                           "CONTAINERS_CONF", "CONTAINERS_CONF_OVERRIDE", "CONTAINERS_STORAGE_CONF",
                           "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "HOME", "USERPROFILE", "PATH")


class ExecutionRequirementError(RegistryError):
    def __init__(self, node, message, *, code="launch_requirement", port=None, address=None, transport=None):
        super().__init__(f"{node}: {message}" if node else message)
        self.node = node
        self.code = code
        self.port = port
        self.address = address
        self.transport = transport


def parse_variants(entries):
    variants = {}
    for entry in entries:
        node, _, variant = entry.partition("=")
        if not node or not variant or node in variants:
            raise RegistryError("use one node=variant entry per node")
        variants[node] = variant
    return variants


def _applications(data, profile):
    return [node["id"] for node in data["nodes"]
            if node["kind"] == "application" and node["id"] in profile["selections"]]


def project_info(project, *, registry=None, prefer_registry=False):
    if not project and registry is None:
        raise RegistryError("select a project folder or registry file")
    project = source_project(project, registry=registry, prefer_registry=prefer_registry)
    data = load_registry(project, registry=registry)
    variants = {node["id"]: list(node["variants"]) for node in data["nodes"] if len(node["variants"]) > 1}
    result = {"project": str(project), "registry": str(registry_path(project, registry)) if registry is not None else "", "profiles": {
        name: {"targets": profile["targets"], "applications": _applications(data, profile),
               "variantChoices": {node: {"default": selected, "options": variants[node]}
                                  for node, selected in profile["selections"].items() if node in variants}}
        for name, profile in data["profiles"].items()}}
    if "defaultProfile" in data:
        result["defaultProfile"] = data["defaultProfile"]
    return result


def select_plan(project, target, profile=None, mode=None, *, variants=None, registry=None, checkout_source=None):
    """Plan one app, or all apps selected by the profile when target is None."""
    if profile and mode:
        raise RegistryError("choose either profile or mode")
    project = source_project(project, registry=registry)
    data = load_registry(project, profile, registry=registry)
    return _plan_from_registry(data, project, target, profile, mode, variants=variants, checkout_source=checkout_source)


def _plan_from_registry(data, project, target, profile=None, mode=None, *, variants=None, checkout_source=None):
    if mode:
        aliases = {"dummy": ("dummy", "local-mock", "mock"), "real": ("real", "local-real")}
        candidates = [name for name in aliases.get(mode, ()) if name in data["profiles"]]
        if len(candidates) != 1:
            raise RegistryError("mode needs exactly one matching profile; use --profile explicitly")
        profile = candidates[0]
    profile = registry_profile(data, profile)
    data = deepcopy(data)
    selection = data["profiles"][profile]
    if variants is not None:
        if not isinstance(variants, dict) or not all(isinstance(value, str) for value in variants.values()):
            raise RegistryError("variants must map node IDs to variant names")
        for node, variant in variants.items():
            if node not in selection["selections"]:
                raise RegistryError(f"node {node} has no selection in profile {profile}")
            selection["selections"][node] = variant
    selection["targets"] = [target] if target is not None else _applications(data, selection)
    _validate_references(data, project, profile)
    data = expand_registry(data, profile, checkout_source=Path(checkout_source).resolve() if checkout_source else None)
    return data, build_plan(data, profile)


def _directory(project, registry=None):
    root = registry_path(project, registry).parent
    directory = runtime_directory(project, registry)
    _artifact_path(root, directory / "session.json")
    directory.mkdir(parents=True, exist_ok=True)
    return directory


@contextmanager
def _lock(directory, *, create=True):
    """OS lock is released even when the CLI or web server crashes."""
    path = directory / "runtime.lock"
    _artifact_path(directory, path)
    try:
        handle = path.open("a+b" if create else "r+b")
    except FileNotFoundError:
        if create:
            raise
        yield
        return
    with handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise RegistryError("another prepare or stop is running for this project") from error
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise RegistryError("another prepare or stop is running for this project") from error
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


@contextmanager
def _locked_directories(project, registry):
    directory = _directory(project, registry)
    with _lock(directory), ExitStack() as stack:
        directories = [directory]
        path = registry_path(project, registry)
        if path == registry_path(project):
            # Older versions partitioned sessions when this same file was selected explicitly.
            legacy = partitioned_runtime_directory(project, path)
            _artifact_path(directory, legacy / "session.json")
            if (legacy / "session.json").exists():
                stack.enter_context(_lock(legacy))
                directories.append(legacy)
        yield directories


def _podman(arguments, *, env=None, cwd=None, timeout=180):
    stage = arguments[0]
    if stage == "compose":
        action = next((item for item in ("config", "up", "down") if item in arguments), "")
        stage = f"compose {action}".rstrip()
        env = compose_environment(env)
    try:
        result = subprocess.run(["podman", *arguments], env=env, cwd=cwd, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=timeout,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except OSError as error:
        raise RegistryError(f"Podman {stage}: command unavailable; check installation and PATH") from error
    except subprocess.TimeoutExpired as error:
        raise RegistryError(f"Podman {stage}: timed out") from error
    if result.returncode:
        detail = result.stderr.lower()
        if "permission denied while trying to connect" in detail or "docker api" in detail and "access is denied" in detail:
            reason = "Podman engine access denied"
        elif stage.startswith("compose") and "looking up compose provider" in detail:
            reason = "install the Python requirements to make podman-compose available"
        elif any(value in detail for value in ("unable to connect to podman", "connection refused", "podman machine start",
                                               "cannot connect to the docker daemon", "failed to connect to the docker api")):
            reason = "Podman engine unreachable; check the running machine and selected connection"
        elif "port is already allocated" in detail or "address already in use" in detail:
            reason = "published port is already in use"
        elif "invalid mount option" in detail:
            reason = "mount option rejected; check the service's volumes and tmpfs settings"
        elif "pull access denied" in detail or "manifest unknown" in detail:
            reason = "image unavailable; check image name or registry credentials"
        elif "failed to solve" in detail:
            reason = "image build failed"
        elif stage == "compose config":
            reason = "configuration rejected; check YAML, imports and required environment variables"
        else:
            reason = "command rejected"
        raise RegistryError(f"Podman {stage}: {reason} (exit {result.returncode})")
    return result.stdout.strip()


def _containers(*filters):
    arguments = ["ps", "-aq"]
    for value in filters:
        arguments.extend(["--filter", "label=" + value])
    return _podman(arguments).split()


def _podman_inspect(ids):
    for offset in range(0, len(ids), 128):
        batch = ids[offset:offset + 128]
        yield from json.loads(_podman(["inspect", "--type", "container", *batch], timeout=8))


def _container_readiness(identifier):
    state = next(_podman_inspect([identifier]))["State"]
    return state["Running"], _container_health(state)


def _container_health(state):
    return (state.get("Health") or {}).get("Status")


def _podman_identity(env=None, cwd=None):
    environment = os.environ if env is None else env
    try:
        info = json.loads(_podman(["info", "--format", "json"], env=env, cwd=cwd, timeout=15))
        host, store = info["host"], info["store"]
        connection = environment.get("CONTAINER_CONNECTION")
        endpoint = None if connection else environment.get("CONTAINER_HOST")
        if not endpoint and (connection or host.get("serviceIsRemote") or sys.platform in ("win32", "darwin")):
            connections = json.loads(_podman(["system", "connection", "list", "--format", "json"],
                                             env=env, cwd=cwd, timeout=15))
            endpoint = next((entry["URI"] for entry in connections
                             if (entry["Name"] == connection if connection else entry["Default"])), None)
            if not endpoint:
                raise RegistryError("Podman did not report the selected connection")
        hostname, graph_root = host["hostname"], store["graphRoot"]
        if not hostname or not graph_root:
            raise RegistryError("Podman did not report its host and storage identity")
        identity = [endpoint, hostname, graph_root, host["security"]["rootless"]]
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise RegistryError("Podman did not report a usable engine identity") from error
    return "podman:" + sha256(json.dumps(identity).encode("utf-8")).hexdigest()


def _verify_session_engine(session):
    if session and any(item["type"] == "compose" for item in session["resources"]):
        engine = session.get("containerEngine", "docker")
        identity = session.get("containerIdentity", session.get("dockerDaemon"))
        if engine != "podman":
            raise RegistryError("legacy container session; stop its resources and run injector.py recover")
        if identity and _podman_identity() != identity:
            raise RegistryError("Podman connection changed; select the original connection or recover the stale session")


def _compose_conflicts(prepared, previous, root, *, bulk=False):
    names = [(variant["execution"]["projectName"], variant["execution"]["service"], working, environment)
             for _, variant, _, _, working, environment in prepared if variant["execution"]["type"] == "compose"]
    if not names:
        return None
    daemon = _podman_identity()
    owned = None
    checked = set()
    project_containers = {}
    for project, service, working, environment in names:
        cwd = working or root
        connection = (cwd, *(environment.get(key) for key in _podman_connection_keys))
        if connection not in checked:
            if _podman_identity(environment, cwd) != daemon:
                raise RegistryError(f"{service}: registry settings select another Podman connection")
            checked.add(connection)
        if bulk:
            if project not in project_containers:
                ids = _containers("com.docker.compose.project=" + project)
                project_containers[project] = [container["Config"]["Labels"] or {}
                                               for container in _podman_inspect(ids)]
            candidates = [labels for labels in project_containers[project]
                          if labels.get("com.docker.compose.service") == service]
            if any(not previous or labels.get("io.injector.session") != previous["id"] for labels in candidates):
                raise RegistryError(f"{service}: Compose service already exists outside this session; choose a dedicated projectName")
            continue
        candidates = _containers("com.docker.compose.project=" + project, "com.docker.compose.service=" + service)
        if candidates and owned is None:
            owned = set(_containers("io.injector.session=" + previous["id"])) if previous else set()
        if candidates and set(candidates) - owned:
            raise RegistryError(f"{service}: Compose service already exists outside this session; choose a dedicated projectName")
    return daemon


def _save(directory, session):
    temporary = directory / "session.tmp"
    _artifact_path(directory, temporary)
    temporary.write_text(json.dumps(session, indent=2), encoding="utf-8")
    _state_io(lambda: temporary.replace(directory / "session.json"))


class InvalidManifest(RegistryError):
    code = "invalid_manifest"


def _valid_resource(item):
    if not isinstance(item, dict) or not isinstance(item.get("node"), str) or not item["node"]:
        return False
    if item.get("type") == "compose":
        return True
    return (item.get("type") == "process" and type(item.get("pid")) is int and item["pid"] > 0
            and type(item.get("created")) in (int, float) and item["created"] >= 0
            and isinstance(item.get("runner", ""), str))


def _session(directory):
    path = directory / "session.json"
    try:
        record = decode_json(_state_io(lambda: path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return None
    except (ValueError, RecursionError):
        raise InvalidManifest("cannot decode session.json; check the saved ownership record") from None
    # Validate every identity before any workload can be stopped.
    if (not isinstance(record, dict) or not isinstance(record.get("id"), str) or not record["id"]
            or not isinstance(record.get("resources"), list) or not all(map(_valid_resource, record["resources"]))
            or type(record.get("attempt", 1)) is not int or record.get("attempt", 1) < 1
            or any(not isinstance(record.get(field, []), list)
                   or not all(isinstance(node, str) for node in record.get(field, []))
                   for field in ("springConfigs", "bootJars"))):
        raise InvalidManifest("invalid session.json; check the saved workload identities")
    return record


def _owned_process(resource):
    try:
        process = psutil.Process(resource["pid"])
        if not is_same_process(process, resource, "created"):
            raise RegistryError("process identity changed; refusing to stop an unrelated process")
        return process
    except psutil.NoSuchProcess:
        return None


def _live_owned_process(resource):
    process = _owned_process(resource)
    try:
        if process is not None and process.status() != psutil.STATUS_ZOMBIE:
            return process
    except psutil.NoSuchProcess:
        pass
    return None


def _group_has_live_processes(group):
    for process in psutil.process_iter(["status"]):
        if process.pid == 0 or process.info["status"] == psutil.STATUS_ZOMBIE:
            continue
        try:
            if os.getpgid(process.pid) == group:
                return True
        except ProcessLookupError:
            continue
    return False


def _wait_for_exit(processes, timeout=3):
    # A detached cleanup worker cannot reap another worker's children.
    # Zombies have already released their ports and files.
    deadline = time.monotonic() + timeout
    while processes:
        alive = []
        for process in processes:
            try:
                if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                    alive.append(process)
            except psutil.NoSuchProcess:
                pass
        remaining = deadline - time.monotonic()
        if not alive or remaining <= 0:
            return alive
        time.sleep(min(0.05, remaining))
        processes = alive
    return []


def _stop_process(resource):
    pid = resource["pid"]
    runner = resource.get("runner")
    process = _owned_process(resource)
    try:
        if runner and os.name == "nt":
            # If the runner has not joined its job yet, it cannot launch anything.
            terminated = terminate_job(runner)
            if process is not None:
                if not terminated:
                    process.terminate()
                # A venv launcher can sit outside the job and exit after its child.
                process.wait(timeout=3)
                if not terminated:
                    terminate_job(runner)
        elif runner and process is not None:
            try:
                processes = [*process.children(recursive=True), process]
                os.killpg(pid, signal.SIGTERM)
                alive = _wait_for_exit(processes)
                if alive:
                    os.killpg(pid, signal.SIGKILL)
                    if _wait_for_exit(alive):
                        raise RegistryError("managed process group did not exit")
            except ProcessLookupError:
                pass
            except PermissionError:
                # Darwin returns EPERM when only zombies remain in the process group.
                if sys.platform != "darwin" or _group_has_live_processes(pid):
                    raise
        elif process is not None:
            processes = [*process.children(recursive=True), process]
            for child in processes:
                try:
                    child.terminate()
                except psutil.NoSuchProcess:
                    pass
            _, alive = psutil.wait_procs(processes, timeout=3)
            for child in alive:
                child.kill()
            psutil.wait_procs(alive, timeout=3)
    except psutil.NoSuchProcess:
        pass
    handle = _processes.get(pid)
    if handle is not None:
        handle.wait(timeout=3)
        _processes.pop(pid)


def _stop(directory, emit, *, node=None):
    session = _session(directory)
    if session is None:
        return
    _verify_session_engine(session)
    for resource in reversed(session["resources"].copy()):
        if node is not None and resource["node"] != node:
            continue
        emit({"node": resource["node"], "phase": "stopping"})
        if resource["type"] == "compose":
            ids = _containers("io.injector.session=" + session["id"], "io.injector.node=" + resource["node"])
            if ids:
                _podman(["rm", "-f", *ids])
        else:
            _stop_process(resource)
        session["resources"].remove(resource)
        _save(directory, session)
        emit({"node": resource["node"], "phase": "stopped"})
    for field, names in (("springConfigs", ("spring-{}.yml",)), ("bootJars", ("boot-{}.jar", "boot-{}.exit"))):
        for configured in session.get(field, []).copy():
            if node is not None and configured != node:
                continue
            for name in names:
                path = directory / name.format(configured)
                _artifact_path(directory, path)
                path.unlink(missing_ok=True)
            session[field].remove(configured)
    if node is None:
        _state_io((directory / "session.json").unlink)
    else:
        _save(directory, session)


def stop(project, emit=lambda event: None, *, registry=None):
    if runtime_directory(project, registry).is_dir():
        with _locked_directories(project, registry) as directories:
            for directory in directories:
                _stop(directory, emit)
    return {"status": "stopped", "project": str(Path(project).resolve())}


def recover(project, *, registry=None):
    """Archive stale ownership records without removing a process or container."""
    root = Path(project).resolve()
    archives = []
    if runtime_directory(root, registry).is_dir():
        with _locked_directories(root, registry) as directories:
            sessions = [(directory, session) for directory in directories
                        if (session := _session(directory)) is not None]
            for _, session in sessions:
                for item in session["resources"]:
                    if item["type"] != "process":
                        continue
                    try:
                        if is_same_process(psutil.Process(item["pid"]), item, "created"):
                            raise RegistryError("an owned process is still running; stop it before recovering the session")
                    except psutil.NoSuchProcess:
                        pass
                    except psutil.AccessDenied as error:
                        raise RegistryError("cannot verify the owned process before recovery") from error
                if (session.get("containerEngine") == "podman"
                        and any(item["type"] == "compose" for item in session["resources"])
                        and _containers("io.injector.session=" + session["id"])):
                    raise RegistryError("owned Podman containers still exist; stop the session before recovering it")
            for directory, _ in sessions:
                archive = directory / f"session-stale-{uuid.uuid4().hex}.json"
                _artifact_path(directory, archive)
                (directory / "session.json").replace(archive)
                archives.append(str(archive))
    return {"status": "recovered" if archives else "no-session", "project": str(root), "archives": archives}


def check_observation_idle(project, *, registry=None):
    """Inspect session manifests without creating files."""
    path = registry_path(project, registry)
    directory = runtime_directory(project, registry)
    directories = [directory]
    if path == registry_path(project):
        legacy = partitioned_runtime_directory(project, path)
        _artifact_path(directory, legacy / "session.json")
        if (legacy / "session.json").exists():
            directories.append(legacy)
    with ExitStack() as stack:
        for item in directories:
            stack.enter_context(_lock(item, create=False))
            if (item / "session.json").exists():
                raise RegistryError(_active_observation_error)


def _endpoint(variant):
    ready = variant["readiness"]
    if ready["type"] in ("compose", "dependencies"):
        return None
    endpoint = variant["endpoints"][ready["endpoint"]]
    address = endpoint["addresses"].get("host")
    if not address or address["host"] in ("0.0.0.0", "::", "*"):
        raise RegistryError("readiness needs a concrete host address")
    return address


def _occupied(address):
    try:
        with socket.create_connection((address["host"], address["port"]), timeout=0.2) as connection:
            return connection.getpeername()[:2]
    except (ConnectionError, TimeoutError, socket.gaierror):
        return None


def _sandbox_udp_occupied(address):
    try:
        addresses = socket.getaddrinfo(address["host"], address["port"], type=socket.SOCK_DGRAM)
    except socket.gaierror:
        return None
    for family, kind, protocol, _, bound in addresses:
        with socket.socket(family, kind, protocol) as probe:
            if os.name == "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(bound)
            except OSError as error:
                if error.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(error, "winerror", None) in (10048, 10013):
                    return bound[:2]
                if error.errno != errno.EADDRNOTAVAIL and getattr(error, "winerror", None) != 10049:
                    raise
    return None


def _compose_bindings(session_id, nodes, transport):
    if not nodes:
        return
    ids = _containers("io.injector.session=" + session_id)
    for container in _podman_inspect(ids):
        labels = container["Config"].get("Labels") or {}
        node = labels.get("io.injector.node")
        if (node not in nodes or labels.get("io.injector.session") != session_id
                or not container["State"]["Running"]):
            continue
        ports = container["NetworkSettings"].get("Ports") or {}
        yield node, {(binding["HostIp"], int(binding["HostPort"]))
                     for key, values in ports.items() if key.endswith("/" + transport)
                     for binding in values or ()}


def _process_listeners(resource, transport, process_ids):
    process = _owned_process(resource)
    if process is None:
        return
    try:
        members = [process, *process.children(recursive=True)]
    except psutil.NoSuchProcess:
        return
    for member in members:
        if process_ids is not None:
            process_ids.add(member.pid)
        try:
            for conn in member.net_connections(transport):
                if conn.laddr and (transport == "udp" or conn.status == psutil.CONN_LISTEN):
                    yield conn.laddr.ip, conn.laddr.port
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError, RuntimeError):
            # Windows can deny TCP table inspection. Never infer ownership without a binding.
            continue


def _owned_listeners(session, transport="tcp", *, process_ids=None):
    listeners = set()
    if session is None:
        return listeners
    compose = set()
    for resource in session["resources"]:
        if resource["type"] == "compose":
            compose.add(resource["node"])
        elif resource["type"] == "process":
            listeners.update(_process_listeners(resource, transport, process_ids))
    for _, bindings in _compose_bindings(session["id"], compose, transport):
        listeners.update(bindings)
    return listeners


def _process_command(execution, working, environment):
    if "gradleBootJar" in execution:
        java_home = environment.get("JAVA_HOME")
        executable = "java.exe" if os.name == "nt" else "java"
        command = str(Path(java_home) / "bin" / executable) if java_home else executable
        arguments = ["-jar"]
    else:
        command, *arguments = execution["command"]
    if command == "{python}":
        command = sys.executable
    if not working.is_dir():
        raise RegistryError("process command or working directory is unavailable")
    if os.path.dirname(command):
        candidates = [working / command]
    else:
        search_path = environment.get("PATH", os.defpath).split(os.pathsep)
        if os.name == "nt" and "NODEFAULTCURRENTDIRECTORYINEXEPATH" not in environment:
            search_path.insert(0, "")
        candidates = [working / directory / command for directory in search_path]
    extensions = [""]
    if os.name == "nt":
        # Python 3.10's shutil.which does not try PATHEXT on explicit paths.
        suffixes = environment.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(os.pathsep)
        if Path(command).suffix.lower() not in {suffix.lower() for suffix in suffixes}:
            extensions.extend(suffixes)
    for candidate in candidates:
        for extension in extensions:
            executable = Path(str(candidate) + extension)
            if executable.is_file() and os.access(executable, os.X_OK):
                return [str(executable), *arguments]
    raise RegistryError("process command or working directory is unavailable")


def _process_working_directory(project, execution):
    working = _project_path(project, execution["workingDirectory"], "process workingDirectory")
    if not working.is_dir():
        raise RegistryError(f"process workingDirectory does not exist in the selected checkout: {working}")
    return working


def _gradle_wrapper(project, boot):
    build = _project_path(project, boot["buildRoot"], "Gradle buildRoot")
    wrapper = build / "gradle/wrapper/gradle-wrapper.jar"
    for path in (wrapper, wrapper.with_suffix(".properties")):
        if not path.is_file() or not path.resolve().is_relative_to(project):
            raise RegistryError(f"Gradle wrapper file is missing from the selected build: {path}")
    return build, wrapper


def _check_process_script(node, command, working):
    executable = Path(command[0]).name.lower().removesuffix(".exe")
    if executable != "{python}" and not re.fullmatch(r"python(?:3(?:\.\d+)?)?", executable):
        return
    arguments = iter(command[1:])
    for argument in arguments:
        if argument in {"-W", "-X", "--check-hash-based-pycs"}:
            next(arguments, None)
            continue
        if argument.startswith(("-W", "-X")) or re.fullmatch(r"-[bBdEiIOPqRsSuvx]+", argument):
            continue
        script = next(arguments, None) if argument == "--" else argument
        if script and script != "-" and (argument == "--" or not script.startswith("-")):
            path = working / script
            if path.is_file():
                return path
            if (path / "__main__.py").is_file():
                return path / "__main__.py"
            raise ExecutionRequirementError(
                node, f"Python entry point '{script}' is missing from workingDirectory '{working}'. "
                "Set the registry workingDirectory relative to the selected checkout.",
                code="launch_script_missing",
            )
        return None


def check_plan_launch_paths(project, data, plan):
    """Check process and Gradle build paths without probing services."""
    nodes = {node["id"]: node for node in data["nodes"]}
    profile = data["profiles"][plan["profile"]]
    for step in plan["steps"]:
        if step["runner"] not in ("process", "compose"):
            continue
        node = step["node"]
        context = data.get("_nodeContexts", {}).get(node)
        root = Path(context["project"]) if context else project
        execution = selected_variant(nodes, profile, node)[1]["execution"]
        if step["runner"] == "process":
            try:
                working = _process_working_directory(root, execution)
            except RegistryError as error:
                raise ExecutionRequirementError(node, str(error), code="project_path") from error
        else:
            compose = _project_path(root, execution["file"], "Compose file")
            if not compose.is_file():
                raise ExecutionRequirementError(node, f"Compose file does not exist: {compose}", code="project_path")
            yield node, compose
            if not execution.get("gradleBootJar"):
                continue
        if boot := execution.get("gradleBootJar"):
            try:
                _, wrapper = _gradle_wrapper(root, boot)
            except RegistryError as error:
                raise ExecutionRequirementError(node, str(error), code="gradle_wrapper_missing") from error
            yield node, wrapper
            yield node, wrapper.with_suffix(".properties")
            continue
        command = execution["command"]
        if os.path.dirname(command[0]):
            try:
                command = _process_command(execution, working, os.environ)
            except RegistryError as error:
                raise ExecutionRequirementError(
                    node, f"Process executable '{command[0]}' is unavailable from workingDirectory '{working}'.",
                    code="executable_unavailable",
                ) from error
            yield node, Path(command[0])
        if script := _check_process_script(node, command, working):
            yield node, script


def _java_version(tool, *, cwd=None, env=None):
    try:
        result = subprocess.run([tool, "-version"], cwd=cwd, env=env, capture_output=True, text=True, timeout=5,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = re.search(r'\b(?:version\s+"|javac\s+)(?:1\.)?(\d+)', result.stdout + result.stderr)
    return int(version[1]) if result.returncode == 0 and version else None


def _start_process(directory, session, node, command, working, environment, diagnostics, *,
                   live_log=None, masks=(), exit_status=None, state_lock=None):
    runner = f"Injector-{session['id']}-{node}"
    _artifact_path(directory, diagnostics)
    try:
        diagnostics.unlink(missing_ok=True)
        launcher = [sys.executable, "-I", str(Path(__file__).with_name("process_runner.py")), runner, str(diagnostics)]
        if live_log is not None:
            launcher.extend(["--sandbox-log", str(live_log)])
        if exit_status is not None:
            launcher.extend(["--exit-status", str(exit_status)])
        process = subprocess.Popen([*launcher, *command],
            cwd=working, env=environment, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=sys.stderr if live_log is not None else subprocess.DEVNULL,
            start_new_session=os.name == "posix",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except OSError as error:
        raise RegistryError("could not start managed process runner") from error
    try:
        identity = record_process(process.pid, "created")
        with state_lock or nullcontext():
            session["resources"].append({"node": node, "type": "process", **identity, "runner": runner})
            _processes[process.pid] = process
            _save(directory, session)
        process.stdin.write(b"1" + (json.dumps(masks).encode("utf-8") if live_log is not None else b""))
        process.stdin.flush()
    except (OSError, psutil.NoSuchProcess) as error:
        raise RegistryError("could not start managed process") from error
    finally:
        try:
            process.stdin.close()
        except BrokenPipeError:
            pass
    return process


def _build_boot_jar(directory, session, node, project, boot, java, environment, sandbox, settings, cancel):
    build, wrapper = _gradle_wrapper(project, boot)
    jar = directory / f"boot-{node}.jar"
    status = directory / f"boot-{node}.exit"
    for path in (jar, status):
        _artifact_path(directory, path)
        path.unlink(missing_ok=True)
    state_lock = sandbox.state_lock if sandbox is not None else nullcontext()
    with state_lock:
        session.setdefault("bootJars", []).append(node)
        _save(directory, session)
    project_path = boot["task"].removesuffix(":bootJar")
    environment = {**environment, "INJECTOR_GRADLE_BOOT_PROJECT": project_path or ":",
                   "INJECTOR_GRADLE_BOOT_OUTPUT": str(jar)}
    init = Path(__file__).with_name("gradle_boot_jar.init.gradle")
    command = [java, "-classpath", str(wrapper), "org.gradle.wrapper.GradleWrapperMain", "--no-daemon",
               "--no-configuration-cache", "--console=plain", "--init-script", str(init), f"{project_path}:injectorStageBootJar"]
    log = directory / f"build-{node}.log"
    process = _start_process(directory, session, node, command, build, environment, log, exit_status=status,
                             live_log=sandbox.log_path(node) if sandbox is not None else None,
                             masks=sandbox.masks(settings, environment) if sandbox is not None else (),
                             state_lock=state_lock)
    with state_lock:
        resource = next(item for item in session["resources"] if item["node"] == node and item["pid"] == process.pid)
    try:
        timeout = boot.get("timeoutSeconds", 600)
        deadline = time.monotonic() + timeout
        while process.poll() is None:
            cancel()
            if time.monotonic() >= deadline:
                raise ExecutionRequirementError(node, f"Gradle {boot['task']} exceeded {timeout} seconds",
                                                code="gradle_build_timeout")
            time.sleep(0.2)
        cancel()
        if not status.is_file() or status.read_text(encoding="ascii") != "0" or not jar.is_file():
            diagnostics = "Read the sandbox logs." if sandbox is not None else f"Read {log}."
            raise ExecutionRequirementError(node, f"Gradle {boot['task']} failed to stage an archive. {diagnostics}",
                                            code="gradle_build_failed")
        return jar
    finally:
        _stop_process(resource)
        with state_lock:
            session["resources"].remove(resource)
            _save(directory, session)
        status.unlink(missing_ok=True)


def _ready(variant, health):
    return _probe(variant["readiness"], _endpoint(variant), health)["status"] == "ready"


def _probe(ready, address, health=None):
    if ready["type"] == "compose" or health == "unhealthy":
        return {"status": "ready" if health == "healthy" else "unready",
                "code": "compose_health", "composeHealth": health}
    if ready["type"] == "dependencies":
        return {"status": "ready", "code": "dependencies"}
    try:
        if ready["type"] == "tcp":
            with socket.create_connection((address["host"], address["port"]), timeout=0.4):
                return {"status": "ready", "code": "tcp_connected"}
        host = address["host"]
        if ":" in host:
            host = "[" + host + "]"
        url = f"{address.get('scheme', 'http')}://{host}:{address['port']}{ready['path']}"
        with build_opener(ProxyHandler({})).open(url, timeout=0.4) as response:
            return {"status": "ready" if 200 <= response.status < 300 else "unready",
                    "code": "http_status", "httpStatus": response.status}
    except HTTPError as error:
        error.close()
        return {"status": "unready", "code": "http_status", "httpStatus": error.code}
    except HTTPException:
        return {"status": "unready", "code": "invalid_http_response"}
    except (OSError, ValueError) as error:
        reason = error.reason if isinstance(error, URLError) else error
        return {"status": "unready", "code": "probe_timeout" if isinstance(reason, TimeoutError) else "probe_unreachable"}


def _container_summary(container):
    state = container["State"]
    return container["Id"], container["Name"].lstrip("/"), state["Status"], _container_health(state)


def _health_status(state, health):
    if state != "running":
        return state
    return {"healthy": "ready", "starting": "waiting", "unhealthy": "unhealthy"}.get(health, "no-healthcheck")


def running_containers():
    ids = _podman(["ps", "-q", "--no-trunc"], timeout=8).split()
    summaries = map(_container_summary, _podman_inspect(ids))
    return {"containers": [{"id": identifier, "name": name, "status": _health_status(state, health)}
                           for identifier, name, state, health in summaries]}


def _compose_services(project, target, profile, variants, registry):
    data, plan = select_plan(project, target, profile, variants=variants, registry=registry)
    nodes = {node["id"]: node for node in data["nodes"]}
    return {step["node"]: nodes[step["node"]]["variants"][step["variant"]]
            for step in plan["steps"] if step["runner"] == "compose"}


def _compose_key(variant):
    execution = variant["execution"]
    return execution["projectName"], execution["service"]


def _compose_matches(services):
    matches = {_compose_key(variant): [] for variant in services.values()}
    if not matches:
        return matches
    ids = _podman(["ps", "-aq", "--no-trunc", "--filter", "label=com.docker.compose.service"], timeout=8).split()
    for container in _podman_inspect(ids):
        labels = container["Config"].get("Labels") or {}
        if labels.get("com.docker.compose.oneoff", "").lower() == "true":
            continue
        group = matches.get((labels.get("com.docker.compose.project"), labels.get("com.docker.compose.service")))
        if group is not None:
            group.append(_container_summary(container))
    return matches


def container_status(project, target, profile, *, variants=None, registry=None):
    """Read readiness of Compose services in the selected plan without acquiring a runtime session."""
    services = _compose_services(project, target, profile, variants, registry)
    matches = _compose_matches(services)
    rows, ready_nodes, running_nodes = [], [], []
    for node, variant in services.items():
        group = matches[_compose_key(variant)]
        running = sum(state == "running" for _, _, state, _ in group)
        if running:
            running_nodes.append(node)
        ready = 0
        for identifier, name, state, health in group or [(None, "", "absent", None)]:
            status = _health_status(state, health)
            if state == "running" and status != "unhealthy" and variant["readiness"]["type"] != "compose":
                if running > 1:
                    status = "shared-endpoint"
                else:
                    try:
                        status = "ready" if _ready(variant, health) else "waiting"
                    except RegistryError:
                        status = "invalid-endpoint"
            rows.append({"node": node, "id": identifier, "name": name, "status": status})
            ready += status == "ready"
        if running and ready == running:
            ready_nodes.append(node)
    return {"containers": rows, "runningNodes": running_nodes, "readyNodes": ready_nodes}


def _wait(variant, inspect, cancel):
    if variant["readiness"]["type"] == "dependencies":
        return
    deadline = time.monotonic() + variant["readiness"]["timeoutSeconds"]
    while time.monotonic() < deadline:
        cancel()
        running, health = inspect()
        if not running:
            raise RegistryError("process or container exited before readiness")
        if _ready(variant, health):
            return
        time.sleep(0.1)
    raise RegistryError("readiness timed out")


def _apply_fixtures(root, registry, data, plan, node_projects):
    from .registry_tools import scaffold

    nodes = {item["id"]: item for item in data["nodes"]}
    applied = set()
    for step in plan["steps"]:
        node = step["node"]
        execution = nodes[node]["variants"][step["variant"]]["execution"]
        if "fixtureManifest" not in execution:
            continue
        context = data.get("_nodeContexts", {}).get(node)
        owner = Path(context["registry"]) if context else registry_path(root, registry)
        project = _node_project(root, data, node, node_projects)
        try:
            manifest = _project_path(owner.parent, execution["fixtureManifest"], "fixtureManifest").resolve()
            if (manifest, project) not in applied:
                scaffold(manifest, project, apply=True)
                applied.add((manifest, project))
        except (RegistryError, OSError, ValueError) as error:
            raise ExecutionRequirementError(node, f"fixtureManifest: {error}", code="fixture_manifest") from error


def _node_project(root, data, node, node_projects):
    if node_projects and node in node_projects:
        return node_projects[node]
    context = data.get("_nodeContexts", {}).get(node)
    return Path(context["project"]) if context else root


def _reuse_input_digest(path):
    from .state_io import file_digest
    from .sandbox_snapshots import _tree_digest

    if path.is_dir():
        return _tree_digest(path)
    if not path.is_file():
        raise RegistryError("reuse input must be an existing file or directory")
    return file_digest(path)


def _preflight(data, plan, root, target, registry, *, check_hosts=False, compose_fingerprints=None,
               injection_urls=None, run_config_path=None, sandbox=None, java_runtimes=None, node_projects=None,
               reuse_configs=None, port_migrations=None, input_digests=None):
    profile = plan["profile"]
    nodes = {node["id"]: node for node in data["nodes"]}
    selected = [(step["node"], selected_variant(nodes, data["profiles"][profile], step["node"])[1])
                for step in plan["steps"]]
    if run_config_path is not None and plan["steps"][-1]["runner"] != "intellij":
        raise RegistryError("a configuration output path requires an IntelliJ target")
    contexts = data.get("_nodeContexts", {})
    if check_hosts:
        if contexts:
            groups = {}
            for node, variant in selected:
                context = contexts[node]
                key = (context["registry"], context["project"])
                groups.setdefault(key, (context, []))[1].append(variant)
            for context, choices in groups.values():
                check_resolution(context, choices, Path(context["project"]))
        else:
            check_resolution(data, (variant for _, variant in selected), root)
    if conflict := duplicate_claim(selected):
        node, owner, port = conflict
        raise ExecutionRequirementError(node, f"registered host port also belongs to {owner}",
                                        code="duplicate_host_port", port=port)
    prepared = []
    compose_keys = set()
    compose_dependencies = {}
    compose_environment_resets = {}
    compose_configs = {}
    artifact = write_config = None
    for node, variant in selected:
        if sandbox is not None:
            sandbox.check_cancel()
        code = "launch_requirement"
        try:
            execution = variant["execution"]
            kind = execution["type"]
            if node_projects and node in node_projects and (kind != "process" or node in contexts):
                raise RegistryError("mixed checkouts require a local process runner")
            project = _node_project(root, data, node, node_projects)
            reuse_inputs = []
            if sandbox is not None:
                reuse_inputs = [_project_path(project, name, "reuseInputs") for name in variant.get("reuseInputs", [])]
            settings = (None if kind in ("alias", "group") else
                        resolve_node(data, profile, node, defer_spring_env=kind == "intellij", injection_urls=injection_urls,
                                     log_secrets_from=project if sandbox is not None and kind in ("process", "compose") else None))
            environment = {**os.environ, **(settings.env if settings else {})}
            dependencies = {key for dependency in variant["dependencies"] for key in compose_dependencies[dependency]}
            _endpoint(variant)
            command = working = None
            if kind == "intellij":
                if node != target:
                    raise RegistryError("an IntelliJ dependency needs a process or compose variant")
                artifact, write_config = plan_render(data, root, profile, node, allow_plain=True, registry=registry,
                                                     run_config_path=run_config_path,
                                                     storage_directory=sandbox.directory if sandbox is not None else None)
            else:
                if kind in ("compose", "external") and settings.spring_properties:
                    raise RegistryError("runtime Spring YAML requires a Java process or IntelliJ target")
                if kind == "process":
                    code = "project_path"
                    working = _process_working_directory(project, execution)
                    boot = execution.get("gradleBootJar")
                    if boot:
                        code = "gradle_wrapper_missing"
                        _gradle_wrapper(project, boot)
                    code = "executable_unavailable"
                    command = _process_command(execution, working, environment)
                    script = _check_process_script(node, command, working)
                    if script is not None:
                        reuse_inputs.append(script)
                    java = Path(command[0]).stem.lower() == "java"
                    required_java = execution.get("javaMajor")
                    if required_java is not None and not java:
                        code = "java_executable_required"
                        raise RegistryError("execution.javaMajor requires a direct java executable")
                    if java and (required_java is not None or java_runtimes is not None):
                        version = _java_version(command[0], cwd=working, env=environment)
                        if java_runtimes is not None:
                            java_runtimes.append({"node": node, "executable": command[0], "major": version,
                                                  "requiredMajor": required_java})
                        if required_java is not None and version != required_java:
                            if version is None:
                                code = "java_version_unavailable"
                                raise RegistryError(f"could not verify that the selected executable uses required Java {required_java}")
                            code = "java_version_mismatch"
                            raise RegistryError(f"Java {required_java} is required, but the selected executable uses Java {version}")
                    if java and not boot and command[1:2] == ["-jar"] and (len(command) < 3 or not (working / command[2]).is_file()):
                        code = "launch_artifact_missing"
                        raise RegistryError("Java launch JAR is missing in the selected checkout")
                    code = "jvm_configuration"
                    if (settings.jvm_arguments() or settings.spring_properties) and not java:
                        raise RegistryError("VM settings and Spring YAML on a process require a java executable")
                    validate_spring_config(settings, environment, command[1:])
                elif kind == "compose":
                    if boot := execution.get("gradleBootJar"):
                        code = "gradle_wrapper_missing"
                        build, _ = _gradle_wrapper(project, boot)
                        code = "executable_unavailable"
                        java = _process_command(execution, build, environment)[0]
                        if java_runtimes is not None:
                            java_runtimes.append({"node": node, "executable": java,
                                                  "major": _java_version(java, cwd=build, env=environment),
                                                  "requiredMajor": None})
                    code = "compose_configuration"
                    if settings.jvm_arguments():
                        raise RegistryError("Compose VM settings need an explicit JVM command in the Compose service")
                    key = (execution["projectName"], execution["service"])
                    if key in compose_keys:
                        raise RegistryError("multiple nodes select the same Compose service")
                    compose_keys.add(key)
                    working = project
                    compose_file = _project_path(project, execution["file"], "Compose file")
                    if not compose_file.is_file():
                        raise RegistryError("Compose file does not exist in the project")
                    command = ["compose", "-p", execution["projectName"]]
                    env_file_setting = environment.get("COMPOSE_ENV_FILES", "")
                    env_files = [file.strip() for file in env_file_setting.split(",") if file.strip()]
                    if len(env_files) > 1:
                        raise RegistryError("podman-compose supports one interpolation file; set COMPOSE_ENV_FILES to one file")
                    if env_files:
                        env_file = project / env_files[0]
                        if not env_file.is_file():
                            raise RegistryError("the Compose interpolation file selected by COMPOSE_ENV_FILES does not exist")
                        command.extend(["--env-file", str(env_file)])
                    elif environment.get("COMPOSE_DISABLE_ENV_FILE", "").lower() in ("1", "true"):
                        command.append("--env-file=")
                    else:
                        env_file = compose_file.parent / ".env"
                        if not env_file.is_file():
                            env_file = project / ".env"
                        if env_file.is_file():
                            command.extend(["--env-file", str(env_file)])
                    command.extend(["-f", str(compose_file)])
                    key_config = (working, tuple(command), frozenset(environment.items()))
                    if key_config not in compose_configs:
                        config_text = _podman([*command, "config"], env=environment, cwd=working)
                        try:
                            config = yaml.safe_load(config_text)
                        except yaml.YAMLError as error:
                            raise RegistryError("Compose provider returned an invalid configuration") from error
                        compose_configs[key_config] = (config, config_text)
                    config, config_text = compose_configs[key_config]
                    if compose_fingerprints is not None:
                        compose_fingerprints[node] = sha256(config_text.encode("utf-8")).hexdigest()
                    services = config.get("services") if isinstance(config, dict) else None
                    if not isinstance(services, dict):
                        raise RegistryError("Compose provider did not report services")
                    service = services.get(execution["service"])
                    if service is None:
                        raise RegistryError("selected Compose service does not exist")
                    if reuse_configs is not None:
                        reuse_configs[node] = {"service": service, "volumes": config.get("volumes"),
                                               "networks": config.get("networks")}
                    if boot and not isinstance(service.get("build"), (dict, str)):
                        raise RegistryError("gradleBootJar requires a Compose service with a build configuration")
                    if sandbox is not None:
                        code = "compose_ownership"
                        reuse_inputs.extend(sandbox.check_compose(config, service, compose_file.parent))
                        code = "compose_configuration"
                    base_environment = service.get("environment") or {}
                    compose_environment_resets[node] = [
                        key for key in settings.env
                        if key in base_environment and not isinstance(base_environment[key], str)
                    ]
                    for name, endpoint in variant["endpoints"].items():
                        address = endpoint["addresses"].get("host")
                        if not address:
                            continue
                        transport = "udp" if endpoint["protocol"] == "udp" else "tcp"
                        port = address["port"]
                        if port_migrations is not None:
                            targets = ({port} if service.get("network_mode") == "host"
                                       else set(published_targets(service, address, transport)))
                            if endpoint["bind"]["port"] not in targets:
                                port_migrations[(node, name)] = sorted(targets)
                            continue
                        if service.get("network_mode") == "host":
                            if port != endpoint["bind"]["port"]:
                                raise RegistryError(f"{name}: registry host port {port} differs from bind port in host networking")
                        elif not publishes_host_port(service, address, endpoint["bind"], transport):
                            raise RegistryError(f"{name}: Compose service {execution['service']} does not publish "
                                                f"registry host port {port}/{transport} to container port {endpoint['bind']['port']}")
                    dependencies_on = service.get("depends_on") or {}
                    required = (service_name for service_name in dependencies_on
                                if not isinstance(dependencies_on, dict)
                                or (dependencies_on[service_name] or {}).get("required", True))
                    for service_name in required:
                        if (execution["projectName"], service_name) not in dependencies:
                            raise RegistryError(f"required Compose service {service_name} is missing from this node's registry dependencies")
                    dependencies.add(key)
                    health = service.get("healthcheck", {})
                    if variant["readiness"]["type"] == "compose" and (
                            not health or health.get("disable") or health.get("test") == ["NONE"]):
                        raise RegistryError("compose readiness requires a healthcheck")
                elif kind not in ("external", "alias", "group"):
                    raise RegistryError("unsupported runner")
            if input_digests is not None and reuse_inputs:
                code = "reuse_input_unavailable"
                try:
                    input_digests[node] = {
                        str(path): _reuse_input_digest(path) for path in dict.fromkeys(reuse_inputs)}
                except OSError as error:
                    raise RegistryError("cannot read a dependency reuse input") from error
        except MissingEnvironmentReference as error:
            raise ExecutionRequirementError(node, f"required environment variable {error.variable} is unavailable",
                                            code="missing_environment") from error
        except ExecutionRequirementError:
            raise
        except RegistryError as error:
            raise ExecutionRequirementError(node, str(error), code=getattr(error, "code", code)) from error
        compose_dependencies[node] = dependencies
        prepared.append((node, variant, settings, command, working, environment))
    return prepared, artifact, write_config, compose_environment_resets


def check_requirements(project, target, profile, *, variants=None, registry=None, run_config_path=None):
    """Check declared requirements without starting resources or writing artifacts."""
    if not target:
        raise RegistryError("select an application target")
    root = Path(project).resolve()
    data, plan = select_plan(root, target, profile, variants=variants, registry=registry)
    prepared, artifact, _, _ = _preflight(data, plan, root, target, registry, run_config_path=run_config_path)
    execution = prepared[-1][1]["execution"]
    result = {"order": plan["order"]}
    if execution["type"] == "intellij":
        result["intellij"] = {"module": execution["module"], "mainClass": execution["mainClass"]}
        if run_config_path is not None or "runConfigPath" in execution:
            result["intellij"]["runConfiguration"] = str(artifact.run_path)
            result["intellij"]["externalRunConfiguration"] = not artifact.run_in_project
    return result


def _listener_host(value):
    try:
        address = ip_address(value)
    except ValueError:
        return value
    return str(getattr(address, "ipv4_mapped", None) or address)


def _owns_ipv4_probe_on_ipv6_wildcard(host, port, transport, process_ids):
    from .sandbox_inventory import port_listeners

    # An IPv6-only wildcard can coexist with an unrelated IPv4 listener.
    listeners, complete = port_listeners({(transport, port)}, process_ids)
    for listener in listeners:
        if listener["ownedProcess"]:
            continue
        address = listener["address"]
        if sys.platform == "darwin":
            address = address.rsplit(":", 1)[0].strip("[]")
        if _listener_host(address) in (host, "0.0.0.0", "*"):
            return False
    return complete


def _listener_keys(bindings):
    return {(_listener_host(host), port) for host, port in bindings}


def _matches_listener(listeners, host, port, transport, process_ids=None):
    host = _listener_host(host)
    ipv4 = ":" not in host
    wildcard = "0.0.0.0" if ipv4 else "::"
    if (host, port) in listeners or (wildcard, port) in listeners:
        return True
    return (ipv4 and process_ids is not None and ("::", port) in listeners
            and _owns_ipv4_probe_on_ipv6_wildcard(host, port, transport, process_ids))


def _check_host_ports(prepared, previous):
    occupied = {"tcp": {}, "udp": {}}
    for node, variant, _, _, _, _ in prepared:
        if variant["execution"]["type"] not in ("process", "compose"):
            continue
        for endpoint in variant["endpoints"].values():
            address = endpoint["addresses"].get("host")
            if not address:
                continue
            transport = "udp" if endpoint["protocol"] == "udp" else "tcp"
            peer = _sandbox_udp_occupied(address) if transport == "udp" else _occupied(address)
            if peer is not None:
                occupied[transport][peer] = node
    for transport, claims in occupied.items():
        if not claims:
            continue
        process_ids = set()
        listeners = _listener_keys(_owned_listeners(previous, transport, process_ids=process_ids))
        for (host, port), node in claims.items():
            if _matches_listener(listeners, host, port, transport, process_ids):
                continue
            raise ExecutionRequirementError(node, f"registered host port is already in use ({port})",
                                            code="port_in_use", port=port, address=_listener_host(host), transport=transport)


def check_recording_requirements(project, target, data, plan, *, registry=None, node_projects=None):
    """Check the launch conditions used by a recording without creating a session."""
    root = Path(project).resolve()
    prepared, _, _, _ = _preflight(data, plan, root, target, registry, check_hosts=True, node_projects=node_projects)
    _compose_conflicts(prepared, None, root)
    _check_host_ports(prepared, None)


def _ide_session_ready(session, prepared, key):
    return bool(session and session.get("idePlan") == key
                and not any("gradleBootJar" in variant["execution"] for _, variant, _, _, _, _ in prepared)
                and _runtime_ready(session, prepared))


def _runtime_ready(session, prepared):
    resources = {resource["node"]: resource for resource in session["resources"]}
    for node, variant, _, _, _, _ in prepared:
        kind = variant["execution"]["type"]
        health = None
        if kind == "intellij":
            continue
        if kind == "process":
            resource = resources.get(node)
            if not resource or resource["type"] != kind or _live_owned_process(resource) is None:
                return False
        if kind == "compose":
            ids = _containers("io.injector.session=" + session["id"], "io.injector.node=" + node)
            if len(ids) != 1:
                return False
            running, health = _container_readiness(ids[0])
            if not running:
                return False
        if not _ready(variant, health):
            return False
    return True


def _sandbox_dependencies_ready(session, prepared, sandbox, restarted):
    from .sandbox_inventory import inspect, probe_health

    nodes = {}
    affected = {restarted}
    for node, *_ in prepared:
        info = sandbox.state["nodes"][node]
        if affected.intersection(info["dependencies"]):
            affected.add(node)
            if info["runner"] in ("alias", "group"):
                continue
        nodes[node] = info
    if not nodes:
        return True
    resources, issues, _ = inspect(session["id"], session, include_children=False)
    if any(issue["code"] in ("engine_changed", "engine_unavailable", "untracked_container") for issue in issues):
        return False
    if any(resource["node"] in nodes and nodes[resource["node"]]["runner"] != resource["type"] for resource in resources):
        return False
    health = probe_health(nodes, resources)
    return all(probe["status"] == "ready" for probe in health.values())


def ide_tool(project, target, profile, *, variants=None, registry=None):
    root = Path(project).resolve()
    data, plan = select_plan(root, target, profile, variants=variants, registry=registry)
    artifact, write = plan_render(data, root, plan["profile"], target, allow_plain=True, registry=registry)
    entry = Path(__file__).resolve().parents[1] / "injector.py"
    arguments = [entry.as_posix(), "prepare", target, "--project", root.as_posix(), "--profile", plan["profile"],
                 "--expected-config", artifact.fingerprint]
    if registry is not None:
        arguments.extend(["--registry", registry_path(root, registry).as_posix()])
    for node, choice in sorted((variants or {}).items()):
        arguments.extend(["--variant", f"{node}={choice}"])
    write()
    return {"program": sys.executable, "workingDirectory": str(root),
            "arguments": " ".join('"' + value.replace('"', '\\"') + '"' for value in arguments),
            "runConfiguration": str(artifact.run_path)}


def prepare(project, target, profile=None, mode=None, emit=lambda event: None, *,
            variants=None, registry=None, before_launch=None, observation=None, run_config_path=None,
            sandbox=None, node_projects=None, checkout_source=None):
    if target is None:
        raise RegistryError("prepare requires an application target")
    if run_config_path is not None and (before_launch is not None or observation is not None):
        raise RegistryError("a configuration output path requires a regular prepare")
    root = Path(project).resolve()
    data, plan = (sandbox.plan if sandbox is not None
                  else select_plan(root, target, profile, mode, variants=variants, registry=registry,
                                   checkout_source=checkout_source))
    profile = plan["profile"]
    with ExitStack() as stack:
        if sandbox is not None:
            directories = [sandbox.directory]
            stack.enter_context(_lock(sandbox.directory))
        else:
            directories = stack.enter_context(_locked_directories(root, registry))
        active = [(directory, session) for directory in directories if (session := _session(directory)) is not None]
        if len(active) > 1:
            raise RegistryError("multiple sessions for the default registry; run stop before preparing")
        directory, previous = active[0] if active else (directories[0], None)
        if sandbox is not None and previous and previous["id"] != sandbox.id:
            raise ExecutionRequirementError(None, "manifest identity does not match this sandbox",
                                            code="manifest_identity_mismatch")
        injection_urls = sandbox.injection_urls if sandbox is not None else None
        if observation is not None:
            if previous is not None:
                raise RegistryError(_active_observation_error)
            injection_urls = stack.enter_context(observation.proxy(data, plan))
        _verify_session_engine(previous)
        _apply_fixtures(root, registry, data, plan, node_projects)
        compose_fingerprints = {} if before_launch is not None else None
        reuse_configs = {} if sandbox is not None else None
        input_digests = {} if sandbox is not None else None
        prepared, artifact, write_config, compose_environment_resets = _preflight(
            data, plan, root, target, registry, check_hosts=True, compose_fingerprints=compose_fingerprints,
            injection_urls=injection_urls, run_config_path=run_config_path, sandbox=sandbox, node_projects=node_projects,
            reuse_configs=reuse_configs, input_digests=input_digests)
        daemon = _compose_conflicts(prepared, previous, root, bulk=sandbox is not None)
        cancel = sandbox.check_cancel if sandbox is not None else lambda: None
        restart_node = (sandbox.state.get("restartNode", target)
                        if sandbox is not None and sandbox.state.get("launchMode") == "target" else None)
        if sandbox is not None:
            sandbox.set_engine(daemon)
            signatures = sandbox.dependency_signatures(prepared, plan, reuse_configs, restart_node or target, input_digests)
        retained = [item for item in prepared if item[0] != restart_node]
        if restart_node is not None:
            old = previous.get("dependencySignatures") if previous else None
            versions = (2, 3) if restart_node == target else (3,)
            if (not isinstance(old, dict) or old.get("version") not in versions
                    or not isinstance(old.get("nodes"), dict) or not isinstance(old.get("ambient"), dict)):
                raise ExecutionRequirementError(restart_node, "full restart required to record dependency configuration",
                                                code="reuse_metadata_missing")
            before, after = old["nodes"], signatures["nodes"]
            changed = sorted(node for node in (before.keys() | after.keys()) - {restart_node}
                             if before.get(node) != after.get(node))
            if changed:
                raise ExecutionRequirementError(changed[0], "dependency configuration changed; use a full restart",
                                                code="dependency_settings_changed")
            before, after = old["ambient"], signatures["ambient"]
            managed = any(choice["execution"]["type"] in ("compose", "process") for _, choice, *_ in retained)
            ambient = (before.keys() | after.keys()) - set(signatures["targetReferences"]) if managed else set()
            if changed_env := sorted(name for name in ambient if before.get(name) != after.get(name)):
                raise ExecutionRequirementError(restart_node, f"inherited environment variable {changed_env[0]} changed; use a full restart",
                                                code="dependency_environment_changed")
            if restart_node != target:
                affected = {restart_node}
                for node, choice, *_ in retained:
                    if affected.intersection(choice["dependencies"]):
                        affected.add(node)
                        if (choice["execution"]["type"] in ("compose", "process")
                                and old.get("interfaces", {}).get(restart_node) != signatures["interfaces"][restart_node]):
                            raise ExecutionRequirementError(restart_node, "a running consumer uses this node's endpoints",
                                                            code="dependency_settings_changed")
            if not _sandbox_dependencies_ready(previous, retained, sandbox, restart_node):
                raise ExecutionRequirementError(restart_node, "restart requires ready dependencies; use a full restart",
                                                code="dependencies_not_ready")
        ide_key = None
        if before_launch is not None:
            if artifact is None or artifact.fingerprint != before_launch:
                raise RegistryError("IntelliJ settings changed or the target is not IntelliJ; regenerate the IDE task")
            if artifact.yaml_path and (not artifact.yaml_path.is_file()
                    or sha256(artifact.yaml_path.read_bytes()).hexdigest() != artifact.spring_fingerprint):
                raise RegistryError("generated Spring YAML is missing or changed; regenerate the IDE task")
            dynamic_env = any(" via environment/" in source for _, variant, settings, _, _, _ in prepared
                              if settings for channel in ("env", "vmProperties", "springProperties")
                              if channel != "springProperties" or variant["execution"]["type"] == "process"
                              for source in settings.origins[channel].values())
            if not dynamic_env:
                commands = [command for _, variant, _, command, _, _ in prepared if variant["execution"]["type"] == "process"]
                snapshot = json.dumps([data, compose_fingerprints, commands], sort_keys=True)
                ide_key = sha256(snapshot.encode("utf-8")).hexdigest()
                if _ide_session_ready(previous, prepared, ide_key):
                    emit({"phase": "reused", "order": plan["order"]})
                    return {"status": "ready", "profile": profile, "target": target, "order": plan["order"], "reused": True}
        _check_host_ports(prepared, previous)
        cancel()
        emit({"phase": "planned", "order": plan["order"]})
        _stop(directory, emit, node=restart_node)
        if restart_node is not None:
            session = _session(directory)
            prepared = [item for item in prepared if item[0] == restart_node]
        else:
            session = {"id": sandbox.id if sandbox is not None else uuid.uuid4().hex,
                       "profile": profile, "target": target, "resources": []}
        if daemon is not None:
            session["containerIdentity"] = daemon
            session["containerEngine"] = "podman"
        if sandbox is not None:
            session["attempt"] = sandbox.attempt
            session["dependencySignatures"] = signatures
        _save(directory, session)
        state_lock = sandbox.state_lock if sandbox is not None else RLock()
        node_keys = mutation_keys(prepared, reuse_configs)
        mutation_locks = {key: RLock() for keys in node_keys.values() for key in keys}

        def launch_node(item, cancel):
            node, variant, settings, command, working, environment = item
            execution = variant["execution"]
            kind = execution["type"]
            # Separate image-only projects may create resources concurrently.
            with ExitStack() as mutations:
                for key in node_keys[node]:
                    mutations.enter_context(mutation_locks[key])
                cancel()
                emit({"node": node, "phase": "starting"})
                if kind == "intellij":
                    if before_launch is None:
                        write_config()
                    emit({"node": node, "phase": "debug-ready"})
                    return
                if kind in ("process", "compose"):
                    for endpoint in variant["endpoints"].values():
                        address = endpoint["addresses"].get("host")
                        if address and (_sandbox_udp_occupied(address) if endpoint["protocol"] == "udp"
                                        else _occupied(address)):
                            port = address["port"]
                            raise ExecutionRequirementError(node, f"registered host port is already in use ({port})",
                                                            code="port_in_use", port=port)
                diagnostics = None
                if boot := execution.get("gradleBootJar"):
                    project = _node_project(root, data, node, node_projects)
                    java = command[0]
                    if kind == "compose":
                        build, _ = _gradle_wrapper(project, boot)
                        java = _process_command(execution, build, environment)[0]
                    emit({"node": node, "phase": "building"})
                    jar = _build_boot_jar(directory, session, node, project, boot, java, environment, sandbox, settings, cancel)
                    if kind == "process":
                        command = [*command, str(jar)]
                    emit({"node": node, "phase": "starting"})
                if kind == "process":
                    diagnostics = directory / f"process-{node}.log"
                    arguments = settings.jvm_arguments()
                    if settings.spring_properties:
                        if sandbox is not None:
                            config = sandbox.write_spring_config(node, settings)
                        else:
                            config = directory / f"spring-{node}.yml"
                            _artifact_path(directory, config)
                            session.setdefault("springConfigs", []).append(node)
                            _save(directory, session)
                            _replace_file(config, spring_yaml(settings))
                        arguments.append(f"-D{SPRING_LOCATION}={config.as_uri()}")
                    if sandbox is not None:
                        environment = sandbox.process_environment(node, settings, environment)
                    process = _start_process(directory, session, node,
                        [command[0], *arguments, *command[1:]], working, environment, diagnostics,
                        live_log=sandbox.log_path(node) if sandbox is not None else None,
                        masks=sandbox.masks(settings, environment) if sandbox is not None else (), state_lock=state_lock)
                    inspect = lambda: (process.poll() is None, None)
                elif kind == "compose":
                    name, service = execution["projectName"], execution["service"]
                    if _containers("com.docker.compose.project=" + name, "com.docker.compose.service=" + service):
                        raise RegistryError("Compose service already exists outside this session; choose a dedicated projectName")
                    # Write only interpolation references; actual values stay in the child environment.
                    override = directory / f"compose-{node}.json"
                    _artifact_path(directory, override)
                    override.write_text(json.dumps({"services": {service: {
                        "environment": {key: "${" + key + "?}" for key in settings.env},
                        "labels": {"io.injector.session": session["id"], "io.injector.node": node}}}}), encoding="utf-8")
                    files = []
                    if reset_keys := compose_environment_resets[node]:
                        # Podman Compose rejects overrides when a base value has a different YAML type.
                        reset = directory / f"compose-{node}-reset.yaml"
                        _artifact_path(directory, reset)
                        entries = "".join(f"      {json.dumps(key)}: !reset null\n" for key in reset_keys)
                        reset.write_text(f"services:\n  {json.dumps(service)}:\n    environment:\n{entries}", encoding="utf-8")
                        files.extend(["-f", str(reset)])
                    with state_lock:
                        session["resources"].append({"node": node, "type": kind})
                        _save(directory, session)
                    try:
                        _podman([*command, *files, "-f", str(override), "up", "-d", "--build", "--no-deps", service],
                                env=environment, cwd=working)
                    except RegistryError as error:
                        raise ExecutionRequirementError(node, str(error), code="compose_start_failed") from error
                    ids = _containers("io.injector.session=" + session["id"], "io.injector.node=" + node)
                    if len(ids) != 1:
                        raise ExecutionRequirementError(node, "expected one container for the selected Compose service",
                                                        code="compose_start_failed")
                    if sandbox is not None:
                        sandbox.collect(node, execution["service"], ids[0], settings)
                    inspect = lambda: _container_readiness(ids[0])
                else:
                    inspect = lambda: (True, None)
            emit({"node": node, "phase": "waiting"})
            try:
                _wait(variant, inspect, cancel)
            except RegistryError as error:
                log = f"; local diagnostics: {diagnostics}" if diagnostics and diagnostics.is_file() else ""
                raise ExecutionRequirementError(node, f"{error}{log}", code="readiness_failed") from error
            emit({"node": node, "phase": "ready"})

        def launch(item, cancel):
            try:
                launch_node(item, cancel)
            except ExecutionRequirementError:
                raise
            except (RegistryError, OSError, ValueError, psutil.Error, subprocess.SubprocessError) as error:
                # Child commands can contain credentials. Retain the exception type for subprocess errors.
                message = type(error).__name__ if isinstance(error, subprocess.SubprocessError) else str(error)
                raise ExecutionRequirementError(item[0], message, code=getattr(error, "code", "node_launch_failed")) from error

        try:
            launch_graph(prepared, launch, cancel, sandbox.state.get("jobs", 4) if sandbox is not None else 1)
            cancel()
            if observation is not None:
                emit({"phase": "observing"})
                recording = observation.capture(plan)
                _stop(directory, emit)
                return recording
            result = {"status": "ready", "project": str(root), "profile": profile,
                      "target": target, "order": plan["order"]}
            if ide_key is not None:
                session["idePlan"] = ide_key
                _save(directory, session)
            execution = prepared[-1][1]["execution"]
            if execution["type"] == "intellij":
                result["runConfiguration"] = str(artifact.run_path)
                result["runConfigurationName"] = artifact.run_name
                result["externalRunConfiguration"] = (not artifact.run_in_project or (
                    registry is not None and run_config_path is None and "runConfigPath" not in execution))
                result["next"] = ("Set --run-config-path to a run configuration in the IntelliJ project."
                                  if result["externalRunConfiguration"]
                                  else f"IntelliJ: select {artifact.run_name} and press Debug")
            return result
        except BaseException as error:
            emit({"phase": "rollback"})
            try:
                _stop(directory, emit, node=restart_node)
            except Exception as cleanup:
                message = str(error) if isinstance(error, RegistryError) else "preparation did not complete"
                failed_node = getattr(error, "node", None) or restart_node
                if failed_node:
                    message = message.removeprefix(f"{failed_node}: ")
                cleanup_message = str(cleanup) if isinstance(cleanup, (RegistryError, OSError, psutil.Error)) else type(cleanup).__name__
                raise ExecutionRequirementError(failed_node, f"{message}; cleanup incomplete ({cleanup_message}), run stop to retry",
                                                code="rollback_failed") from cleanup
            raise
