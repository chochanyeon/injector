"""Local launcher whose workers survive the MCP client's subprocess lifetime."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from threading import Thread
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

import psutil

from . import runtime
from .loopback import LoopbackHTTPServer
from .registry import RegistryError
from .sandbox import ROOT, SandboxError, _launch_lock, _private_file, _read, _worker_alive, _write, dispatch
from .process_identity import record_process
from .sandbox_diagnostics import _diagnostic


DIRECTORY = ROOT / ".local" / "sandbox-broker"
RECORD = DIRECTORY / "broker.json"
DIAGNOSTICS = DIRECTORY / "broker.log"


class _RequestError(SandboxError):
    def __init__(self, error):
        super().__init__("broker_unavailable", "could not reach the local sandbox broker")
        cause = error.reason if isinstance(error, URLError) else error
        self.before_dispatch = isinstance(cause, ConnectionRefusedError) or (
            isinstance(error, HTTPError) and error.code == 403)
        self.diagnostics = {"transportError": str(cause)[:512]}


class _StartupError(SandboxError):
    def __init__(self, code, message, diagnostics):
        super().__init__(code, message)
        self.diagnostics = {"brokerLog": str(DIAGNOSTICS), **diagnostics}


def _owner_path():
    return DIRECTORY / "lifetime" / "owner.json"


def _read_record(path):
    runtime._artifact_path(ROOT, path)
    try:
        record = _read(path)
    except ValueError:
        return None
    if (isinstance(record, dict) and type(record.get("pid")) is int and record["pid"] > 0
            and type(record.get("createdAt")) in (int, float)):
        return record
    return None


def _record():
    for path in (_owner_path(), RECORD):
        record = _read_record(path)
        if record and _worker_alive({"worker": record}):
            return record
    return None


def _public_status(status, record=None):
    return {"status": status, "diagnostics": {"brokerLog": str(DIAGNOSTICS)},
            **({"pid": record["pid"], "startedAt": record["createdAt"], "runtime": record.get("runtime")} if record else {})}


def _checkout_revision():
    try:
        build = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                               text=True, timeout=2, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if build.returncode == 0:
            return build.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _source_digest():
    """Fingerprint the executable checkout, including untracked modules, without Git."""
    def fail(error):
        raise error

    paths = [ROOT / "injector.py"]
    try:
        for package in ("injector_core", "verifier"):
            for directory, children, files in os.walk(ROOT / package, onerror=fail):
                children[:] = [name for name in children if not name.startswith(".")
                               and name not in ("__pycache__", "build", "node_modules")]
                paths.extend(Path(directory) / name for name in files if name.endswith((".py", ".gradle")))
        digest = sha256()
        for path in sorted(paths, key=lambda item: item.relative_to(ROOT).as_posix()):
            digest.update(path.relative_to(ROOT).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(sha256(path.read_bytes()).digest())
        return digest.hexdigest()
    except OSError:
        return None


def _with_checkout_status(status):
    if status["status"] == "stopped":
        return status
    running = status.get("runtime")
    if not isinstance(running, dict):
        running = {}
    commit, revision = running.get("commit"), running.get("revision")
    current = _checkout_revision()
    stale = None
    if current and commit:
        stale = commit != current
    elif current and revision:
        stale = not current.startswith(revision)
    started = running.get("sourceDigest")
    digest = _source_digest()
    changed = started != digest if started and digest else None
    if stale is not True and "sourceDigest" in running:
        stale = changed
    result = {**status, "stale": stale, "checkoutRevision": current,
              "checkoutSourceDigest": digest, "sourceChanged": changed}
    result.pop("refreshCommand", None)
    result.pop("warning", None)
    if stale:
        reason = "source files" if changed else "revision"
        result.update(warning=f"The broker was started from different Injector {reason}. Refresh it from a shell.",
                      refreshCommand=[sys.executable, str(ROOT / "injector.py"), "sandbox", "broker", "refresh"])
    return result


def _runtime_metadata():
    commit = _checkout_revision()
    version = _read(ROOT / "plugins" / "injector-sandbox" / "plugin.json")["version"]
    return {"version": version, "revision": commit[:7] if commit else None, "commit": commit,
            "sourceDigest": _source_digest(),
            "python": sys.version.split()[0], "platform": sys.platform,
            "executable": sys.executable, "workingDirectory": os.getcwd(), "podman": shutil.which("podman"),
            "containerConnectionConfigured": any(key in os.environ for key in ("CONTAINER_HOST", "CONTAINER_CONNECTION"))}


def _request(operation, body=None, *, record=None):
    record = record or _record()
    if record is None:
        raise SandboxError("broker_unavailable", "start injector.py sandbox broker start outside the MCP client")
    if (type(record.get("port")) is not int or not 0 < record["port"] <= 65535
            or not isinstance(record.get("token"), str) or not record["token"]):
        raise SandboxError("broker_unavailable", "the live sandbox broker record has no usable endpoint")
    route = "session-" + operation if operation in ("stop", "reset") and body and "session" in body else operation
    url = f"http://127.0.0.1:{record['port']}/{route}"
    request = Request(url, json.dumps(body or {}).encode("utf-8"),
                      headers={"Authorization": "Bearer " + record["token"], "Content-Type": "application/json"})
    try:
        timeout = 300 if operation in ("check", "list", "doctor") or operation.startswith("change-") else (
            90 if operation == "kafka-offsets" else 2 if operation == "health" else 6)
        if (body or {}).get("wait_ms"):
            timeout = 40  # Allow for launch, a bounded wait and a final health probe.
        if (operation in ("snapshot", "restore", "snapshot-delete") or route in ("session-stop", "session-reset")) and (body or {}).get("wait_ms") is None:
            timeout = 3600
        with build_opener(ProxyHandler({})).open(request, timeout=timeout) as response:
            return json.load(response)
    except (OSError, ValueError, HTTPException) as error:
        raise _RequestError(error) from error


def _health(record):
    status = _request("health", record=record)
    if (not isinstance(status, dict) or status.get("pid") != record["pid"]
            or status.get("startedAt") != record["createdAt"]):
        raise SandboxError("broker_unavailable", "the sandbox broker endpoint reported a different process identity")
    return status


def _request_with_recovery(operation, body, record, *, validate=None):
    if record is None:
        _manage("start", automatic=True)
        record = _record()
    if validate is not None:
        validate(record)
    try:
        return _request(operation, body, record=record)
    except _RequestError as error:
        if not record or _worker_alive({"worker": record}):
            raise
        if not error.before_dispatch and operation != "check":
            raise SandboxError(
                "broker_unavailable",
                "The broker exited after the request may have been accepted. Check session or run status before retrying.",
            ) from error
        _manage("start", automatic=True)
        replacement = _record()
        if validate is not None:
            validate(replacement)
        return _request(operation, body, record=replacement)


def _failure_diagnostics(error, record=None):
    result = {"brokerLog": str(DIAGNOSTICS), **getattr(error, "diagnostics", {})}
    if record is None:
        try:
            record = _record()
        except (OSError, ValueError):
            pass
    if record:
        result["broker"] = _with_checkout_status(_public_status("unreachable", record))
    return result


def broker_health():
    record = None
    try:
        record = _record()
        if record is None:
            return _public_status("stopped")
        return _with_checkout_status(_health(record))
    except (OSError, ValueError) as error:
        return _with_checkout_status({**_public_status("unreachable", record),
                                      "error": _diagnostic(error, "broker_unavailable")})


def mcp_launch(operation, scope, **options):
    if options.get("wait_ms") == 0 and operation not in ("snapshot", "restore", "snapshot-delete", "stop", "reset"):
        options.pop("wait_ms")  # Keep immediate launches compatible with older brokers.
    if options.get("jobs") is None:
        options.pop("jobs", None)
    record = None
    try:
        if operation in ("list", "doctor"):
            if record := _record():
                try:
                    result = _request(operation, {**options, "scope": scope}, record=record)
                    if operation == "doctor" and "broker" in result:
                        result["broker"] = _with_checkout_status(result["broker"])
                    return result
                except SandboxError:
                    pass
            return dispatch(operation, scope=scope, **options)
        record = _record()
        return _request_with_recovery(operation, {**options, "scope": scope}, record)
    except (OSError, ValueError) as error:
        return {"schemaVersion": 1, "operation": operation, "status": "error",
                "error": _diagnostic(error, "broker_unavailable"), "diagnostics": _failure_diagnostics(error, record)}


def verifier_in_broker(operation, project, policy, *, storage, **options):
    from verifier.change_verification import EVIDENCE_VERSION, describe, doctor

    record = _record()
    if record is None and operation == "doctor":
        return doctor(project, policy)
    if record is None and operation == "plan":
        return describe(project, policy, **options)
    def validate(current):
        if current is None:
            raise SandboxError("broker_unavailable", "Start the broker from the intended verification environment")
        if (current.get("verifierEvidenceVersion") != EVIDENCE_VERSION or "verifierStorage" not in current
                or current.get("verifierSparseCheckout") != 2 or
                (operation == "plan" or options.get("keep_failed_checkouts")) and not current.get("verifierPlanAndRetention")):
            raise SandboxError("broker_refresh_required", "Refresh the broker with injector.py sandbox broker refresh")
        if storage != Path(current["verifierStorage"]):
            raise SandboxError("broker_storage_mismatch", "Set the same absolute INJECTOR_VERIFIER_DATA for MCP and the "
                               "broker, then run injector.py sandbox broker refresh")

    body = {"project": str(project), "policy": str(policy), **options}
    if operation == "start":
        return _request_with_recovery("change-start", body, record, validate=validate)
    validate(record)
    return _request(f"change-{operation}", body, record=record)


def _serve():
    owner = _owner_path()
    runtime._artifact_path(ROOT, owner)
    owner.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The manager's separate startup lock is released after admission.
    with ExitStack() as lifetime:
        try:
            lifetime.enter_context(runtime._lock(owner.parent))
        except RegistryError as error:
            raise SandboxError("broker_already_running", "a serving sandbox broker holds the lifetime lock") from error
        if _record() is not None:
            raise SandboxError("broker_already_running", "a broker already owns this state directory")
        _serve_locked(owner)


def _serve_locked(owner):
    token = secrets.token_urlsafe(32)
    launch_source = os.environ.pop("INJECTOR_INTERNAL_BROKER_SOURCE", "cli")
    launch_id = os.environ.pop("INJECTOR_INTERNAL_BROKER_LAUNCH", None)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def log_message(self, *_args):
            pass

        def do_POST(self):
            key = self.headers.get("Authorization", "")
            if not secrets.compare_digest(key.encode(), ("Bearer " + token).encode()):
                self.send_error(403)
                return
            if self.path == "/stop":
                result = {"status": "stopped"}
            elif self.path == "/health":
                result = _public_status("running", record)
            elif self.path in ("/start", "/reuse", "/check", "/restart", "/restart-target", "/list", "/doctor",
                               "/snapshot", "/restore", "/snapshot-delete", "/session-stop", "/session-reset", "/kafka-offsets",
                               "/change-start", "/change-plan", "/change-doctor", "/change-status", "/change-gate"):
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 16384:
                        raise ValueError
                    data = json.loads(self.rfile.read(size))
                    if self.path in ("/start", "/reuse", "/restart", "/restart-target"):
                        data["launch_source"] = "broker"
                    if self.path.startswith("/change-"):
                        from verifier.change_verification import (blocked_result, describe, doctor, gate_run, get_run,
                                                                  start_run, storage_root)

                        try:
                            project, policy = Path(data.pop("project")), Path(data.pop("policy"))
                            storage = storage_root()
                            if self.path == "/change-start":
                                keep_failed = data.pop("keep_failed_checkouts", False)
                                result = start_run(storage, describe(project, policy, **data),
                                                   keep_failed_checkouts=keep_failed)
                            elif self.path == "/change-plan":
                                result = describe(project, policy, **data)
                            elif self.path == "/change-doctor":
                                result = doctor(project, policy)
                            else:
                                action = gate_run if self.path == "/change-gate" else get_run
                                result = action(storage, data.pop("run_id"), project, policy, **data)
                        except (OSError, ValueError, subprocess.SubprocessError) as error:
                            result = blocked_result(error)
                    else:
                        operation = self.path[1:].removeprefix("session-")
                        result = dispatch(operation, **data)
                except (TypeError, ValueError):
                    self.send_error(400)
                    return
            else:
                self.send_error(404)
                return
            raw = json.dumps(result).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            if self.path == "/stop":
                self.server.shutdown()

    with LoopbackHTTPServer(("127.0.0.1", 0), Handler) as server:
        from verifier.change_verification import EVIDENCE_VERSION, storage_root

        metadata = _runtime_metadata()
        metadata["launchSource"] = launch_source
        record = {**record_process(os.getpid(), "createdAt"),
                  "port": server.server_port, "token": token, "runtime": metadata, "launchId": launch_id,
                  "verifierStorage": str(storage_root()),
                  "verifierEvidenceVersion": EVIDENCE_VERSION, "verifierSparseCheckout": 2,
                  "verifierPlanAndRetention": True}
        _write(owner, record)
        _write(RECORD, record)
        print(f"Broker start pid={os.getpid()} revision={metadata['revision']}", file=sys.stderr, flush=True)
        server.serve_forever()


def _spawn(automatic):
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    if automatic and os.name == "nt":
        flags |= subprocess.CREATE_BREAKAWAY_FROM_JOB
    launch_id = secrets.token_hex(16)
    with open(DIAGNOSTICS, "ab", opener=_private_file) as output:
        offset = output.tell()
        try:
            process = subprocess.Popen([sys.executable, str(ROOT / "injector.py"), "sandbox", "broker", "_serve"],
                                       cwd=ROOT, creationflags=flags, start_new_session=os.name != "nt",
                                       env={**os.environ, "INJECTOR_INTERNAL_BROKER_SOURCE": "mcp" if automatic else "cli",
                                            "INJECTOR_INTERNAL_BROKER_LAUNCH": launch_id},
                                       stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
        except OSError as error:
            output.write(f"Broker spawn failed: {error}\n".encode("utf-8", errors="replace"))
            output.flush()
            external = automatic and os.name == "nt" and getattr(error, "winerror", None) == 5
            message = ("run sandbox broker start from a shell outside the MCP client" if external
                       else "could not spawn the local sandbox broker")
            raise _StartupError("broker_external_required" if external else "broker_unavailable",
                                message, _startup_diagnostics(offset)) from error
    deadline = time.monotonic() + 6
    diagnostics = {}
    while time.monotonic() < deadline and process.poll() is None:
        try:
            record = _record()
            # Windows virtual environments can launch the real Python as a child process.
            if record and record.get("launchId") == launch_id:
                status = _health(record)
                Thread(target=process.wait, daemon=True).start()
                return status
        except (OSError, ValueError) as error:
            diagnostics["startupProbeError"] = str(error)
        time.sleep(0.1)
    exit_code = process.poll()
    if exit_code is None:
        try:
            children = psutil.Process(process.pid).children(recursive=True)
            process.kill()
            for child in reversed(children):
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass
            process.wait(timeout=3)
        except (OSError, psutil.Error, subprocess.TimeoutExpired) as error:
            diagnostics["startupCleanupError"] = str(error)
    diagnostics.update(_startup_diagnostics(offset), startupExitCode=exit_code, startupTimedOut=exit_code is None)
    raise _StartupError("broker_unavailable", "local sandbox broker did not start", diagnostics)


def _startup_diagnostics(offset):
    with DIAGNOSTICS.open("rb") as log:
        end = log.seek(0, os.SEEK_END)
        log.seek(max(offset, end - 4096))
        tail = log.read(4096).decode("utf-8", errors="replace").strip()
    return {"startupLogTail": tail} if tail else {}


def _manage(action, automatic=False):
    runtime._artifact_path(ROOT, RECORD)
    runtime._artifact_path(ROOT, DIAGNOSTICS)
    if action == "stop" and not DIRECTORY.is_dir():
        return _public_status("stopped")
    DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _launch_lock(DIRECTORY, timeout=15):
        record = _record()
        if record is not None:
            if action == "start":
                return _with_checkout_status(_health(record))
            _health(record)
            _request("stop", record=record)
            deadline = time.monotonic() + 6
            while _worker_alive({"worker": record}):
                if time.monotonic() >= deadline:
                    raise SandboxError("broker_unavailable", "local sandbox broker did not exit")
                time.sleep(0.1)
        if action == "stop":
            return _public_status("stopped")
        return _spawn(automatic)


def argument_parser():
    parser = argparse.ArgumentParser(prog="injector.py sandbox broker")
    parser.add_argument("action", choices=("start", "status", "stop", "refresh", "_serve"))
    return parser


def main(argv):
    action = argument_parser().parse_args(argv).action
    if action == "_serve":
        return _serve()
    try:
        result = broker_health() if action == "status" else _manage(action)
    except (OSError, ValueError) as error:
        result = {**_public_status("error"), "error": str(error),
                  "diagnostics": _failure_diagnostics(error)}
    print(json.dumps({"schemaVersion": 1, "operation": "broker", **result}))
    return int(result["status"] in ("error", "unreachable"))
