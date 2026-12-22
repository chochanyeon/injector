"""Offline snapshots of a sandbox's named volumes and managed scratch data."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time
from uuid import uuid4

from . import runtime
from .registry import RegistryError
from .strict_json import decode_json


class SnapshotError(RegistryError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _root(session):
    root = session.directory / "snapshots"
    runtime._artifact_path(session.directory, root)
    return root


def _path(session, snapshot):
    if not isinstance(snapshot, str) or not re.fullmatch(r"[0-9a-f]{32}", snapshot):
        raise SnapshotError("invalid_snapshot", "select a snapshot ID from this session")
    path = _root(session) / snapshot
    runtime._artifact_path(session.directory, path)
    return path


def _file_digest(path):
    digest = sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return {"sha256": digest.hexdigest(), "bytes": size}


def _tree_digest(root):
    if not root.is_dir():
        raise SnapshotError("snapshot_integrity", "snapshot scratch directory is missing")
    digest = sha256()
    size = 0
    def fail(error):
        raise error

    for directory, dirs, files in os.walk(root, onerror=fail):
        dirs.sort()
        files.sort()
        for name in [*dirs, *files]:
            path = Path(directory) / name
            runtime._artifact_path(root, path)
            info = path.lstat()
            if path.is_symlink() or getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1):
                raise SnapshotError("snapshot_storage", "scratch snapshots require ordinary directories and files")
            entry = [path.relative_to(root).as_posix(), stat.S_IMODE(info.st_mode)]
            if stat.S_ISREG(info.st_mode):
                value = _file_digest(path)
                entry.append(value)
                size += value["bytes"]
            elif stat.S_ISDIR(info.st_mode):
                entry.append("directory")
            else:
                raise SnapshotError("snapshot_storage", "scratch snapshots require ordinary directories and files")
            digest.update(json.dumps(entry, ensure_ascii=True).encode())
    return {"sha256": digest.hexdigest(), "bytes": size}


def _owned_labels(session, name, labels):
    project = labels.get("com.docker.compose.project") if isinstance(labels, dict) else None
    return (project in session.state["projects"] and isinstance(name, str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) and name.startswith(project + "_")
            and all(isinstance(key, str) and isinstance(value, str) for key, value in labels.items()))


def _inspect_volume(session, name):
    value, = json.loads(runtime._podman(["volume", "inspect", name]))
    labels = value.get("Labels") or {}
    if (value.get("Name") != name or value.get("Anonymous") or value.get("Driver") != "local"
            or value.get("Options") or not _owned_labels(session, name, labels)):
        raise SnapshotError("snapshot_volume_ownership", "snapshot requires a project-owned named local volume")
    if runtime._podman(["ps", "-aq", "--filter", "volume=" + name]).strip():
        raise SnapshotError("snapshot_volume_busy", f"volume {name} is still attached to a container")
    return {"name": name, "labels": labels}


def _storage(session, resources, *, restoring=False):
    allowed = ("stopped", "reset") if restoring else ("stopped",)
    if session.state["status"] not in allowed or runtime._session(session.directory) is not None:
        raise SnapshotError("snapshot_requires_stop", "stop the sandbox before capturing or restoring data")
    if session.state.get("archivedAt") is not None:
        raise SnapshotError("session_archived", "archived sessions cannot change snapshot data")
    if session.state.get("engine"):
        if runtime._podman_identity() != session.state["engine"]:
            raise SnapshotError("engine_changed", "select the original Podman connection")
        if runtime._containers("io.injector.session=" + session.id):
            raise SnapshotError("snapshot_requires_stop", "remove remaining session containers before capturing data")
        return [_inspect_volume(session, name) for name in sorted(set(resources(session)["volumes"]))]
    return []


def _load(session, snapshot):
    path = _path(session, snapshot)
    manifest = path / "snapshot.json"
    runtime._artifact_path(session.directory, manifest)
    try:
        result = decode_json(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SnapshotError("invalid_snapshot", "snapshot manifest is missing or invalid") from error
    if (not isinstance(result, dict) or result.get("schemaVersion") != 1 or result.get("sessionId") != session.id
            or result.get("snapshotId") != snapshot or result.get("engine") != session.state.get("engine")
            or not isinstance(result.get("volumes"), list) or "scratch" not in result
            or type(result.get("createdAt")) not in (int, float) or type(result.get("attempt")) is not int
            or result["scratch"] is not None and not _valid_digest(result["scratch"])):
        raise SnapshotError("invalid_snapshot", "snapshot identity or storage contract changed")
    names = set()
    for volume in result["volumes"]:
        if (not isinstance(volume, dict) or not _owned_labels(session, volume.get("name"), volume.get("labels"))
                or volume["name"] in names or not _valid_digest(volume)):
            raise SnapshotError("invalid_snapshot", "snapshot volume ownership is invalid")
        names.add(volume["name"])
    return path, result


def _valid_digest(value):
    return (isinstance(value, dict) and isinstance(value.get("sha256"), str)
            and bool(re.fullmatch(r"[0-9a-f]{64}", value["sha256"]))
            and type(value.get("bytes")) is int and value["bytes"] >= 0)


def _summary(manifest):
    return {"snapshotId": manifest["snapshotId"], "createdAt": manifest["createdAt"],
            "attempt": manifest["attempt"], "name": manifest.get("name"),
            "volumes": [volume["name"] for volume in manifest["volumes"]],
            "scratch": manifest["scratch"] is not None,
            "bytes": sum(volume["bytes"] for volume in manifest["volumes"]) + (manifest["scratch"] or {}).get("bytes", 0)}


def _capture(session, volumes, name=None):
    root = _root(session)
    root.mkdir(mode=0o700, exist_ok=True)
    snapshot = uuid4().hex
    stage = root / (".creating-" + snapshot)
    stage.mkdir(mode=0o700)
    manifest = {"schemaVersion": 1, "sessionId": session.id, "snapshotId": snapshot, "name": name,
                "createdAt": time.time(), "attempt": session.attempt, "engine": session.state.get("engine"),
                "volumes": [], "scratch": None}
    try:
        for index, volume in enumerate(volumes):
            archive = stage / f"volume-{index}.tar"
            runtime._podman(["volume", "export", "--output", str(archive), volume["name"]], timeout=1200)
            archive.chmod(0o600)
            manifest["volumes"].append({**volume, **_file_digest(archive)})
        scratch = session.directory / "data"
        runtime._artifact_path(session.directory, scratch)
        if scratch.exists():
            before = _tree_digest(scratch)
            shutil.copytree(scratch, stage / "scratch")
            manifest["scratch"] = _tree_digest(stage / "scratch")
            if before != manifest["scratch"]:
                raise SnapshotError("snapshot_storage", "scratch changed during capture")
        (stage / "snapshot.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        stage.rename(_path(session, snapshot))
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return manifest


def snapshots(session):
    result = {"status": "ok", "snapshots": [], "pendingRestore": session.state.get("restorePending")}
    for path in _root(session).glob("*"):
        if not re.fullmatch(r"[0-9a-f]{32}", path.name):
            continue
        try:
            _, manifest = _load(session, path.name)
            result["snapshots"].append(_summary(manifest))
        except (RegistryError, OSError, KeyError, TypeError, ValueError):
            result.setdefault("issues", []).append({"code": "invalid_snapshot", "snapshotId": path.name})
    result["snapshots"].sort(key=lambda value: value["createdAt"], reverse=True)
    return result


def capture(session, resources, name=None):
    if session.state.get("restorePending"):
        raise SnapshotError("restore_pending", "finish the pending restore before capturing another snapshot")
    if name is not None and (not isinstance(name, str) or not 1 <= len(name) <= 128):
        raise SnapshotError("invalid_snapshot", "snapshot names must contain 1–128 characters")
    return {"status": "captured", **_summary(_capture(session, _storage(session, resources), name))}


def restore(session, resources, snapshot, *, confirm=False):
    current = _storage(session, resources, restoring=True)
    path, manifest = _load(session, snapshot)
    pending = session.state.get("restorePending")
    if pending and snapshot not in (pending["snapshotId"], pending["backupSnapshot"]):
        raise SnapshotError("restore_pending", "finish the pending restore or restore its recovery snapshot")
    targets = manifest["volumes"]
    current_names = {volume["name"] for volume in current}
    target_names = {volume["name"] for volume in targets}
    if target_names:
        all_names = set(runtime._podman(["volume", "ls", "-q"]).splitlines())
        if (target_names & all_names) - current_names:
            raise SnapshotError("snapshot_volume_ownership", "a snapshot volume name is occupied by an unowned volume")
    preview = {"snapshotId": snapshot, "volumesToReplace": sorted(current_names | target_names),
               "volumesToRemove": sorted(current_names - target_names), "scratch": str(session.directory / "data"),
               "pendingRestore": pending}
    if not confirm:
        return {"status": "preview", **preview}
    # Validate every artifact before creating a recovery snapshot or changing storage.
    for index, volume in enumerate(targets):
        archive = path / f"volume-{index}.tar"
        runtime._artifact_path(session.directory, archive)
        if not archive.is_file() or _file_digest(archive) != {key: volume.get(key) for key in ("sha256", "bytes")}:
            raise SnapshotError("snapshot_integrity", "snapshot volume archive checksum changed")
    if manifest["scratch"] is not None:
        runtime._artifact_path(session.directory, path / "scratch")
        if _tree_digest(path / "scratch") != manifest["scratch"]:
            raise SnapshotError("snapshot_integrity", "snapshot scratch checksum changed")
    if not pending:
        backup = _capture(session, current, "Before restore")
        pending = {"snapshotId": snapshot, "backupSnapshot": backup["snapshotId"]}
        session.update(restorePending=pending)
    try:
        for volume in current:
            _inspect_volume(session, volume["name"])
            runtime._podman(["volume", "rm", volume["name"]])
        for index, volume in enumerate(targets):
            labels = [argument for key, value in sorted(volume["labels"].items()) for argument in ("--label", f"{key}={value}")]
            runtime._podman(["volume", "create", *labels, volume["name"]])
            _inspect_volume(session, volume["name"])
            runtime._podman(["volume", "import", volume["name"], str(path / f"volume-{index}.tar")], timeout=1200)
        scratch = session.directory / "data"
        runtime._artifact_path(session.directory, scratch)
        if scratch.exists():
            shutil.rmtree(scratch)
        if manifest["scratch"] is not None:
            shutil.copytree(path / "scratch", scratch)
            if _tree_digest(scratch) != manifest["scratch"]:
                raise SnapshotError("snapshot_integrity", "restored scratch checksum differs")
    except (OSError, RegistryError) as error:
        return {"status": "restore_failed", "error": {"code": "restore_pending", "message": str(error)},
                **preview, "pendingRestore": pending}
    session.state.pop("restorePending", None)
    session.update(status="stopped", restoredSnapshot=snapshot)
    return {"status": "restored", **preview, "pendingRestore": None, "backupSnapshot": pending["backupSnapshot"]}


def delete(session, snapshot, *, confirm=False):
    path, manifest = _load(session, snapshot)
    pending = session.state.get("restorePending") or {}
    if snapshot in pending.values():
        raise SnapshotError("restore_pending", "finish the pending restore before deleting its snapshots")
    summary = _summary(manifest)
    if confirm:
        shutil.rmtree(path)
    return {"status": "deleted" if confirm else "preview", **summary}
