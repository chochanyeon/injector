"""Durable background operations for sandbox snapshots and cleanup."""
from hashlib import sha256
import os
import re
import subprocess
import sys
from threading import Thread
import time
import traceback
from uuid import uuid4

import psutil

from . import runtime, sandbox
from .process_identity import record_process
from .registry import RegistryError


OPERATIONS = ("snapshot", "restore", "snapshot-delete", "stop", "reset")
CLEANUP = ("stop", "reset")
PENDING = ("queued", "running")


def _directory(session, job):
    if not isinstance(job, str) or not re.fullmatch(r"[0-9a-f]{32}", job):
        raise sandbox.SandboxError("unknown_data_job", "select a data job ID from this session")
    directory = session.directory / "data-jobs" / job
    runtime._artifact_path(session.directory, directory)
    return directory


def _read(session, job, *, required=True):
    path = _directory(session, job) / "job.json"
    runtime._artifact_path(session.directory, path)
    try:
        record = sandbox._read(path)
        if record is None:
            if not required and not path.exists():
                return None
            record = sandbox._read(path)
    except ValueError:
        raise sandbox.SandboxError("unknown_data_job", "cannot decode the data job record") from None
    if (not isinstance(record, dict) or record.get("sessionId") != session.id or record.get("jobId") != job
            or record.get("operation") not in OPERATIONS or record.get("status") not in (*PENDING, "complete", "failed")
            or not isinstance(record.get("options"), dict) or type(record.get("createdAt")) not in (int, float)
            or type(record.get("attempt", 1)) is not int or record.get("attempt", 1) < 1
            or any(type(record[key]) not in (int, float) for key in ("startedAt", "finishedAt") if key in record)
            or ("result" in record and not isinstance(record["result"], dict))):
        raise sandbox.SandboxError("unknown_data_job", "data job record is missing or invalid")
    if record["status"] in PENDING:
        if "result" in record:
            raise sandbox.SandboxError("unknown_data_job", "pending data job already has a result")
    elif not isinstance(record.get("result", {}).get("status"), str):
        raise sandbox.SandboxError("unknown_data_job", "finished data job has no result")
    identity = record.get("worker")
    if identity is not None and (not isinstance(identity, dict) or type(identity.get("pid")) is not int
                                 or identity["pid"] <= 0 or type(identity.get("createdAt")) not in (int, float)):
        raise sandbox.SandboxError("unknown_data_job", "data worker identity is invalid")
    return record


def _write(session, record):
    path = _directory(session, record["jobId"]) / "job.json"
    sandbox._write(path, record)


def _view(session, record):
    state = record["status"]
    if state in PENDING and not sandbox._worker_alive(record):
        latest = _read(session, record["jobId"])
        if latest != record:
            return _view(session, latest)
        state = "interrupted"
    attempt = record.get("attempt", 1 if session.attempt == 1 else None)
    result = {**record.get("result", {"status": state}), "jobId": record["jobId"], "jobStatus": state,
              "attempt": attempt, "currentAttempt": session.attempt,
              "dataOperation": record["operation"], "createdAt": record["createdAt"],
              "diagnosticLog": str(_directory(session, record["jobId"]) / "worker.log")}
    for field in ("startedAt", "finishedAt", "progress"):
        if field in record:
            result[field] = record[field]
    if record.get("startedAt") is not None and (state in PENDING or "finishedAt" in record):
        result["elapsedMs"] = max(0, round((record.get("finishedAt", time.time()) - record["startedAt"]) * 1000))
    if state in PENDING:
        result["nextAction"] = {"tool": "sandbox_data_status", "arguments": {
            "session": session.id, "job": record["jobId"], "wait_ms": 10000}}
    elif state == "interrupted":
        cleanup = record["operation"] in CLEANUP
        result["error"] = {"code": "data_worker_exited", "message": "inspect session ownership before retrying cleanup"
                           if cleanup else "inspect snapshots and any pending restore before retrying"}
        result["nextAction"] = {"tool": "sandbox_status" if cleanup else "sandbox_snapshots",
                                "arguments": {"session": session.id}}
    elif attempt != session.attempt:
        result.pop("nextAction", None)
    return result


def status(session, job=None, wait_ms=0):
    sandbox._validate_wait(wait_ms)
    job = job or session.state.get("dataJob")
    deadline = time.monotonic() + wait_ms / 1000
    while True:
        result = _view(session, _read(session, job))
        remaining = deadline - time.monotonic()
        if result["jobStatus"] not in PENDING or remaining <= 0:
            return result
        time.sleep(min(0.2, remaining))


def active(session):
    if job := session.state.get("dataJob"):
        record = _read(session, job)
        return record["status"] in PENDING and sandbox._worker_alive(record)
    return False


def require_idle(session):
    if active(session):
        error = sandbox.SandboxError("data_operation_busy", "wait for sandbox_data_status before changing this session")
        error.data_job = session.state["dataJob"]
        error.session_id = session.id
        raise error


def require_cleanup_resolved(session):
    if session.state.get("dataJobOperation") in CLEANUP and status(session)["jobStatus"] in ("failed", "interrupted"):
        raise sandbox.SandboxError("cleanup_pending", "finish the interrupted cleanup before changing saved data or launching")


def submit(session, operation, options, *, request_id=None, wait_ms=0):
    sandbox._validate_wait(wait_ms)
    if request_id is not None and (not isinstance(request_id, str) or not request_id):
        raise sandbox.SandboxError("invalid_request_id", "provide a nonempty data operation request ID")
    job = sha256(("data:" + request_id).encode()).hexdigest()[:32] if request_id else uuid4().hex

    def match(record):
        if record["operation"] != operation or record["options"] != options:
            raise sandbox.SandboxError("request_conflict", "request ID identifies a different data operation")
        if record.get("attempt", 1) != session.attempt:
            error = sandbox.SandboxError("data_request_stale", "request ID belongs to an earlier or unknown attempt")
            error.session_id, error.data_job = session.id, job
            raise error

    if request_id and (existing := _read(session, job, required=False)):
        match(existing)
        if existing.get("worker") or existing["status"] not in PENDING:
            return status(session, job, wait_ms)
    require_idle(session)
    with runtime._lock(session.directory):
        session = sandbox._current_data_session(session)
        record = _read(session, job, required=False)
        if record is not None:
            match(record)
        else:
            require_idle(session)
            if operation not in CLEANUP:
                require_cleanup_resolved(session)
            if operation in CLEANUP and session.state["status"] in sandbox.STARTING and sandbox._worker_alive(session.state):
                raise sandbox.SandboxError("busy", "cancel startup and wait for rollback before stopping or resetting")
            if ((operation == "snapshot" and session.state["status"] != "stopped")
                    or (operation == "restore" and session.state["status"] not in ("stopped", "reset"))):
                raise sandbox.SandboxError("snapshot_requires_stop", "stop the sandbox before capturing or restoring data")
            directory = _directory(session, job)
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            record = {"sessionId": session.id, "attempt": session.attempt, "jobId": job, "operation": operation, "options": options,
                      "createdAt": time.time(), "status": "queued"}
            _write(session, record)
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            try:
                with open(directory / "worker.log", "ab", opener=sandbox._private_file) as output:
                    worker = subprocess.Popen([sys.executable, str(sandbox.ROOT / "injector.py"), "sandbox",
                                               "_data-worker", session.id, job], cwd=sandbox.ROOT,
                                              env=dict(os.environ), stdin=subprocess.PIPE, stdout=output, stderr=subprocess.STDOUT,
                                              creationflags=flags, start_new_session=os.name != "nt")
                Thread(target=worker.wait, daemon=True).start()
                with worker.stdin:
                    record["worker"] = record_process(worker.pid, "createdAt")
                    _write(session, record)
                    session.update(dataJob=job, dataJobOperation=operation)
                    worker.stdin.write(b"1")
            except (OSError, psutil.Error):
                record.update(status="failed", result={"status": "error", "error": {
                    "code": "data_worker_start", "message": "could not start data operation worker"}})
                _write(session, record)
    return status(session, job, wait_ms)


def worker(session_id, job):
    if sys.stdin.buffer.read(1) != b"1":
        return
    session = sandbox._session(session_id)
    record = _read(session, job)
    try:
        with sandbox._launch_lock(session.directory, timeout=5):
            session = sandbox._session(session_id)
            if (session.state.get("dataJob") != job or session.state.get("dataJobOperation") != record["operation"]
                    or record.get("attempt", session.attempt) != session.attempt):
                raise sandbox.SandboxError("data_job_changed", "another data operation was selected")
            record.update(status="running", startedAt=time.time())
            _write(session, record)

            def progress(event):
                record["progress"] = event
                _write(session, record)

            if record["operation"] in CLEANUP:
                result = sandbox._cleanup_locked(session, reset=record["operation"] == "reset", progress=progress)
            else:
                result = sandbox._execute_snapshot_action(session, record["operation"], progress=progress, **record["options"])
            record.update(status="failed" if result["status"] in ("error", "restore_failed", "cleanup_failed") else "complete",
                          result=result, finishedAt=time.time())
            _write(session, record)
    except (OSError, RegistryError, ValueError, psutil.Error) as error:
        record.update(status="failed", result={"status": "error", "error": sandbox._diagnostic(error, "data_operation_failed")},
                      finishedAt=time.time())
        _write(session, record)
    except Exception:
        traceback.print_exc()
        record.update(status="failed", finishedAt=time.time(), result={"status": "error", "error": {
            "code": "data_operation_exception", "message": "inspect the data worker log"}})
        _write(session, record)
