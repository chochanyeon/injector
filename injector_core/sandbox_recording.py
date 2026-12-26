"""Temporarily relay user traffic to one live HTTP endpoint and draft response checks."""
from collections import Counter
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler
import re
from threading import Lock, Thread
import time
from urllib.parse import parse_qsl, unquote, unquote_plus, urlsplit
from uuid import uuid4

from . import runtime, sandbox
from .loopback import LoopbackHTTPServer
from .observation import _MAX_BODY, _filtered, _project_fields, _scenario_inputs, _selected_http_target
from .observation_contract import _SCHEMA, validate_document
from .registry import RegistryError, _parse_json
from .resolution import _SECRET_NAME


_SENSITIVE = re.compile(r"authorization|cookie|session|bearer|csrf|signature|access.?key|jwt", re.I)
_OPEN = ("queued", "recording", "closing")


class _Skip(Exception):
    """Report a reason without persisting request or response text."""


def _private(name):
    return _SECRET_NAME.search(name) or _SENSITIVE.search(name)


def _json_strings(value):
    if isinstance(value, dict):
        yield from value
        for child in value.values():
            yield from _json_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _json_strings(child)
    elif isinstance(value, str):
        yield value


def _has_secret(value):
    if isinstance(value, dict):
        return any(_private(key) or _has_secret(child) for key, child in value.items())
    if isinstance(value, list):
        return any(map(_has_secret, value))
    return isinstance(value, str) and value.lower().startswith(("bearer ", "basic "))


def _directory(session, recording):
    if not isinstance(recording, str) or not re.fullmatch(r"[a-f0-9]{32}", recording):
        raise sandbox.SandboxError("unknown_recording", "select a recording ID in this sandbox")
    path = session.directory / "recordings" / recording
    runtime._artifact_path(session.directory, path)
    return path


def _current(session):
    path = session.attempt_directory / "http-recorder.json"
    runtime._artifact_path(session.directory, path)
    return sandbox._read(path)


def _status(session, identifier):
    directory = _directory(session, identifier)
    file = directory / "status.json"
    runtime._artifact_path(session.directory, file)
    record = sandbox._read(file)
    if not record or record.get("recordingId") != identifier:
        raise sandbox.SandboxError("unknown_recording", "recording not found in this session")
    if record["status"] in _OPEN and (record["attempt"] != session.attempt or not sandbox._worker_alive(session.state)):
        record.pop("url", None)
        record["status"] = "interrupted"
    return record


def control(session, action, *, recording=None, node=None, endpoint="http", seconds=300, limit=16,
            include_json=False, query_key=None, response_field=None, origin=None, wait_ms=5000,
            sequence=False, header=None):
    sandbox._validate_wait(wait_ms)
    if action == "record-start":
        query, fields = query_key or [], response_field or []
        allowed = _SCHEMA["$defs"]["replayRequest"]["properties"]["headers"]["propertyNames"]["enum"]
        if (type(sequence) is not bool or header is not None and
                (not isinstance(header, list) or any(not isinstance(key, str) or key.lower() not in allowed for key in header))):
            raise sandbox.SandboxError("invalid_recording", "select business headers from " + ", ".join(allowed))
        if (type(seconds) is not int or not 1 <= seconds <= 1800 or type(limit) is not int or not 1 <= limit <= 16
                or type(include_json) is not bool or not isinstance(query, list) or not isinstance(fields, list)
                or len(query) > 16 or len(fields) > 16 or not isinstance(endpoint, str)
                or not all(isinstance(key, str) and key and len(key) <= 256 and not _private(key) for key in query)
                or not all(isinstance(key, str) and not _private(key) and re.fullmatch(r"/(?:[^~]|~[01]){1,255}", key)
                           for key in fields)):
            raise sandbox.SandboxError("invalid_recording", "check capture limits, query names and response pointers")
        if origin is not None and (not isinstance(origin, str) or not re.fullmatch(
                r"http://(?:127\.0\.0\.1|localhost|\[::1\]):[1-9][0-9]{0,4}", origin)
                or int(origin.rsplit(":", 1)[1]) > 65535):
            raise sandbox.SandboxError("invalid_recording", "provide the exact loopback frontend origin including its port")
        with session.control():
            fresh = sandbox._session(session.id)
            if (fresh.attempt != session.attempt or fresh.state["status"] != "ready"
                    or not fresh.state.get("httpRecording") or not sandbox._worker_alive(fresh.state)):
                raise sandbox.SandboxError("recording_unavailable", "choose a ready headless sandbox")
            target = fresh.state["input"]["target"]
            node = node or target
            nodes = fresh.state["nodes"]
            if (not isinstance(node, str) or node not in nodes or nodes[node]["runner"] not in ("process", "compose")
                    or node != target and nodes[target]["runner"] != "group"):
                raise sandbox.SandboxError("invalid_recording", "choose the target app or a managed group member")
            if current := _current(fresh):
                state = _status(fresh, current["recordingId"])
                if state["status"] in _OPEN:
                    raise sandbox.SandboxError("recording_active", "read record-status and stop the current recording first")
            recording = uuid4().hex
            directory = _directory(fresh, recording)
            directory.mkdir(parents=True, mode=0o700)
            sandbox._write(directory / "status.json", {"recordingId": recording, "attempt": fresh.attempt,
                                                       "status": "queued", "directory": str(directory)})
            sandbox._write(fresh.attempt_directory / "http-recorder.json", {
                "recordingId": recording, "node": node, "endpoint": endpoint, "seconds": seconds,
                "sequence": sequence, "headers": sorted({key.lower() for key in header or []}),
                "limit": limit, "includeJson": include_json, "queryKeys": query, "responseFields": fields, "origin": origin,
            })
    elif action == "record-stop":
        if _status(session, recording)["status"] in _OPEN:
            sandbox._write(_directory(session, recording) / "stop.json", {"stop": True})
    elif recording is None:
        recording = (_current(session) or {}).get("recordingId")
    pending = ("queued",) if action == "record-start" else _OPEN if action == "record-stop" else ()
    result = sandbox._wait_for(session, wait_ms, lambda current: _status(current, recording), pending)[1]
    if result["status"] in pending:
        result["nextAction"] = "record-status"
    return result


def _handler(recorder):
    class Relay(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(8)
            super().setup()

        def log_message(self, *_args):
            pass

        def relay(self):
            if recorder.options.get("sequence") and self.command not in ("HEAD", "OPTIONS"):
                if not recorder.sequence_lock.acquire(blocking=False):
                    return self.send_error(409, "wait for the previous recorded response")
                try:
                    return self.forward()
                finally:
                    recorder.sequence_lock.release()
            return self.forward()

        def forward(self):
            host = f"127.0.0.1:{self.server.server_port}"
            origin = self.headers.get("Origin")
            if (self.headers.get_all("Host") != [host] or len(self.headers.get_all("Origin", [])) > 1
                    or origin is not None and origin not in ("http://" + host, recorder.options["origin"])
                    or self.headers.get("Sec-Fetch-Site") == "cross-site" and not origin):
                return self.send_error(403)
            try:
                path = urlsplit(self.path)
            except ValueError:
                return self.send_error(400)
            lengths = self.headers.get_all("Content-Length", [])
            if (not self.path.startswith("/") or path.scheme or path.netloc or path.fragment
                    or self.headers.get("Transfer-Encoding") or self.headers.get("Upgrade") or len(lengths) > 1
                    or lengths and not re.fullmatch(r"[0-9]{1,9}", lengths[0])):
                return self.send_error(400)
            length = int(lengths[0]) if lengths else 0
            if length > _MAX_BODY:
                return self.send_error(413)
            body = self.rfile.read(length)
            if len(body) != length or not recorder.live():
                return self.send_error(503)
            headers = _filtered(self.headers.items(), "host", "content-length", "accept-encoding")
            upstream = recorder.upstream
            client = HTTPConnection(upstream.hostname, upstream.port, timeout=8)
            responded = False
            try:
                client.putrequest(self.command, self.path, skip_accept_encoding=True)
                for key, value in headers:
                    client.putheader(key, value)
                if lengths:
                    client.putheader("Content-Length", str(length))
                client.endheaders(body if lengths else None)
                with client.getresponse() as reply:
                    content = reply.read(_MAX_BODY + 1)
                    if self.command not in ("HEAD", "OPTIONS"):
                        recorder.record(self.command, self.path, self.headers.get_content_type(), body, reply, content,
                                        self.headers)
                    self.send_response_only(reply.status)
                    responded = True
                    self.close_connection = True
                    for key, value in _filtered(reply.getheaders(), "content-length"):
                        self.send_header(key, value)
                    self.send_header("Connection", "close")
                    if self.command == "HEAD" and (size := reply.getheader("Content-Length")) and size.isdecimal():
                        self.send_header("Content-Length", size)
                    elif reply.status not in (204, 304) and len(content) <= _MAX_BODY:
                        self.send_header("Content-Length", str(len(content)))
                    self.end_headers()
                    self.wfile.write(content)
                    while not reply.isclosed() and recorder.live() and (chunk := reply.read(65536)):
                        self.wfile.write(chunk)
            except (OSError, HTTPException, ValueError):
                self.close_connection = True
                if not responded and not self.wfile.closed:
                    self.send_error(502, "HTTP recorder relay failed")
            finally:
                client.close()

        do_GET = do_HEAD = do_OPTIONS = do_POST = do_PUT = do_PATCH = do_DELETE = relay

    return Relay


class LiveRecorder:
    def __init__(self, session, data, plan):
        self.session, self.data, self.plan = session, data, plan
        self.identifier = self.server = None
        self.control_path = session.attempt_directory / "http-recorder.json"
        self.modified = None
        self.lock = Lock()
        self.sequence_lock = Lock()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def live(self):
        if (time.monotonic() >= self.deadline or len(self.cases) >= self.options["limit"]
                or (self.folder / "stop.json").exists()):
            return False
        current = sandbox._session(self.session.id)
        manifest = runtime._session(current.directory)
        return (current.attempt == self.session.attempt and current.state["status"] == "ready"
                and manifest and manifest.get("attempt", 1) == current.attempt and manifest["id"] == current.id)

    def persist(self, status, **extra):
        extra.update(statusOnlyCases=self.status_only, writeCases=self.writes,
                     sequence=self.options.get("sequence", False))
        sandbox._write(self.folder / "status.json", {"status": status, "recordingId": self.identifier,
                       "attempt": self.session.attempt, "directory": str(self.folder),
                       "recorded": len(self.cases), "skipped": dict(self.skipped), "reviewRequired": True, **extra})

    def poll(self):
        if self.server is not None:
            if not self.live():
                self.close()
            return
        try:
            modified = self.control_path.stat().st_mtime_ns
        except FileNotFoundError:
            return
        if modified == self.modified:
            return
        options = _current(self.session)
        self.modified = modified
        if not options or self.identifier == options["recordingId"]:
            return
        self.options = options
        self.identifier = options["recordingId"]
        self.folder = _directory(self.session, self.identifier)
        self.cases, self.skipped = [], Counter()
        self.status_only = []
        self.writes = []
        self.steps = []
        try:
            self.node, self.upstream = _selected_http_target(self.data, self.plan, options["node"], options["endpoint"])
            self.deadline = time.monotonic() + options["seconds"]
            if not self.live():
                self.persist("complete")
                return
            self.server = LoopbackHTTPServer(("127.0.0.1", 0), _handler(self))
            self.server.daemon_threads = False
            self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            self.url = f"http://127.0.0.1:{self.server.server_port}{self.upstream.path}"
            self.thread.start()
            self.persist("recording", url=self.url)
        except (OSError, RegistryError):
            self.persist("failed", error={"code": "recording_setup_failed", "message": "select a local HTTP endpoint"})

    def close(self):
        if self.server is None:
            return
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.server = None
        summary = {}
        if self.options.get("sequence") and self.skipped:
            self.persist("failed", error={"code": "recording_sequence_incomplete",
                                          "message": "review skipped requests before replaying a flow"})
            return
        if self.cases:
            suite = {"schemaVersion": 1, "name": "recorded", "target": self.plan["targets"][0],
                     "profile": self.plan["profile"], "cases": self.cases}
            if overrides := sandbox._effective_input(self.session.state)["variants"]:
                suite["variantOverrides"] = overrides
            try:
                if self.steps:
                    sequence = {**self.steps[-1], "name": "recorded-flow"}
                    if len(self.steps) > 1:
                        sequence["setup"] = [{"request": item["request"], "expect": item["expect"]}
                                             for item in self.steps[:-1]]
                    sandbox._write(self.folder / "flow.json", validate_document(sequence, "scenario"))
                    suite["cases"] = [{"scenario": "flow.json"}]
                    summary["flow"] = str(self.folder / "flow.json")
                sandbox._write(self.folder / "suite.json", validate_document(suite, "suite"))
            except (OSError, RegistryError):
                self.persist("failed", error={"code": "recording_export_failed",
                                              "message": "Check the recording directory and review saved cases."})
                return
            summary["suite"] = str(self.folder / "suite.json")
        self.persist("complete", **summary)

    def record(self, method, path, content_type, body, reply, content, headers):
        with self.lock:
            if len(self.cases) >= self.options["limit"]:
                return
            try:
                document = self._draft(method, path, content_type, body, reply, content, headers)
                filename = document["name"] + ".json"
                sandbox._write(self.folder / filename, document)
                self.cases.append({"scenario": filename})
                if not document["expect"]["fields"]:
                    self.status_only.append(filename)
                if method not in ("GET", "HEAD", "OPTIONS"):
                    self.writes.append(filename)
                if self.options.get("sequence"):
                    self.steps.append(document)
            except _Skip as reason:
                self.skipped[str(reason)] += 1
            except OSError:
                self.skipped["case_write_failed"] += 1
            except (ValueError, RecursionError):
                self.skipped["unsupported"] += 1
            try:
                self.persist("recording", url=self.url)
            except OSError:
                # The upstream may have committed a write. Preserve its response.
                self.skipped["status_write_failed"] += 1

    def _draft(self, method, path, content_type, body, reply, content, headers=None):
        parsed = urlsplit(path)
        if parsed.query and any(key not in self.options["queryKeys"] for key, _ in parse_qsl(
                parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=32)):
            raise _Skip("query_not_selected")
        request = {"method": method, "path": path}
        for key in self.options.get("headers", []):
            values = headers.get_all(key, [])
            if len(values) > 1:
                raise _Skip("duplicate_header")
            if values:
                request.setdefault("headers", {})[key] = values[0]
        if body:
            if not self.options["includeJson"]:
                raise _Skip("request_body_disabled")
            if not (content_type == "application/json" or content_type.endswith("+json")):
                raise _Skip("unsupported_body")
            request["json"] = _parse_json(body.decode("utf-8"))
        if len(content) > _MAX_BODY or reply.getheader("Content-Encoding"):
            raise _Skip("large_or_encoded_response")
        mime = reply.headers.get_content_type()
        fields = self.options["responseFields"]
        if mime != "application/json" and not mime.endswith("+json") and reply.status != 204:
            raise _Skip("non_api_response")
        if not fields and content:
            data = _parse_json(content.decode("utf-8"))
            if isinstance(data, dict):
                fields = ["/" + key for key, value in data.items() if type(value) is bool
                          and re.fullmatch(r"[\w.-]{1,128}", key) and not _private(key)][:16]
        expected = _project_fields(content, fields)
        if len(expected) != len(fields):
            raise _Skip("missing_response_field")
        inspected = [unquote(parsed.path), unquote_plus(parsed.query)]
        inspected.extend(_json_strings([request, expected]))
        if (_private(unquote(parsed.path)) or _has_secret(request.get("json")) or _has_secret(expected)
                or any(mask in value for mask in self.session.recording_masks for value in inspected)):
            raise _Skip("sensitive_input")
        draft = {"schemaVersion": 3, "name": f"recorded-{len(self.cases) + 1:02d}", "request": request,
                 "targetEndpoint": self.options["endpoint"], "expect": {"status": reply.status, "fields": expected}}
        if self.node != self.plan["targets"][0]:
            draft["requestNode"] = self.node
        _scenario_inputs(draft)
        return validate_document(draft, "scenario")
