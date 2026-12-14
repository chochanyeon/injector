"""Local launcher whose workers survive the MCP client's subprocess lifetime."""
import argparse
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
from urllib.request import ProxyHandler, Request, build_opener

import psutil

from . import runtime
from .loopback import LoopbackHTTPServer
from .sandbox import ROOT, SandboxError, _diagnostic, _launch_lock, _private_file, _read, _worker_alive, _write, dispatch


DIRECTORY = ROOT / ".local" / "sandbox-broker"
RECORD = DIRECTORY / "broker.json"
DIAGNOSTICS = DIRECTORY / "broker.log"


def _record():
    runtime._artifact_path(ROOT, RECORD)
    record = _read(RECORD)
    return record if record and _worker_alive({"worker": record}) else None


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


def _with_checkout_status(status):
    if status["status"] == "stopped":
        return status
    running = status.get("runtime") or {}
    commit, revision = running.get("commit"), running.get("revision")
    current = _checkout_revision()
    stale = None
    if current and commit:
        stale = commit != current
    elif current and revision:
        stale = not current.startswith(revision)
    result = {**status, "stale": stale, "checkoutRevision": current}
    if stale:
        result.update(warning="The broker was started from a different Injector revision. Refresh it from a shell.",
                      refreshCommand=[sys.executable, str(ROOT / "injector.py"), "sandbox", "broker", "refresh"])
    return result


def _runtime_metadata():
    commit = _checkout_revision()
    version = _read(ROOT / "plugins" / "injector-sandbox" / "plugin.json")["version"]
    return {"version": version, "revision": commit[:7] if commit else None, "commit": commit,
            "python": sys.version.split()[0], "platform": sys.platform,
            "executable": sys.executable, "workingDirectory": os.getcwd(), "podman": shutil.which("podman"),
            "containerConnectionConfigured": any(key in os.environ for key in ("CONTAINER_HOST", "CONTAINER_CONNECTION"))}


def _request(operation, body=None, *, record=None):
    record = record or _record()
    if record is None:
        raise SandboxError("broker_unavailable", "start injector.py sandbox broker start outside the MCP client")
    url = f"http://127.0.0.1:{record['port']}/{operation}"
    request = Request(url, json.dumps(body or {}).encode("utf-8"),
                      headers={"Authorization": "Bearer " + record["token"], "Content-Type": "application/json"})
    try:
        timeout = 300 if operation in ("check", "list", "doctor") or operation.startswith("change-") else (
            2 if operation == "health" else 6)
        with build_opener(ProxyHandler({})).open(request, timeout=timeout) as response:
            return json.load(response)
    except (OSError, ValueError) as error:
        raise SandboxError("broker_unavailable", "could not reach the local sandbox broker") from error


def broker_health():
    record = None
    try:
        record = _record()
        if record is None:
            return _public_status("stopped")
        return _with_checkout_status(_request("health", record=record))
    except (OSError, ValueError) as error:
        return _with_checkout_status({**_public_status("unreachable", record),
                                      "error": _diagnostic(error, "broker_unavailable")})


def mcp_launch(operation, scope, **options):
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
        if record is None:
            _manage("start", automatic=True)
        return _request(operation, {**options, "scope": scope}, record=record)
    except (OSError, ValueError) as error:
        return {"schemaVersion": 1, "operation": operation, "status": "error",
                "error": _diagnostic(error, "broker_unavailable"), "diagnostics": {"brokerLog": str(DIAGNOSTICS)}}


def verifier_in_broker(operation, project, policy, *, storage, **options):
    from verifier.change_verification import EVIDENCE_VERSION, describe, doctor

    record = _record()
    if record is None and operation == "doctor":
        return doctor(project, policy)
    if record is None and operation == "plan":
        return describe(project, policy, **options)
    if record is None and operation == "start":
        _manage("start", automatic=True)
        record = _record()
    if record is None:
        raise SandboxError("broker_unavailable", "Start the broker from the intended verification environment")
    if (record.get("verifierEvidenceVersion") != EVIDENCE_VERSION or "verifierStorage" not in record
            or record.get("verifierSparseCheckout") != 2):
        raise SandboxError("broker_refresh_required", "Refresh the broker with injector.py sandbox broker refresh")
    if (operation == "plan" or options.get("keep_failed_checkouts")) and not record.get("verifierPlanAndRetention"):
        raise SandboxError("broker_refresh_required", "Refresh the broker with injector.py sandbox broker refresh")
    if storage != Path(record["verifierStorage"]):
        raise SandboxError("broker_storage_mismatch", "Set the same absolute INJECTOR_VERIFIER_DATA for MCP and the "
                           "broker, then run injector.py sandbox broker refresh")
    return _request(f"change-{operation}", {"project": str(project), "policy": str(policy), **options}, record=record)


def _serve():
    token = secrets.token_urlsafe(32)
    launch_source = os.environ.pop("INJECTOR_INTERNAL_BROKER_SOURCE", "cli")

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
            elif self.path in ("/start", "/check", "/restart", "/restart-target", "/list", "/doctor",
                               "/change-start", "/change-plan", "/change-doctor", "/change-status", "/change-gate"):
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 16384:
                        raise ValueError
                    data = json.loads(self.rfile.read(size))
                    if self.path in ("/start", "/restart", "/restart-target"):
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
                        result = dispatch(self.path[1:], **data)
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
        record = {"pid": os.getpid(), "createdAt": psutil.Process().create_time(),
                  "port": server.server_port, "token": token, "runtime": metadata, "verifierStorage": str(storage_root()),
                  "verifierEvidenceVersion": EVIDENCE_VERSION, "verifierSparseCheckout": 2,
                  "verifierPlanAndRetention": True}
        _write(RECORD, record)
        print(f"Broker start pid={os.getpid()} revision={metadata['revision']}", file=sys.stderr, flush=True)
        server.serve_forever()


def _spawn(automatic):
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    if automatic and os.name == "nt":
        flags |= subprocess.CREATE_BREAKAWAY_FROM_JOB
    try:
        with open(DIAGNOSTICS, "ab", opener=_private_file) as output:
            process = subprocess.Popen([sys.executable, str(ROOT / "injector.py"), "sandbox", "broker", "_serve"],
                                       cwd=ROOT, creationflags=flags, start_new_session=os.name != "nt",
                                       env={**os.environ, "INJECTOR_INTERNAL_BROKER_SOURCE": "mcp" if automatic else "cli"},
                                       stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
    except OSError as error:
        if automatic and os.name == "nt" and getattr(error, "winerror", None) == 5:
            raise SandboxError("broker_external_required", "run sandbox broker start from a shell outside the MCP client") from error
        raise
    Thread(target=process.wait, daemon=True).start()
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline and process.poll() is None:
        if record := _record():
            return _public_status("running", record)
        time.sleep(0.1)
    raise SandboxError("broker_unavailable", "local sandbox broker did not start")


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
                return _public_status("running", record)
            _request("stop", record=record)
            deadline = time.monotonic() + 6
            while _record() is not None:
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
        result = {**_public_status("error"), "error": str(error)}
    print(json.dumps({"schemaVersion": 1, "operation": "broker", **result}))
    return int(result["status"] in ("error", "unreachable"))
