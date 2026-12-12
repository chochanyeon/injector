"""Run repository-defined checks against isolated Git snapshots."""
from collections import defaultdict
from contextlib import nullcontext
import filecmp
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from threading import Thread
import time
from uuid import uuid4
import xml.etree.ElementTree as ET

import psutil

from .change_impact import recommend, validate_impact


ROOT = Path(__file__).resolve().parents[1]
CHECK_TYPES = {"test", "regression", "mutation", "resilience", "scenario"}
EVIDENCE_VERSION = 3
MAX_REPORT_BYTES = 16 * 1024 * 1024
ASSERTION_TYPES = {"AssertionError", "AssertionFailedError", "ComparisonFailure", "MultipleFailuresError"}


class VerificationError(ValueError):
    pass


class Cancelled(Exception):
    pass


def write_json(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as stream:
        temporary = Path(stream.name)
        json.dump(value, stream, indent=2)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path):
    if path.stat().st_size > MAX_REPORT_BYTES:
        raise VerificationError(f"JSON too large: {path.name}")
    return json.loads(path.read_text(encoding="utf-8"))


def git(project, *args):
    proc = subprocess.run(["git", "-C", str(project), *map(str, args)], capture_output=True, timeout=120)
    if proc.returncode:
        raise VerificationError(proc.stderr.decode(errors="replace").strip() or f"Git failed: {args[0]}")
    return proc.stdout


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


def _strings(values):
    return isinstance(values, list) and bool(values) and all(isinstance(value, str) and value for value in values)


def load_policy(path):
    body = path.read_bytes()
    content = json.loads(body)
    if not isinstance(content, dict) or content.get("schemaVersion") != 1:
        raise VerificationError("Expected change verification policy schemaVersion 1")
    checks = content.get("checks")
    if not isinstance(checks, list) or not checks or len(checks) > 32:
        raise VerificationError("Configure between one and 32 checks")
    identifiers = set()
    for check in checks:
        if not isinstance(check, dict):
            raise VerificationError("Each check must be an object")
        check_id, kind = check.get("id"), check.get("kind")
        if not isinstance(check_id, str) or not re.fullmatch("[a-z][a-z0-9-]{0,47}", check_id) or check_id in identifiers:
            raise VerificationError("Use distinct lowercase check IDs")
        identifiers.add(check_id)
        if not isinstance(kind, str) or kind not in CHECK_TYPES:
            raise VerificationError(f"Unknown check kind for {check_id}")
        timeout = check.get("timeoutSeconds", 300)
        repeat = check.get("repeat", 2 if kind == "regression" else 1)
        if type(timeout) is not int or not 1 <= timeout <= 1800:
            raise VerificationError(f"{check_id}: timeoutSeconds must be between 1 and 1800")
        minimum = 2 if kind == "regression" else 1
        maximum = 10 if kind in {"test", "regression"} else 1
        if type(repeat) is not int or not minimum <= repeat <= maximum:
            raise VerificationError(f"{check_id}: repeat must be between {minimum} and {maximum}")
        if kind == "scenario":
            for key in ("suite", "registry"):
                value = check.get(key)
                if not isinstance(value, str) or not (path.parent / value).is_file():
                    raise VerificationError(f"{check_id}: configure an existing {key} file")
                check[key] = str((path.parent / value).resolve())
            continue
        command = check.get("command")
        if (not isinstance(command, dict) or set(command) - {"windows", "posix"}
                or not command or not all(_strings(argv) for argv in command.values())):
            raise VerificationError(f"{check_id}: configure windows or posix command argument arrays")
        reports = check.get("reports")
        if not _strings(reports):
            raise VerificationError(f"{check_id}: configure fresh XML report paths")
        for pattern in reports:
            _relative(pattern)
        if kind == "regression":
            if not _strings(check.get("testFiles")) or not _strings([check.get("test"), check.get("failureContains")]):
                raise VerificationError(f"{check_id}: configure testFiles, test and failureContains")
            for name in check["testFiles"]:
                _relative(name)
        if kind == "resilience":
            from .change_faults import validate_fault

            validate_fault(check.get("fault"))
    claims = content.get("claims", [])
    if not isinstance(claims, list) or len(claims) > 32:
        raise VerificationError("Configure at most 32 claims")
    claim_ids = set()
    for claim in claims:
        if not isinstance(claim, dict):
            raise VerificationError("Each claim must be an object")
        claim_id, required = claim.get("id"), claim.get("requiredChecks")
        if not isinstance(claim_id, str) or not re.fullmatch("[a-z][a-z0-9-]{0,47}", claim_id) or claim_id in claim_ids:
            raise VerificationError("Use distinct lowercase claim IDs")
        description = claim.get("description")
        if not isinstance(description, str) or not description.strip():
            raise VerificationError(f"{claim_id}: provide a claim description")
        if not _strings(required) or len(set(required)) != len(required) or set(required) - identifiers:
            raise VerificationError(f"{claim_id}: requiredChecks must list distinct configured checks")
        claim_ids.add(claim_id)
    modules = content.get("modules", {})
    validate_impact(modules, checks, _relative, _strings)
    return checks, claims, modules, hashlib.sha256(body).hexdigest()


def describe(project, policy, base=None, selected=None, claim=None, claim_id=None, affected=False):
    project = project.resolve(strict=True)
    policy = policy.resolve(strict=True)
    if Path(os.fsdecode(git(project, "rev-parse", "--show-toplevel").strip())).resolve() != project:
        raise VerificationError("Select a Git checkout root")
    checks, claims, modules, digest = load_policy(policy)
    if affected and selected:
        raise VerificationError("Select affected checks or specify check IDs")
    required = []
    if claim_id is not None:
        claims = [item for item in claims if item["id"] == claim_id]
        if not claims:
            raise VerificationError(f"Unknown claim: {claim_id}")
        required = claims[0]["requiredChecks"]
    policy_checks = {check["id"] for check in checks}
    if selected and (unknown := set(selected) - policy_checks):
        raise VerificationError(f"Unknown checks: {', '.join(sorted(unknown))}")
    head = git(project, "rev-parse", "HEAD").decode().strip()
    if base:
        base = git(project, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}").decode().strip()
    impact = None
    if affected or modules or any(check.get("paths") for check in checks):
        paths = _impact_paths(project, base, head, _changed_paths(project, head))
        impact = recommend(paths, modules, checks, required, has_base=bool(base))
    if affected:
        selected = [item["id"] for item in impact["recommendedChecks"]]
    elif not selected and required:
        selected = required
    platform = "windows" if os.name == "nt" else "posix"
    chosen = [check for check in checks if not selected or check["id"] in selected]
    for check in chosen:
        if check["kind"] != "scenario" and platform not in check["command"]:
            raise VerificationError(f"{check['id']}: no command configured for {platform}")
    needs_base = any(check["kind"] in {"regression", "scenario"} for check in chosen)
    if needs_base and not base:
        try:
            upstream = git(project, "rev-parse", "--verify", "@{upstream}^{commit}").decode().strip()
            base = git(project, "merge-base", head, upstream).decode().strip()
        except VerificationError:
            raise VerificationError("Set --base or the MCP base argument to the task's comparison commit") from None
        if base == head and not _changed_paths(project, head):
            raise VerificationError("The checkout already matches its upstream baseline. Specify an earlier comparison commit.")
    report = {
        "schemaVersion": 1, "evidenceVersion": EVIDENCE_VERSION,
        "state": "planned", "project": str(project), "policy": str(policy),
        "policySha256": digest, "base": base, "head": head, "inputSha256": _scenario_inputs(chosen),
        "claim": claim, "claimId": claim_id, "claims": claims,
        "checks": [{"id": check["id"], "kind": check["kind"]} for check in chosen],
        "missingPolicyChecks": sorted(policy_checks - {check["id"] for check in chosen}),
    }
    if impact is not None:
        report.update(impact=impact, affectedSelection=affected)
    return report


def _paths(output):
    return {os.fsdecode(name) for name in output.split(b"\0") if name}


def _changed_paths(project, head):
    return _paths(git(project, "diff", "--no-renames", "--name-only", "-z", head)) | _paths(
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


def _scenario_inputs(checks):
    from injector_core.observation_contract import read_document
    from injector_core.registry import _parse_json, _read_registry, node_file_path

    fingerprints = {}
    seen = set()

    def registry_inputs(registry):
        registry = registry.resolve(strict=True)
        if registry in seen:
            return
        seen.add(registry)
        data = _parse_json(_read_registry(registry))
        if not isinstance(data, dict):
            raise VerificationError(f"Expected a registry object: {registry.name}")
        add(registry)
        for name in data.get("nodeFiles", []):
            add(node_file_path(registry, name))
        for entry in data.get("imports", {}).values():
            registry_inputs(registry.parent / entry["registry"].replace("\\", "/"))

    def add(path):
        path = path.resolve(strict=True)
        fingerprints[str(path)] = _file_hash(path)

    for check in checks:
        if check["kind"] != "scenario":
            continue
        suite = Path(check["suite"])
        add(suite)
        for case in read_document(suite, "suite")["cases"]:
            add(suite.parent / case["scenario"])
        registry_inputs(Path(check["registry"]))
    return fingerprints


def snapshot(plan, destination=None):
    project = Path(plan["project"])
    head = plan["head"]
    if git(project, "ls-files", "-u"):
        raise VerificationError("Resolve Git index conflicts before verification")
    changed = _changed_paths(project, head)
    if destination is not None:
        destination.mkdir()
    digest = hashlib.sha256(head.encode())
    for name in sorted(changed):
        source = _inside(project, name)
        if source.is_symlink() or (source.exists() and not source.is_file()):
            raise VerificationError(f"Snapshot requires an ordinary file: {name}")
        digest.update(os.fsencode(name) + b"\0")
        if source.is_file():
            target = source
            if destination is not None:
                target = destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            executable = bool(target.stat().st_mode & 0o111)
            digest.update(bytes([executable]) + bytes.fromhex(_file_hash(target)))
        else:
            digest.update(b"deleted\0")
    return sorted(changed), digest.hexdigest()


def _current_verdict(report):
    def stale(reason, currentness="stale"):
        result = {**report, "recordedVerdict": report["verdict"], "verdict": "inconclusive",
                  "currentness": currentness, "currentnessReason": reason}
        for key in ("claimVerdict", "policyVerdict"):
            if key in result:
                result["recorded" + key[0].upper() + key[1:]] = result[key]
                result[key] = "inconclusive"
        if "claims" in result:
            result["claims"] = [{**claim, "verdict": "inconclusive", "recordedVerdict": claim["verdict"]}
                                for claim in result["claims"]]
        return result

    if report.get("state") != "complete":
        return report
    if report.get("evidenceVersion") != EVIDENCE_VERSION:
        return stale("Run used an earlier evidence contract")
    try:
        project = Path(report["project"])
        if git(project, "rev-parse", "HEAD").decode().strip() != report["head"]:
            return stale("Checkout HEAD changed")
        policy = Path(report["policy"])
        if _file_hash(policy) != report["policySha256"]:
            return stale("Verification policy changed")
        if report["inputSha256"]:
            selected = {item["id"] for item in report["checks"]}
            checks, _, _, _ = load_policy(policy)
            if _scenario_inputs([check for check in checks if check["id"] in selected]) != report["inputSha256"]:
                return stale("Scenario configuration changed")
        if snapshot(report)[1] != report["candidateSha256"]:
            return stale("Working tree changed")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return stale(str(error), "unknown")
    return {**report, "currentness": "current"}


def _checkout_runner(project):
    objects = git(project, "rev-parse", "--path-format=absolute", "--git-path", "objects").rstrip(b"\r\n")
    has_submodules = {}

    def checkout(revision, path, overlay=None, changes=()):
        if revision not in has_submodules:
            entries = git(project, "ls-tree", "-r", "-z", "--full-tree", revision).split(b"\0")
            has_submodules[revision] = any(entry.startswith(b"160000 ") for entry in entries)
        if has_submodules[revision]:
            raise VerificationError("Verification snapshots require a checkout without submodules")
        _checkout(objects, revision, path, overlay, changes)

    return checkout


def _checkout(objects, revision, path, overlay, changes):
    path.mkdir()
    git(path, "init", "--quiet")
    (path / ".git/objects/info/alternates").write_bytes(objects + b"\n")
    git(path, "-c", "advice.detachedHead=false", "checkout", "--detach", revision)
    added = []
    for name in changes:
        if (overlay / name).is_file():
            added.append(name)
        else:
            _inside(path, name).unlink(missing_ok=True)
    for name in added:
        _copy_file(overlay, path, name)


def _copy_file(source, destination, name):
    target = _inside(destination, name)
    original = _inside(source, name)
    if original.is_symlink() or target.is_symlink() or not original.is_file():
        raise VerificationError(f"Expected an ordinary file: {name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(original, target)


def _cancelled(run):
    if (run / "cancel").exists():
        raise Cancelled()


def _stop(process):
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        try:
            parent = psutil.Process(process.pid)
            children = parent.children(recursive=True)
            parent.kill()
            for child in children:
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass
        except psutil.NoSuchProcess:
            pass
    process.wait(timeout=10)


def _execute(command, checkout, step, run, timeout):
    _cancelled(run)
    deadline = time.monotonic() + timeout
    executable, *arguments = command
    local = checkout / executable
    if local.is_file():
        command = [str(local), *arguments]
    elif executable == "{python}":
        command = [sys.executable, *arguments]
    with (step / "output.log").open("wb") as log:
        with subprocess.Popen(command, cwd=checkout, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                              start_new_session=os.name == "posix",
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0) as proc:
            try:
                while proc.poll() is None:
                    _cancelled(run)
                    if time.monotonic() >= deadline:
                        raise VerificationError("Check timed out")
                    time.sleep(0.1)
                return proc.returncode
            finally:
                if proc.poll() is None:
                    _stop(proc)


def _xml_reports(checkout, patterns, evidence):
    files = set()
    for pattern in patterns:
        matches = {path for path in checkout.glob(pattern) if path.is_file()}
        if not matches:
            raise VerificationError(f"No XML reports matched {pattern}")
        files.update(matches)
    for index, path in enumerate(sorted(files)):
        if not path.resolve().is_relative_to(checkout) or path.stat().st_size > MAX_REPORT_BYTES:
            raise VerificationError(f"Invalid XML report: {path.name}")
        source = path.read_bytes()
        (evidence / f"report-{index}.xml").write_bytes(source)
        yield ET.fromstring(source)


def _test_results(reports):
    cases = defaultdict(list)
    for root in reports:
        if root.tag not in {"testsuite", "testsuites"}:
            raise VerificationError("Expected JUnit XML")
        for case in root.iter("testcase"):
            name = f"{case.get('classname', '')}#{case.get('name', '')}"
            result = "passed"
            message, failure_type = "", ""
            for tag in ("error", "failure", "skipped"):
                if (detail := case.find(tag)) is not None:
                    result = tag
                    message = detail.get("message", "")
                    failure_type = detail.get("type", "").rsplit(".", 1)[-1]
                    break
            if any(child.tag in {"flakyFailure", "flakyError", "rerunFailure", "rerunError"} for child in case):
                result = "flaky"
            cases[name].append((result, message, failure_type))
    return cases


def _observed_test(check, cases, code):
    flaky = sorted(name for name, entries in cases.items() if any(entry[0] == "flaky" for entry in entries))
    if flaky:
        return {"verdict": "flaky", "flakyTests": flaky[:50]}
    if check["kind"] != "regression":
        failures = sorted(name for name, entries in cases.items()
                          if any(entry[0] in {"error", "failure"} for entry in entries))
        executed = sum(entry[0] != "skipped" for entries in cases.values() for entry in entries)
        verdict = "failed" if failures and code != 0 else "passed" if code == 0 and executed and not failures else "inconclusive"
        observations = {name: entries[0][0] for name, entries in cases.items() if len(entries) == 1}
        return {"verdict": verdict, "executed": executed, "failedTests": failures[:50], "_tests": observations}
    observed = cases.get(check["test"], [])
    if len(observed) != 1:
        return {"verdict": "inconclusive", "reason": "Expected exactly one matching regression test"}
    result, message, failure_type = observed[0]
    matched = result == "failure" and failure_type in ASSERTION_TYPES and check["failureContains"] in message
    outcomes = {entry[0] for entries in cases.values() for entry in entries}
    other_failures = any(name != check["test"] and any(entry[0] in {"error", "failure"} for entry in entries)
                         for name, entries in cases.items())
    verdict = "expected_failure" if matched and code != 0 and not other_failures else (
        "passed" if result == "passed" and code == 0 and not (outcomes & {"error", "failure"}) else "inconclusive")
    return {"verdict": verdict, "test": check["test"], "observation": result, "assertionMatched": matched}


def _mutation_results(reports, code):
    total, gaps, errors = 0, [], []
    for root in reports:
        if root.tag != "mutations":
            raise VerificationError("Expected PIT mutations.xml")
        for mutant in root.findall("mutation"):
            total += 1
            status = mutant.get("status")
            if status == "KILLED":
                continue
            entry = dict(status=status, className=mutant.findtext("mutatedClass"),
                         line=mutant.findtext("lineNumber"), mutation=mutant.findtext("description"))
            (gaps if status in {"SURVIVED", "NO_COVERAGE"} else errors).append(entry)
    verdict = "inconclusive" if errors or not total else "gaps_found" if gaps else "passed" if code == 0 else "inconclusive"
    return {"verdict": verdict, "mutations": total, "gaps": len(gaps), "examples": gaps[:50],
            "executionErrors": len(errors), "errorExamples": errors[:50]}


def _observe(check, checkout, run, label, command):
    step = run / label
    step.mkdir()
    code = None
    try:
        for pattern in check["reports"]:
            if any(path.is_file() for path in checkout.glob(pattern)):
                raise VerificationError("Report paths already contain files before the check")
        if check["kind"] == "resilience":
            from .change_faults import apply_fault

            fault = apply_fault(check["fault"], run, step)
        else:
            fault = nullcontext()
        with fault as traffic:
            code = _execute(command, checkout, step, run, check.get("timeoutSeconds", 300))
        reports = _xml_reports(checkout, check["reports"], step)
        result = (_mutation_results(reports, code) if check["kind"] == "mutation"
                  else _observed_test(check, _test_results(reports), code))
        if traffic is not None:
            result["faultTraffic"] = traffic
            if result["verdict"] == "passed" and traffic["after"] <= traffic["before"]:
                result.update(verdict="inconclusive", reason="No traffic was recorded on the affected proxy link")
        return {**result, "exitCode": code, "evidence": label}
    except (OSError, ValueError, ET.ParseError) as error:
        return {"verdict": "inconclusive", "reason": str(error), "exitCode": code, "evidence": label}


def _has_input_difference(project, plan, baseline, candidate, copied):
    paths = _impact_paths(project, plan["base"], plan["head"], plan["changedFiles"])
    for name in paths - set(copied):
        left, right = _inside(baseline, name), _inside(candidate, name)
        if left.is_symlink() or right.is_symlink():
            if not (left.is_symlink() and right.is_symlink() and left.readlink() == right.readlink()):
                return True
        elif left.is_file() != right.is_file():
            return True
        elif left.is_file() and ((left.stat().st_mode ^ right.stat().st_mode) & 0o111
                                 or not filecmp.cmp(left, right, shallow=False)):
            return True
    return False


def _verify_regression(check, plan, run, scratch, overlay, command, checkout):
    project = Path(plan["project"])
    results = {"baseline": [], "candidate": []}
    for attempt in range(check.get("repeat", 2)):
        _cancelled(run)
        with tempfile.TemporaryDirectory(prefix="pair-", dir=scratch) as pair:
            baseline, candidate = Path(pair) / "baseline", Path(pair) / "candidate"
            checkout(plan["base"], baseline)
            checkout(plan["head"], candidate, overlay, plan["changedFiles"])
            for name in check["testFiles"]:
                _copy_file(candidate, baseline, name)
            if attempt == 0 and not _has_input_difference(project, plan, baseline, candidate, check["testFiles"]):
                return {"verdict": "inconclusive", "reason": "Baseline and candidate inputs are identical"}
            sides = [("baseline", baseline), ("candidate", candidate)]
            for side, directory in sides if attempt % 2 == 0 else reversed(sides):
                suffix = f"-{attempt + 1}" if attempt else ""
                results[side].append(_observe(check, directory, run, f"{check['id']}-{side}{suffix}", command))
    before, after = ({item["verdict"] for item in results[side]} for side in ("baseline", "candidate"))
    if "flaky" in before | after or any({"expected_failure", "passed"} <= outcomes for outcomes in (before, after)):
        verdict = "flaky"
    elif before == {"expected_failure"} and after == {"passed"}:
        verdict = "proved"
    elif before == after == {"passed"}:
        verdict = "not_reproduced"
    else:
        verdict = "failed" if after == {"expected_failure"} else "inconclusive"
    return {"verdict": verdict, **{side: {**items[0], "attempts": items} for side, items in results.items()}}


def _verify(check, plan, run, scratch, *, overlay, checkout):
    check_id = check["id"]
    changed = plan["changedFiles"]
    kind = check["kind"]
    if kind == "scenario":
        from .worktree_suite import verify_suite

        baseline, candidate = scratch / "baseline", scratch / "candidate"
        checkout(plan["base"], baseline)
        checkout(plan["head"], candidate, overlay, changed)
        step = run / check_id
        step.mkdir()
        deadline = time.monotonic() + check.get("timeoutSeconds", 300)

        def before_side(scenario, side):
            _cancelled(run)
            if time.monotonic() >= deadline:
                raise VerificationError("Scenario time budget expired before the next checkout")

        report = verify_suite(check["suite"], baseline, candidate, step / "suite",
                              registry=check["registry"], emit=before_side)
        _cancelled(run)
        if time.monotonic() >= deadline:
            return {"verdict": "inconclusive", "reason": "Scenario exceeded its time budget", "evidence": check_id}
        verdict = "passed" if report.get("verdict") == "PASS" else (
            "failed" if report.get("verdict") == "FAIL" else "inconclusive")
        return {"verdict": verdict, "evidence": check_id, "cases": [
            {"scenario": case["scenario"], "verdict": case["verdict"]} for case in report.get("cases", [])
        ]}
    command = check["command"]["windows" if os.name == "nt" else "posix"]
    if kind == "regression":
        return _verify_regression(check, plan, run, scratch, overlay, command, checkout)
    attempts = []
    outcomes_by_test = defaultdict(set)
    for attempt in range(check.get("repeat", 1)):
        _cancelled(run)
        candidate = scratch / f"candidate-{attempt}"
        checkout(plan["head"], candidate, overlay, changed)
        result = _observe(check, candidate, run, f"{check_id}-{attempt + 1}", command)
        for test, outcome in result.pop("_tests", {}).items():
            outcomes_by_test[test].add(outcome)
        attempts.append(result)
        shutil.rmtree(candidate)
    statuses = {attempt["verdict"] for attempt in attempts}
    flaky = sorted(test for test, outcomes in outcomes_by_test.items()
                   if "passed" in outcomes and outcomes & {"error", "failure"})
    verdict = "flaky" if flaky or "flaky" in statuses or {"passed", "failed"} <= statuses else (
        attempts[0]["verdict"] if len(statuses) == 1 else "inconclusive")
    return {"verdict": verdict, "attempts": attempts, **({"flakyTests": flaky[:50]} if flaky else {})}


def run_checks(run):
    report_path = run / "report.json"
    plan = read_json(report_path)
    plan.update(state="running", results=[])
    write_json(run / "worker.json", {"pid": os.getpid(), "created": psutil.Process().create_time()})
    write_json(report_path, plan)
    try:
        if plan.get("evidenceVersion") != EVIDENCE_VERSION:
            raise VerificationError("The verifier changed after this run was queued. Start a new run.")
        checks, _, _, digest = load_policy(Path(plan["policy"]))
        if digest != plan["policySha256"]:
            raise VerificationError("Policy changed after planning. Start a new run.")
        by_id = {check["id"]: check for check in checks}
        if _scenario_inputs([by_id[item["id"]] for item in plan["checks"]]) != plan.get("inputSha256"):
            raise VerificationError("Scenario inputs changed after planning. Start a new run.")
        _cancelled(run)
        checkout = _checkout_runner(Path(plan["project"]))
        for item in plan["checks"]:
            _cancelled(run)
            check = by_id[item["id"]]
            with tempfile.TemporaryDirectory(prefix="check-", dir=run) as step:
                try:
                    result = _verify(check, plan, run, Path(step), overlay=run / "inputs", checkout=checkout)
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    result = {"verdict": "inconclusive", "reason": str(error), **(
                        {"evidence": item["id"]} if check["kind"] == "scenario" and (run / item["id"]).is_dir() else {})}
            plan["results"].append({**item, **result})
            write_json(report_path, plan)
        plan.update(state="complete", **_summarize_results(plan))
    except (Cancelled, KeyboardInterrupt):
        plan.update(state="cancelled", verdict="inconclusive")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        plan.update(state="blocked", verdict="inconclusive", reason=str(error))
    finally:
        shutil.rmtree(run / "inputs", ignore_errors=True)
    write_json(report_path, plan)
    return _current_verdict(plan)


def _summarize_results(plan):
    results = {item["id"]: item["verdict"] for item in plan["results"]}
    successful = {name for name, verdict in results.items() if verdict in {"passed", "proved"}}
    checks_verdict = "supported" if successful == results.keys() else "needs_attention"
    policy_verdict = "incomplete" if plan["missingPolicyChecks"] else checks_verdict
    claims = []
    for claim in plan["claims"]:
        required = set(claim["requiredChecks"])
        missing = sorted(required - results.keys())
        unsuccessful = sorted((required & results.keys()) - successful)
        verdict = "needs_attention" if unsuccessful else "inconclusive" if missing else "supported"
        claims.append({**claim, "verdict": verdict, "missingChecks": missing, "unsuccessfulChecks": unsuccessful})
    summary = {"checksVerdict": checks_verdict, "policyVerdict": policy_verdict, "claims": claims}
    claim_verdict = None
    if plan["claimId"] is not None:
        claim_verdict = claims[0]["verdict"]
    elif plan["claim"]:
        claim_verdict = "unmapped"
    if claim_verdict is not None:
        summary["claimVerdict"] = claim_verdict
    if checks_verdict != "supported" or claim_verdict not in {None, "supported"}:
        summary["verdict"] = "needs_attention"
    else:
        summary["verdict"] = "supported" if claim_verdict == "supported" else policy_verdict
    return summary


def prepare_run(storage, plan, *, save_inputs=False):
    run = storage / uuid4().hex
    run.mkdir(parents=True, mode=0o700)
    try:
        changed, fingerprint = snapshot(plan, run / "inputs")
        if plan.get("affectedSelection") and not plan["impact"]["fallback"]:
            project = Path(plan["project"])
            if sorted(_impact_paths(project, plan["base"], plan["head"], changed)) != plan["impact"]["changedPaths"]:
                raise VerificationError("Changed paths moved during planning. Start a new affected run.")
        report = {**plan, "state": "queued", "runId": run.name, "evidencePath": str(run),
                  "changedFiles": changed, "candidateSha256": fingerprint}
        if save_inputs:
            report["candidateInputs"] = {"archive": "candidate-inputs.zip", "deleted": [
                name for name in changed if not (run / "inputs" / name).is_file()
            ]}
            shutil.make_archive(str(run / "candidate-inputs"), "zip", run / "inputs")
        write_json(run / "report.json", report)
    except (OSError, ValueError, subprocess.SubprocessError):
        shutil.rmtree(run, ignore_errors=True)
        raise
    return run


def start_run(storage, plan):
    run = prepare_run(storage, plan)
    try:
        flags = subprocess.DETACHED_PROCESS if os.name == "nt" else 0
        with (run / "worker.log").open("wb") as log:
            worker = subprocess.Popen([sys.executable, str(ROOT / "injector.py"), "verify-change", "_worker", str(run)],
                                      stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                      start_new_session=os.name == "posix",
                                      creationflags=flags)
        try:
            created = psutil.Process(worker.pid).create_time()
            if not (run / "worker.json").exists():
                write_json(run / "worker.json", {"pid": worker.pid, "created": created})
        except psutil.NoSuchProcess:
            pass
        Thread(target=worker.wait, daemon=True).start()
    except OSError as error:
        shutil.rmtree(run / "inputs", ignore_errors=True)
        write_json(run / "report.json", {**read_json(run / "report.json"), "state": "blocked",
                                        "verdict": "inconclusive", "reason": str(error)})
    return _current_verdict(read_json(run / "report.json"))


def get_run(storage, run_id, project, policy, *, cancel=False, wait_ms=0):
    if not re.fullmatch("[0-9a-f]{32}", run_id):
        raise VerificationError("Invalid verification run ID")
    run = storage / run_id
    if run.resolve() != run or not (run / "report.json").is_file():
        raise VerificationError("Unknown verification run")
    deadline = time.monotonic() + min(max(wait_ms, 0), 20000) / 1000
    while True:
        report = read_json(run / "report.json")
        if report["project"] != str(project) or report["policy"] != str(policy):
            raise VerificationError("Unknown verification run")
        if report["state"] not in {"queued", "running"}:
            return _current_verdict(report)
        if cancel:
            (run / "cancel").touch()
            return {**report, "cancelRequested": True}
        try:
            worker = read_json(run / "worker.json")
            proc = psutil.Process(worker["pid"])
            if proc.create_time() != worker["created"] or proc.status() == psutil.STATUS_ZOMBIE:
                raise psutil.NoSuchProcess(worker["pid"])
        except (psutil.NoSuchProcess, FileNotFoundError):
            report = read_json(run / "report.json")
            if report["state"] in {"queued", "running"}:
                report.update(state="blocked", verdict="inconclusive", reason="Worker exited. See worker.log.")
            return _current_verdict(report)
        if time.monotonic() >= deadline:
            return report
        time.sleep(0.2)


def check_completion(report, claim_id=None):
    decision = {"schemaVersion": 1, "runId": report["runId"], "state": report["state"],
                "scope": "claim" if claim_id is not None else "policy", "verdict": "needs_attention"}
    if claim_id is not None:
        decision["claimId"] = claim_id
    if report["state"] != "complete":
        return {**decision, "reason": report.get("reason", "Verification has not completed")}
    decision["currentness"] = report["currentness"]
    if report["currentness"] != "current":
        return {**decision, "reason": report["currentnessReason"]}
    if claim_id is not None:
        for claim in report["claims"]:
            if claim["id"] == claim_id:
                return {**decision, "verdict": claim["verdict"], "missingChecks": claim["missingChecks"],
                        "unsuccessfulChecks": claim["unsuccessfulChecks"]}
        return {**decision, "reason": "This run has no evidence for the requested claim"}
    return {**decision, "verdict": report["policyVerdict"], "missingChecks": report["missingPolicyChecks"],
            "unsuccessfulChecks": [item["id"] for item in report["results"]
                                   if item["verdict"] not in {"passed", "proved"}]}


def compact_status(report):
    keys = ("schemaVersion", "runId", "state", "verdict", "reason", "currentness", "currentnessReason",
            "checksVerdict", "policyVerdict", "claimVerdict", "recordedVerdict")
    return {**{key: report[key] for key in keys if key in report}, "completedChecks": len(report.get("results", [])),
            "totalChecks": len(report.get("checks", []))}


def storage_root():
    return Path(os.environ.get("INJECTOR_VERIFIER_DATA", ROOT / ".local" / "cv")).resolve()
