"""Local launcher whose workers survive the MCP client's subprocess lifetime."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import subprocess
import sys
from threading import Thread
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

import psutil

from . import runtime
from .sandbox import ROOT, SandboxError, _read, _worker_alive, _write, dispatch


DIRECTORY = ROOT / ".local" / "sandbox-broker"
RECORD = DIRECTORY / "broker.json"


def _record():
    runtime._artifact_path(ROOT, RECORD)
    record = _read(RECORD)
    return record if record and _worker_alive({"worker": record}) else None


def _request(operation, body=None):
    record = _record()
    if record is None:
        raise SandboxError("broker_unavailable", "start injector.py sandbox broker start outside the MCP client")
    url = f"http://127.0.0.1:{record['port']}/{operation}"
    request = Request(url, json.dumps(body or {}).encode("utf-8"),
                      headers={"Authorization": "Bearer " + record["token"], "Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=300 if operation in ("check", "list", "doctor") else 6) as response:
            return json.load(response)
    except (URLError, TimeoutError) as error:
        raise SandboxError("broker_unavailable", "could not reach the local sandbox broker") from error


def mcp_launch(operation, scope, **options):
    try:
        return _request(operation, {**options, "scope": scope})
    except SandboxError as error:
        return {"schemaVersion": 1, "operation": operation, "status": "error",
                "error": {"code": error.code, "message": str(error)}}


def _serve():
    token = secrets.token_urlsafe(32)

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
            elif self.path in ("/start", "/check", "/restart", "/restart-target", "/list", "/doctor"):
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 16384:
                        raise ValueError
                    data = json.loads(self.rfile.read(size))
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

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        _write(RECORD, {"pid": os.getpid(), "createdAt": psutil.Process().create_time(),
                        "port": server.server_port, "token": token})
        server.serve_forever()


def _start():
    runtime._artifact_path(ROOT, RECORD)
    DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    with runtime._lock(DIRECTORY):
        if _record() is not None:
            return {"status": "running"}
        flags = subprocess.DETACHED_PROCESS if os.name == "nt" else 0
        process = subprocess.Popen([sys.executable, str(ROOT / "injector.py"), "sandbox", "broker", "_serve"],
                                   cwd=ROOT, creationflags=flags, start_new_session=os.name != "nt",
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        Thread(target=process.wait, daemon=True).start()
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline and process.poll() is None:
            if _record() is not None:
                return {"status": "running"}
            time.sleep(0.1)
        raise SandboxError("broker_unavailable", "local sandbox broker did not start")


def _stop():
    with runtime._lock(DIRECTORY):
        if _record() is None:
            return {"status": "stopped"}
        _request("stop")
        deadline = time.monotonic() + 6
        while _record() is not None:
            if time.monotonic() >= deadline:
                raise SandboxError("broker_unavailable", "local sandbox broker did not exit")
            time.sleep(0.1)
        return {"status": "stopped"}


def main(argv):
    parser = argparse.ArgumentParser(prog="injector.py sandbox broker")
    parser.add_argument("action", choices=("start", "status", "stop", "_serve"))
    action = parser.parse_args(argv).action
    if action == "_serve":
        return _serve()
    try:
        if action == "start":
            result = _start()
        elif action == "stop" and DIRECTORY.is_dir():
            result = _stop()
        else:
            result = {"status": "running" if _record() else "stopped"}
    except (OSError, ValueError) as error:
        result = {"status": "error", "error": str(error)}
    print(json.dumps({"schemaVersion": 1, "operation": "broker", **result}))
    return int(result["status"] == "error")
