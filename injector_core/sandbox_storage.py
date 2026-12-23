"""Scoped disk usage and explicit retention of sandbox node logs."""
from hashlib import sha256
import json
import os
import re
import shutil
import stat

from . import runtime, sandbox
from .sandbox_logs import CAPTURE_ISSUES


_LOG_FILE = re.compile(r"log-[a-z][a-z0-9-]*\.(?:sqlite(?:-wal|-shm)?|txt|" + "|".join(CAPTURE_ISSUES) + r")")
_CATEGORIES = ("nodeLogs", "snapshots", "scratch", "restoreStaging", "verification", "dataJobs", "evidence")


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)


def _category(parts):
    top = parts[0]
    if len(parts) == 1 and _LOG_FILE.fullmatch(top):
        return "nodeLogs"
    mappings = {"snapshots": "snapshots", "data": "scratch", "restore-work": "restoreStaging",
                "verifications": "verification", "data-jobs": "dataJobs"}
    if top.startswith("attempt-") and len(parts) > 1 and parts[1] == "verifications":
        return "verification"
    return mappings.get(top, "evidence")


def _scan(directory):
    totals = dict.fromkeys(_CATEGORIES, 0)
    files = skipped = errors = 0
    pending = [(directory, ())]
    while pending:
        path, parts = pending.pop()
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    relative = (*parts, entry.name)
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        errors += 1
                        continue
                    if _linked(info):
                        skipped += 1
                    elif stat.S_ISDIR(info.st_mode):
                        pending.append((entry.path, relative))
                    elif stat.S_ISREG(info.st_mode):
                        totals[_category(relative)] += info.st_size
                        files += 1
                    else:
                        skipped += 1
        except OSError:
            errors += 1
    return {"bytes": sum(totals.values()), "categories": totals, "fileCount": files,
            "skippedLinksOrSpecialFiles": skipped, "scanErrors": errors}


def storage(*, registry=None, project=None, scope=None, session_id=None, limit=20):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise sandbox.SandboxError("invalid_storage_limit", "select a storage result limit from 1 to 100")
    filters = sandbox._inventory_filters(registry, project, scope)
    issues = []
    totals = dict.fromkeys(_CATEGORIES, 0)
    records = []
    for session in sandbox._inventory_sessions(filters, session_id, issues=issues):
        measured = _scan(session.directory)
        for category, size in measured["categories"].items():
            totals[category] += size
        records.append({"sessionId": session.id, "recordedStatus": session.state["status"],
                        "target": session.state["input"].get("target"), **measured})
    records.sort(key=lambda record: (-record["bytes"], record["sessionId"]))
    directory = sandbox.ROOT / ".local" / "sandboxes"
    runtime._artifact_path(sandbox.ROOT, directory)
    disk = shutil.disk_usage(directory if directory.exists() else sandbox.ROOT)
    return {"status": "ok", "measurement": "logical-local-file-bytes", "bytes": sum(totals.values()),
            "categories": totals, "sessionCount": len(records), "sessions": records[:limit],
            "truncated": max(0, len(records) - limit), "diskFreeBytes": disk.free, "diskCapacityBytes": disk.total,
            "partial": bool(issues or any(record["scanErrors"] or record["skippedLinksOrSpecialFiles"] for record in records)),
            "issues": issues[:20], "issueCount": len(issues)}


def _log_files(session):
    files = []
    for path in session.directory.iterdir():
        if not _LOG_FILE.fullmatch(path.name):
            continue
        runtime._artifact_path(session.directory, path)
        info = path.lstat()
        if _linked(info) or not stat.S_ISREG(info.st_mode):
            raise sandbox.SandboxError("log_artifact_invalid", "node log artifacts must be ordinary files")
        files.append({"name": path.name, "bytes": info.st_size, "modifiedNs": info.st_mtime_ns})
    return sorted(files, key=lambda file: file["name"])


def prune_logs(session, *, confirm=False, token=None):
    sandbox._require_idle_data(session)
    with runtime._lock(session.directory):
        session = sandbox._session(session.id)
        sandbox._require_idle_data(session)
        if (session.state["status"] not in ("stopped", "reset") or runtime._session(session.directory) is not None
                or sandbox._worker_alive(session.state)):
            raise sandbox.SandboxError("log_prune_requires_stop", "stop the session and wait for its worker to exit")
        files = _log_files(session)
        epoch = session.state.get("logEpoch", 0)
        digest = sha256(json.dumps([session.id, session.attempt, epoch, files], sort_keys=True).encode()).hexdigest()
        preview = {"status": "preview", "scope": "node-logs", "sessionId": session.id, "previewToken": digest,
                   "fileCount": len(files), "bytes": sum(file["bytes"] for file in files), "files": files[:100],
                   "truncated": max(0, len(files) - 100)}
        if not confirm:
            return preview
        if token != digest:
            raise sandbox.SandboxError("log_prune_preview_changed", "preview the current log files before confirming deletion")
        if files:
            # Invalidate all issued cursors before removing even one database.
            session.update(logEpoch=epoch + 1)
        errors = []
        removed = 0
        for file in files:
            path = session.directory / file["name"]
            try:
                runtime._artifact_path(session.directory, path)
                path.unlink()
                removed += file["bytes"]
            except (OSError, runtime.RegistryError) as error:
                errors.append({"file": file["name"], "message": str(error)})
        return {"status": "cleanup_failed" if errors else "pruned", "scope": "node-logs", "sessionId": session.id,
                "removedBytes": removed, "removedFiles": len(files) - len(errors),
                "logEpoch": session.state.get("logEpoch", 0), "errors": errors}
