"""Materialize Git snapshots and fingerprint candidate inputs."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess

from .change_budget import PreflightError, RunBudgetExceeded, VerificationError, _remaining_budget
from .change_scope import in_checkout_scope


MIN_SPARSE_GIT = (2, 35, 0)


def git(project, *args):
    timeout = min(120, _remaining_budget())
    try:
        proc = subprocess.run(["git", "-C", str(project), *map(str, args)], capture_output=True, timeout=timeout,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        if timeout < 120:
            raise RunBudgetExceeded from None
        raise
    if proc.returncode:
        raise VerificationError(proc.stderr.decode(errors="replace").strip() or f"Git failed: {args[0]}")
    return proc.stdout


def _sparse_git(project):
    executable = shutil.which("git")
    version = git(project, "--version").decode(errors="replace").strip()
    match = re.match(r"git version (\d+)\.(\d+)\.(\d+)(?=$|[. -])", version)
    minimum = ".".join(map(str, MIN_SPARSE_GIT))
    if match is None or tuple(map(int, match.groups())) < MIN_SPARSE_GIT:
        raise PreflightError(
            "sparse_git_unsupported",
            f"Sparse checkout requires Git {minimum} or newer. PATH selects {executable} ({version}). "
            "Put a supported Git first on PATH in the shell or broker that runs verification.",
            executable=executable, version=version, minimumVersion=minimum,
        )
    return {"executable": executable, "version": version}


def _relative(value):
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise VerificationError("Use checkout-relative paths with forward slashes")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or ".git" in value.lower().split("/"):
        raise VerificationError(f"Path must stay inside the checkout: {value}")
    return path


def _inside(root, name):
    path = root / _relative(name)
    if not path.resolve().is_relative_to(root):
        raise VerificationError(f"Path leaves the checkout: {name}")
    return path


def _git_toplevel(project):
    return Path(os.fsdecode(git(project, "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve()


def _checkout_root(project):
    project = project.resolve(strict=True)
    root = _git_toplevel(project)
    if root != project:
        raise VerificationError(f"'{project}' is a subdirectory of the Git checkout '{root}'. Use --project \"{root}\". "
                                "For Gradle policy discovery, use verify-change init with the service directory "
                                "or pass --build-root relative to the Git checkout.")
    return project


def _paths(output):
    return {os.fsdecode(name) for name in output.split(b"\0") if name}


def _changed_paths(project, head):
    return _paths(git(project, "diff", "--no-renames", "--ignore-submodules=all", "--name-only", "-z", head)) | _paths(
        git(project, "ls-files", "--others", "--exclude-standard", "-z", "--", ".",
            ":(exclude,glob)**/.local/injector/**"))


def _impact_paths(project, base, head, working_paths):
    if not base or base == head:
        return set(working_paths)
    return set(working_paths) | _paths(git(project, "diff", "--no-renames", "--name-only", "-z", base, head))


def _file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot(plan, destination=None, *, save_all=False):
    project = Path(plan["project"])
    head = plan["head"]
    if git(project, "ls-files", "-u"):
        raise VerificationError("Resolve Git index conflicts before verification")
    _check_gitlink_index(project, head)
    changed = _changed_paths(project, head)
    scopes = [check.get("sparseCheckout") for check in plan["checks"]]
    if destination is not None:
        destination.mkdir()
    digest = hashlib.sha256(head.encode())
    for name in sorted(changed):
        _remaining_budget()
        source = _inside(project, name)
        if source.is_symlink() or (source.exists() and not source.is_file()):
            raise VerificationError(f"Snapshot requires an ordinary file: {name}")
        digest.update(os.fsencode(name) + b"\0")
        if source.is_file():
            target = source
            if destination is not None and (save_all or any(in_checkout_scope(name, scope) for scope in scopes)):
                target = destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            executable = bool(target.stat().st_mode & 0o111)
            digest.update(bytes([executable]) + bytes.fromhex(_file_hash(target)))
        else:
            digest.update(b"deleted\0")
    return sorted(changed), digest.hexdigest()


def _gitlinks(project, revision):
    entries = git(project, "ls-tree", "-rdz", "--full-tree", revision).split(b"\0")
    return {os.fsdecode(entry.split(b"\t", 1)[1]) for entry in entries if entry.startswith(b"160000 ")}


def _check_gitlink_index(project, revision):
    # The working tree can legitimately lack a directory for an unchanged Git link.
    # Check staged modes separately from the ordinary-file overlay.
    fields = git(project, "diff", "--cached", "--raw", "-z", "--no-renames",
                 "--ignore-submodules=none", revision).split(b"\0")
    for metadata, name in zip(fields[::2], fields[1::2]):
        if b"160000" in metadata[1:].split(b" ", 2)[:2]:
            path = os.fsdecode(name)
            raise PreflightError("changed_gitlink", f"Git link has staged changes in the candidate: {path}", path=path)


def _review_gitlinks(check, revision, links):
    directories = check.get("sparseCheckout")
    unreviewed = {name for name in links.difference(check.get("excludeGitlinks", ()))
                  if in_checkout_scope(name, directories, directory=True)}
    if unreviewed:
        path = min(unreviewed)
        raise PreflightError(
            "unreviewed_gitlink", f"{check['id']}: Git link '{path}' at {revision} has no contents in a verification snapshot. "
            "Review the check's inputs and add its exact path to excludeGitlinks if unrelated.",
            check=check["id"], path=path, revision=revision, paths=sorted(unreviewed),
        )


def _checkout_runner(project):
    objects = git(project, "rev-parse", "--path-format=absolute", "--git-path", "objects").rstrip(b"\r\n")
    gitlinks = {}

    def checkout(revision, path, overlay=None, changes=(), *, check):
        if revision not in gitlinks:
            gitlinks[revision] = _gitlinks(project, revision)
        links = gitlinks[revision]
        _review_gitlinks(check, revision, links)
        _checkout(objects, revision, path, overlay, changes, links, check.get("sparseCheckout"))

    return checkout


def _checkout(objects, revision, path, overlay, changes, links, directories):
    path.mkdir()
    git(path, "init", "--quiet")
    (path / ".git/objects/info/alternates").write_bytes(objects + b"\n")
    if directories:
        git(path, "sparse-checkout", "set", "--cone", "--", *directories)
        if not all(git(path, "config", "--type=bool", "--default=false", "--get", key).strip() == b"true"
                   for key in ("core.sparseCheckout", "core.sparseCheckoutCone")):
            raise PreflightError("sparse_cone_inactive", "Git did not enable cone mode for the verification snapshot")
    git(path, "-c", "advice.detachedHead=false", "checkout", "--no-recurse-submodules", "--detach", revision)
    if directories:
        for entry in git(path, "ls-tree", "-z", "--full-tree", revision).split(b"\0"):
            if entry.startswith((b"100", b"120000 ")):
                name = os.fsdecode(entry.split(b"\t", 1)[1])
                root_file = path / name
                if not (root_file.is_file() or root_file.is_symlink()):
                    raise PreflightError("sparse_root_file_missing", f"Sparse checkout omitted tracked root file '{name}'",
                                         path=name, revision=revision)
    for name in links:
        directory = _inside(path, name)
        if directory.exists():
            directory.rmdir()
    added = []
    for name in changes:
        if not in_checkout_scope(name, directories):
            continue
        if (overlay / name).is_file():
            added.append(name)
        else:
            _inside(path, name).unlink(missing_ok=True)
    for name in added:
        _copy_file(overlay, path, name)
    if directories and overlay is not None:
        if name := next((name for name in directories if not _inside(path, name).is_dir()), None):
            raise PreflightError("sparse_directory_missing", f"Sparse checkout directory is absent after applying edits: {name}",
                                 path=name)


def _copy_file(source, destination, name):
    target = _inside(destination, name)
    original = _inside(source, name)
    if original.is_symlink() or target.is_symlink() or not original.is_file():
        raise VerificationError(f"Expected an ordinary file: {name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(original, target)
