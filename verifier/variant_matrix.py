"""Verify one checkout with a reviewed matrix of sandbox variants."""
import argparse
import json
from pathlib import Path
import re
import time

from injector_core import sandbox
from injector_core.observation import _write_artifact
from injector_core.observation_contract import read_document
from injector_core.registry import RegistryError, _parse_json, _project_path, registry_path, source_project


def _load(path):
    path = Path(path).resolve(strict=True)
    matrix = _parse_json(path.read_text(encoding="utf-8"))
    if (not isinstance(matrix, dict) or set(matrix) - {"schemaVersion", "target", "profile", "timeoutSeconds", "cases"}
            or matrix.get("schemaVersion") != 1 or not isinstance(matrix.get("target"), str)
            or ("profile" in matrix and not isinstance(matrix["profile"], str))):
        raise RegistryError("matrix requires schemaVersion 1, a target and cases")
    cases = matrix.get("cases")
    timeout = matrix.get("timeoutSeconds", 300)
    if type(timeout) is not int or not 1 <= timeout <= 3600 or not isinstance(cases, list) or not 1 <= len(cases) <= 64:
        raise RegistryError("matrix needs 1–64 cases and a timeout of 1–3600 seconds")
    seen = set()
    for case in cases:
        if (not isinstance(case, dict) or set(case) - {"name", "scenario", "baseline", "variants"}
                or not isinstance(case.get("name"), str) or not re.fullmatch(r"[\w-]{1,80}", case["name"])
                or case["name"] in seen
                or not isinstance(case.get("variants", {}), dict)
                or not all(isinstance(value, str) for value in case.get("variants", {}).values())):
            raise RegistryError("each matrix case needs a unique name and NODE to VARIANT selections")
        seen.add(case["name"])
        for field, kind in (("scenario", "scenario"), ("baseline", "observation")):
            if field == "baseline" and field not in case:
                continue
            if not isinstance(case.get(field), str):
                raise RegistryError(f"matrix case {case['name']} needs a relative {field} path")
            selected = _project_path(path.parent, case[field], f"matrix {field}")
            read_document(selected, kind)
            case[field] = str(selected)
    return matrix, timeout


def _wait(operation, result, pending, deadline, **options):
    while result["status"] in pending and (remaining := deadline - time.monotonic()) > 0:
        result = sandbox.dispatch(operation, wait_ms=max(1, min(10000, int(remaining * 1000))), **options)
    return result


def _cleanup(session, startup):
    deadline = time.monotonic() + 30
    if startup["status"] in sandbox.STARTING:
        sandbox.dispatch("cancel", session=session)
    _wait("status", startup, (*sandbox.STARTING, "cancelling"), deadline, session=session)
    while True:
        result = sandbox.dispatch("reset", session=session, confirm=True)
        if result.get("error", {}).get("code") != "busy" or time.monotonic() >= deadline:
            return result
        time.sleep(0.2)


def _case(entry, case, selection, timeout):
    deadline = time.monotonic() + timeout
    checked = sandbox.dispatch("check", **selection)
    if checked["status"] != "ready":
        entry.update(status="blocked", check=checked)
        return
    startup = sandbox.dispatch("start", **selection)
    session = startup.get("sessionId")
    if session is None:
        entry.update(status="startup_failed", startup=startup)
        return
    entry["sessionId"] = session
    try:
        startup = _wait("status", startup, sandbox.STARTING, deadline, session=session, compact=True)
        if startup["status"] != "ready":
            entry.update(status="startup_failed", startup=startup)
            return
        if time.monotonic() >= deadline:
            entry["status"] = "timeout"
            return
        verdict = sandbox.dispatch("verify", session=session, baseline=case.get("baseline"))
        if "runId" in verdict:
            verdict = _wait("verifications", verdict, sandbox.PENDING_RUN, deadline,
                            session=session, run=verdict["runId"])
        entry.update(status=verdict["status"], verification=verdict)
        if verdict.get("evidenceStatus") == "intact":
            entry["verdict"] = verdict["verdict"]
    finally:
        cleanup = _cleanup(session, startup)
        entry["cleanup"] = cleanup
        if cleanup["status"] != "reset":
            entry["status"] = "cleanup_failed"
            if entry["verdict"] != "FAIL":
                entry["verdict"] = "INCONCLUSIVE"


def verify_matrix(path, *, registry, project, output):
    matrix, timeout = _load(path)
    project = source_project(project, registry=registry)
    registry = registry_path(project, registry)
    destination = Path(output).absolute()
    destination.mkdir(parents=True, exist_ok=False)
    entries = [{"name": case["name"], "variants": case.get("variants", {}), "verdict": "NOT_RUN"}
               for case in matrix["cases"]]
    report = {"schemaVersion": 1, "target": matrix["target"], "profile": matrix.get("profile"),
              "project": str(project), "registry": str(registry), "cases": entries,
              "report": str(destination / "report.json")}
    try:
        for entry, case in zip(entries, matrix["cases"]):
            entry.update(status="running", verdict="INCONCLUSIVE")
            _case(entry, case, {"registry": registry, "project": project, "target": matrix["target"],
                               "profile": matrix.get("profile"), "scenario": case["scenario"],
                               "variant": [f"{key}={value}" for key, value in entry["variants"].items()]}, timeout)
            if entry["status"] == "cleanup_failed":
                break
    finally:
        counts = {name: sum(entry["verdict"] == name for entry in entries)
                  for name in ("PASS", "FAIL", "INCONCLUSIVE", "NOT_RUN")}
        report["counts"] = counts
        report["verdict"] = "FAIL" if counts["FAIL"] else "PASS" if counts["PASS"] == len(entries) else "INCONCLUSIVE"
        _write_artifact(destination / "report.json", report)
    return report


def main(argv):
    parser = argparse.ArgumentParser(prog="injector.py verify-matrix", description=__doc__)
    parser.add_argument("matrix")
    parser.add_argument("--registry", required=True)
    parser.add_argument("--project")
    parser.add_argument("--output", required=True, help="new report directory")
    args = parser.parse_args(argv)
    try:
        result = verify_matrix(args.matrix, registry=args.registry, project=args.project, output=args.output)
    except (OSError, ValueError) as error:
        result = {"verdict": "INCONCLUSIVE", "error": {"code": "matrix_unavailable", "message": str(error)}}
    print(json.dumps(result, ensure_ascii=True))
    return {"PASS": 0, "FAIL": 1, "INCONCLUSIVE": 2}[result["verdict"]]
