"""Index verification runs by checkout and policy while retaining their original paths."""
import hashlib
import json
import re


def _scope(storage, project, policy):
    identity = json.dumps([str(project), str(policy)]).encode()
    return storage / ".by-scope" / hashlib.sha256(identity).hexdigest()


def index_run(run, project, policy):
    directory = _scope(run.parent, project, policy)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / run.name).touch(exist_ok=True)


def _valid_id(name):
    return re.fullmatch("[0-9a-f]{32}", name) is not None


def scoped_runs(storage, project, policy, read_json):
    """Read legacy scope metadata once. New runs register before publishing a report."""
    if not storage.is_dir():
        return []
    ready = storage / ".by-scope" / "legacy-indexed"
    if not ready.exists():
        for path in storage.glob("*/report.json"):
            if not _valid_id(path.parent.name):
                continue
            try:
                if path.resolve() != path:
                    continue
                report = read_json(path)
                checkout, review = report.get("project"), report.get("policy")
                if not isinstance(checkout, str) or not isinstance(review, str) or report.get("runId") != path.parent.name:
                    continue
            except (OSError, ValueError, RuntimeError):
                continue
            index_run(path.parent, checkout, review)
        ready.parent.mkdir(parents=True, exist_ok=True)
        ready.touch(exist_ok=True)
    candidates = []
    for entry in _scope(storage, project, policy).glob("*"):
        if not _valid_id(entry.name):
            continue
        run = storage / entry.name
        try:
            candidates.append(((run / "report.json").stat().st_mtime_ns, run, entry))
        except OSError:
            continue
    return sorted(candidates, reverse=True)
