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
from .state_io import file_digest as _file_digest
from .strict_json import decode_json


class SnapshotError(RegistryError):
    def __init__(self, code, message, *, volumes=None):
        super().__init__(message)
        self.code = code
        self.volumes = volumes


def _mount_destination(mount):
    if isinstance(mount, dict):
        return mount.get("target"), mount.get("type") == "volume" and not mount.get("source")
    parts = mount.rsplit(":", 2)
    if len(parts) > 1 and re.fullmatch(r"(?:ro|rw|z|Z|nocopy)(?:,(?:ro|rw|z|Z|nocopy))*", parts[-1]):
        parts.pop()
    return parts[-1], len(parts) == 1


def check_compose(prepared, configs):
    """Check explicit and image-declared mounts without pulling or building."""
    results, images = {}, {}
    for node, variant, _, _, working, environment in prepared:
        if node not in configs:
            continue
        service = configs[node]["service"]
        mounts = dict(_mount_destination(mount) for mount in service.get("volumes") or ())
        tmpfs = service.get("tmpfs") or ()
        if isinstance(tmpfs, str):
            tmpfs = [tmpfs]
        covered = set(mounts) | {item.split(":", 1)[0] for item in tmpfs}
        issues = [{"code": "compose_anonymous_volume", "destination": path}
                  for path, anonymous in mounts.items() if path and anonymous]
        image = service.get("image")
        unknown = True
        if image and not service.get("build"):
            key = (image, tuple(environment.get(name) for name in runtime._podman_connection_keys))
            if key not in images:
                try:
                    value, = json.loads(runtime._podman(["image", "inspect", "--", image],
                                                       env=environment, cwd=working, timeout=8))
                    metadata = value.get("Config") if isinstance(value, dict) else None
                    if not isinstance(metadata, dict):
                        raise ValueError("image configuration unavailable")
                    volumes = metadata.get("Volumes")
                    if volumes is not None and (not isinstance(volumes, dict)
                                                or any(not path.startswith("/") for path in volumes)):
                        raise ValueError("invalid image volume declaration")
                    images[key] = set(volumes or {})
                except (OSError, ValueError, TypeError):
                    images[key] = None
            if images[key] is not None:
                unknown = False
                issues.extend({"code": "image_anonymous_volume", "destination": path}
                              for path in sorted(images[key] - covered))
        if unknown:
            issues.append({"code": "snapshot_image_unverified"})
        results[node] = {"status": "unsupported" if any("destination" in issue for issue in issues)
                         else "unknown" if unknown else "supported",
                         "service": variant["execution"]["service"], "issues": issues}
    return results


def _volume_details(session, names):
    mounts = session.state.get("volumeMounts", {})
    return [{"name": name, "mounts": mounts.get(name, [])} for name in sorted(names)]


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
        raise SnapshotError("snapshot_volume_ownership", "snapshot requires a project-owned named local volume",
                            volumes=_volume_details(session, [name]))
    if runtime._podman(["ps", "-aq", "--filter", "volume=" + name]).strip():
        raise SnapshotError("snapshot_volume_busy", f"volume {name} is still attached to a container")
    return {"name": name, "labels": labels}


def _volume_helper(session, volumes, command, *, writable=False):
    image = os.environ.get("INJECTOR_SNAPSHOT_HELPER_IMAGE", "docker.io/library/busybox:1.37.0")
    if not image or image.startswith("-") or any(character.isspace() for character in image):
        raise SnapshotError("snapshot_helper_failed", "select a valid Podman snapshot helper image")
    args = ["run", "--rm", "--network", "none", "--read-only", "--user", "0:0", "--pull=missing",
            "--label", "io.injector.session=" + session.id, "--label", "io.injector.node=snapshot-helper"]
    for index, volume in enumerate(volumes):
        args.extend(["--volume", f"{volume['name']}:/volumes/{index}" + ("" if writable else ":ro")])
    try:
        return runtime._podman([*args, "--entrypoint", "sh", image, *command], timeout=180)
    except RegistryError as error:
        raise SnapshotError("snapshot_helper_failed", f"Podman volume metadata helper failed: {error}") from error


def _volume_roots(session, volumes):
    if not volumes:
        return {}
    paths = [f"/volumes/{index}" for index in range(len(volumes))]
    output = _volume_helper(session, volumes,
                            ["-c", 'for path in "$@"; do stat -c "%u:%g:%a" "$path" || exit; done', "snapshot", *paths])
    lines = output.splitlines()
    if len(lines) != len(volumes):
        raise SnapshotError("snapshot_helper_failed", "volume metadata helper returned incomplete root permissions")
    result = {}
    for volume, line in zip(volumes, lines):
        match = re.fullmatch(r"([0-9]+):([0-9]+):([0-7]{1,4})", line)
        if not match:
            raise SnapshotError("snapshot_helper_failed", "volume metadata helper returned invalid root permissions")
        result[volume["name"]] = {"uid": int(match[1]), "gid": int(match[2]), "mode": int(match[3], 8)}
    return result


def _restore_volume_roots(session, volumes):
    volumes = [volume for volume in volumes if volume.get("root") is not None]
    if not volumes:
        return
    arguments = []
    for index, volume in enumerate(volumes):
        root = volume["root"]
        arguments.extend([f"/volumes/{index}", str(root["uid"]), str(root["gid"]), f"{root['mode']:03o}"])
    script = 'while [ "$#" -gt 0 ]; do chown "$2:$3" "$1" && chmod "$4" "$1" || exit; shift 4; done'
    _volume_helper(session, volumes, ["-c", script, "snapshot", *arguments], writable=True)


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
        owned, rejected = [], []
        for name in sorted(set(resources(session, kinds=("volumes",))["volumes"])):
            try:
                owned.append(_inspect_volume(session, name))
            except SnapshotError as error:
                if error.code != "snapshot_volume_ownership":
                    raise
                rejected.extend(error.volumes)
        if rejected:
            raise SnapshotError("snapshot_volume_ownership", "snapshot requires project-owned named local volumes",
                                volumes=rejected)
        return owned
    return []


def _load(session, snapshot):
    path = _path(session, snapshot)
    manifest = path / "snapshot.json"
    runtime._artifact_path(session.directory, manifest)
    try:
        result = decode_json(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SnapshotError("invalid_snapshot", "snapshot manifest is missing or invalid") from error
    if (not isinstance(result, dict) or result.get("schemaVersion") not in (1, 2) or result.get("sessionId") != session.id
            or result.get("snapshotId") != snapshot or result.get("engine") != session.state.get("engine")
            or not isinstance(result.get("volumes"), list) or "scratch" not in result
            or type(result.get("createdAt")) not in (int, float) or type(result.get("attempt")) is not int
            or result["scratch"] is not None and not _valid_digest(result["scratch"])):
        raise SnapshotError("invalid_snapshot", "snapshot identity or storage contract changed")
    names = set()
    for volume in result["volumes"]:
        if (not isinstance(volume, dict) or not _owned_labels(session, volume.get("name"), volume.get("labels"))
                or volume["name"] in names or not _valid_digest(volume)
                or result["schemaVersion"] == 2 and not _valid_root(volume.get("root"))):
            raise SnapshotError("invalid_snapshot", "snapshot volume ownership is invalid")
        names.add(volume["name"])
    return path, result


def _valid_digest(value):
    return (isinstance(value, dict) and isinstance(value.get("sha256"), str)
            and bool(re.fullmatch(r"[0-9a-f]{64}", value["sha256"]))
            and type(value.get("bytes")) is int and value["bytes"] >= 0)


def _valid_root(value):
    return (isinstance(value, dict) and set(value) == {"uid", "gid", "mode"}
            and all(type(value[key]) is int and 0 <= value[key] <= 4294967295 for key in ("uid", "gid"))
            and type(value["mode"]) is int and 0 <= value["mode"] <= 0o7777)


def _summary(manifest):
    return {"snapshotId": manifest["snapshotId"], "createdAt": manifest["createdAt"],
            "attempt": manifest["attempt"], "name": manifest.get("name"),
            "volumes": [volume["name"] for volume in manifest["volumes"]],
            "rootMetadataComplete": all(_valid_root(volume.get("root")) for volume in manifest["volumes"]),
            "scratch": manifest["scratch"] is not None,
            "bytes": sum(volume["bytes"] for volume in manifest["volumes"]) + (manifest["scratch"] or {}).get("bytes", 0)}


def _capture(session, volumes, name=None, *, progress=lambda event: None):
    root = _root(session)
    root.mkdir(mode=0o700, exist_ok=True)
    snapshot = uuid4().hex
    stage = root / (".creating-" + snapshot)
    stage.mkdir(mode=0o700)
    manifest = {"schemaVersion": 2, "sessionId": session.id, "snapshotId": snapshot, "name": name,
                "createdAt": time.time(), "attempt": session.attempt, "engine": session.state.get("engine"),
                "volumes": [], "scratch": None}
    try:
        if volumes:
            progress({"phase": "inspect-volume-roots"})
        roots = _volume_roots(session, volumes)
        for index, volume in enumerate(volumes):
            progress({"phase": "export-volume", "volume": volume["name"], "index": index + 1, "total": len(volumes)})
            archive = stage / f"volume-{index}.tar"
            runtime._podman(["volume", "export", "--output", str(archive), volume["name"]], timeout=1200)
            archive.chmod(0o600)
            manifest["volumes"].append({**volume, "root": roots[volume["name"]], **_file_digest(archive)})
        scratch = session.directory / "data"
        runtime._artifact_path(session.directory, scratch)
        if scratch.exists():
            progress({"phase": "capture-scratch"})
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
    result = {"status": "ok", "snapshots": [], "incompleteCaptures": [], "pendingRestore": session.state.get("restorePending")}
    for path in _root(session).glob("*"):
        if re.fullmatch(r"\.creating-[0-9a-f]{32}", path.name):
            result["incompleteCaptures"].append(path.name.removeprefix(".creating-"))
            continue
        if not re.fullmatch(r"[0-9a-f]{32}", path.name):
            continue
        try:
            _, manifest = _load(session, path.name)
            result["snapshots"].append(_summary(manifest))
        except (RegistryError, OSError, KeyError, TypeError, ValueError):
            result.setdefault("issues", []).append({"code": "invalid_snapshot", "snapshotId": path.name})
    result["snapshots"].sort(key=lambda value: value["createdAt"], reverse=True)
    result["incompleteCaptures"].sort()
    if (work := restore_workspace(session)).exists():
        result["restoreStaging"] = str(work)
    return result


def capture(session, resources, name=None, *, progress=lambda event: None):
    if session.state.get("restorePending"):
        raise SnapshotError("restore_pending", "finish the pending restore before capturing another snapshot")
    if name is not None and (not isinstance(name, str) or not 1 <= len(name) <= 128):
        raise SnapshotError("invalid_snapshot", "snapshot names must contain 1–128 characters")
    return {"status": "captured", **_summary(_capture(session, _storage(session, resources), name, progress=progress))}


def restore_workspace(session):
    work = session.directory / "restore-work"
    runtime._artifact_path(session.directory, work)
    return work


def _stage_scratch(session, path, manifest, progress):
    work = restore_workspace(session)
    stage = work / uuid4().hex
    try:
        work.mkdir(mode=0o700, exist_ok=True)
        stage.mkdir(mode=0o700)
        if manifest["scratch"] is not None:
            progress({"phase": "stage-scratch"})
            shutil.copytree(path / "scratch", stage / "staged")
            if _tree_digest(stage / "staged") != manifest["scratch"]:
                raise SnapshotError("snapshot_integrity", "staged scratch checksum differs")
    except (OSError, RegistryError) as error:
        shutil.rmtree(stage, ignore_errors=True)
        raise SnapshotError("snapshot_staging_failed", f"could not stage scratch data: {error}") from error
    return stage


def _install_scratch(session, stage, manifest):
    scratch = session.directory / "data"
    runtime._artifact_path(session.directory, scratch)
    previous = stage / "previous"
    if scratch.exists():
        scratch.rename(previous)
    try:
        if manifest["scratch"] is not None:
            (stage / "staged").rename(scratch)
    except OSError:
        if previous.exists() and not scratch.exists():
            previous.rename(scratch)
        raise


def restore(session, resources, snapshot, *, confirm=False, progress=lambda event: None):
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
        if collisions := (target_names & all_names) - current_names:
            raise SnapshotError("snapshot_volume_ownership", "a snapshot volume name is occupied by an unowned volume",
                                volumes=_volume_details(session, collisions))
    preview = {"snapshotId": snapshot, "volumesToReplace": sorted(current_names | target_names),
               "volumesToRemove": sorted(current_names - target_names), "scratch": str(session.directory / "data"),
               "pendingRestore": pending,
               "legacyRootMetadataMissing": [volume["name"] for volume in targets if not _valid_root(volume.get("root"))]}
    if not confirm:
        return {"status": "preview", **preview}
    # Validate every artifact before creating a recovery snapshot or changing storage.
    progress({"phase": "validate-snapshot"})
    for index, volume in enumerate(targets):
        archive = path / f"volume-{index}.tar"
        runtime._artifact_path(session.directory, archive)
        if not archive.is_file() or _file_digest(archive) != {key: volume.get(key) for key in ("sha256", "bytes")}:
            raise SnapshotError("snapshot_integrity", "snapshot volume archive checksum changed")
    if manifest["scratch"] is not None:
        runtime._artifact_path(session.directory, path / "scratch")
        if _tree_digest(path / "scratch") != manifest["scratch"]:
            raise SnapshotError("snapshot_integrity", "snapshot scratch checksum changed")
    if targets and not current and any(_valid_root(volume.get("root")) for volume in targets):
        progress({"phase": "check-volume-helper"})
        _volume_helper(session, [], ["-c", "command -v stat && command -v chown && command -v chmod"])
    stage = _stage_scratch(session, path, manifest, progress)
    try:
        backup = None
        if not pending:
            backup = _capture(session, current, "Before restore", progress=lambda event: progress({**event, "step": "backup"}))
            pending = {"snapshotId": snapshot, "backupSnapshot": backup["snapshotId"]}
            session.update(restorePending=pending)
        elif preview["legacyRootMetadataMissing"]:
            try:
                _, backup = _load(session, pending["backupSnapshot"])
            except SnapshotError:
                # A valid target must remain usable even if its fallback metadata is lost.
                backup = None
        backup_roots = {volume["name"]: volume["root"] for volume in (backup or {}).get("volumes", [])
                        if _valid_root(volume.get("root"))}
    except (OSError, RegistryError, ValueError):
        shutil.rmtree(stage, ignore_errors=True)
        raise
    try:
        for volume in current:
            progress({"phase": "remove-volume", "volume": volume["name"]})
            _inspect_volume(session, volume["name"])
            runtime._podman(["volume", "rm", volume["name"]])
        for index, volume in enumerate(targets):
            progress({"phase": "import-volume", "volume": volume["name"], "index": index + 1, "total": len(targets)})
            labels = [argument for key, value in sorted(volume["labels"].items()) for argument in ("--label", f"{key}={value}")]
            runtime._podman(["volume", "create", *labels, volume["name"]])
            _inspect_volume(session, volume["name"])
            runtime._podman(["volume", "import", volume["name"], str(path / f"volume-{index}.tar")], timeout=1200)
        if targets:
            progress({"phase": "restore-volume-roots"})
            _restore_volume_roots(session, [{**volume, "root": volume["root"] if _valid_root(volume.get("root"))
                                             else backup_roots.get(volume["name"])} for volume in targets])
        progress({"phase": "restore-scratch"})
        _install_scratch(session, stage, manifest)
        shutil.rmtree(restore_workspace(session))
    except (OSError, RegistryError, ValueError) as error:
        if not (stage / "previous").exists():
            shutil.rmtree(stage, ignore_errors=True)
        return {"status": "restore_failed", "error": {"code": "restore_pending", "message": str(error)},
                **preview, "pendingRestore": pending}
    session.state.pop("restorePending", None)
    session.update(status="stopped", restoredSnapshot=snapshot)
    return {"status": "restored", **preview, "pendingRestore": None, "backupSnapshot": pending["backupSnapshot"]}


def delete(session, snapshot, *, confirm=False, progress=lambda event: None):
    pending = session.state.get("restorePending") or {}
    if snapshot in pending.values():
        raise SnapshotError("restore_pending", "finish the pending restore before deleting its snapshots")
    path = _path(session, snapshot)
    stage = _root(session) / (".creating-" + snapshot)
    runtime._artifact_path(session.directory, stage)
    if not path.exists() and stage.is_dir():
        if confirm:
            progress({"phase": "delete-incomplete-capture"})
            shutil.rmtree(stage)
        return {"status": "deleted" if confirm else "preview", "snapshotId": snapshot, "incomplete": True}
    path, manifest = _load(session, snapshot)
    summary = _summary(manifest)
    if confirm:
        progress({"phase": "delete-snapshot"})
        shutil.rmtree(path)
    return {"status": "deleted" if confirm else "preview", **summary}
