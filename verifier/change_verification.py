"""Run repository-defined checks against isolated Git snapshots."""
from collections import defaultdict
from contextlib import ExitStack, nullcontext
from contextvars import ContextVar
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

import psutil

from injector_core.state_io import state_io
from injector_core.strict_json import decode_json

from .change_architecture import resolved_violations, store_files
from .change_context import create_key, fingerprint
from .change_evidence import (InvalidEvidence, check_completion, check_descriptor, compact_status, summarize_results,
                              validate_record, validate_results)
from .change_history import index_run, scoped_runs
from .change_impact import recommend, validate_impact
from .change_reports import MAX_REPORT_BYTES, compare_mutations, evaluate_reports
from .change_scope import checkout_coverage, in_checkout_scope


ROOT = Path(__file__).resolve().parents[1]
CHECK_TYPES = {"test", "test-preservation", "regression", "mutation", "mutation-preservation", "architecture",
               "resilience", "scenario", "service-compatibility", "counterexample", "migration", "concurrency"}
REPEATED_COMPARISONS = {"regression", "mutation-preservation"}
REGISTRY_CHECKS = {"scenario", "service-compatibility", "concurrency"}
EVIDENCE_VERSION = 9
MIN_SPARSE_GIT = (2, 35, 0)
DEFAULT_RUN_TIMEOUT = 3600
RUN_DEADLINE = ContextVar("verification deadline", default=None)


class VerificationError(ValueError):
    pass


class PreflightError(VerificationError):
    def __init__(self, code, message, **location):
        super().__init__(message)
        self.issue = {"code": code, "message": message, **location}


def blocked_result(error):
    result = {"schemaVersion": 1, "state": "blocked", "reason": str(error)}
    if isinstance(error, PreflightError):
        result["reasonCode"] = error.issue["code"]
        result["issues"] = [error.issue]
    elif code := getattr(error, "code", None):
        result["reasonCode"] = code
    if diagnostics := getattr(error, "diagnostics", None):
        result["diagnostics"] = diagnostics
    return result


class Cancelled(Exception):
    pass


class RunBudgetExceeded(Exception):
    pass


def write_json(path, value):
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8")
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(value, stream, indent=2, allow_nan=False)
        state_io(lambda: temporary.replace(path))
    finally:
        state_io(lambda: temporary.unlink(missing_ok=True))


def read_json(path):
    if path.stat().st_size > MAX_REPORT_BYTES:
        raise VerificationError(f"JSON too large: {path.name}")
    document = decode_json(state_io(lambda: path.read_text(encoding="utf-8")))
    if not isinstance(document, dict):
        raise VerificationError(f"Expected a JSON object in {path.name}")
    return document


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


def _strings(values):
    return isinstance(values, list) and bool(values) and all(isinstance(value, str) and value for value in values)


def load_policy(path, *, body=None):
    if body is None:
        body = path.read_bytes()
    content = decode_json(body.decode("utf-8-sig"))
    if not isinstance(content, dict) or type(content.get("schemaVersion")) is not int or content["schemaVersion"] != 1:
        raise VerificationError("Expected change verification policy schemaVersion 1")
    run_timeout = content.get("runTimeoutSeconds", DEFAULT_RUN_TIMEOUT)
    if type(run_timeout) is not int or not 1 <= run_timeout <= 86400:
        raise VerificationError("runTimeoutSeconds must be between 1 and 86400")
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
        for field in ("excludeGitlinks", "sparseCheckout"):
            if field not in check:
                continue
            names = check[field]
            if (not _strings(names) or len(set(names)) != len(names)
                    or any(name == "." or _relative(name).as_posix() != name for name in names)):
                raise VerificationError(f"{check_id}: {field} requires distinct exact checkout-relative paths")
        if "environmentInputs" in check:
            names = check["environmentInputs"]
            if (not _strings(names) or not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) for name in names)
                    or len(set(name.upper() if os.name == "nt" else name for name in names)) != len(names)):
                raise VerificationError(f"{check_id}: environmentInputs must list distinct environment variable names")
        timeout = check.get("timeoutSeconds", 300)
        minimum = 2 if kind in REPEATED_COMPARISONS else 1
        repeat = check.get("repeat", minimum)
        if type(timeout) is not int or not 1 <= timeout <= 1800:
            raise VerificationError(f"{check_id}: timeoutSeconds must be between 1 and 1800")
        maximum = 10 if kind == "test" or kind in REPEATED_COMPARISONS else 1
        if type(repeat) is not int or not minimum <= repeat <= maximum:
            raise VerificationError(f"{check_id}: repeat must be between {minimum} and {maximum}")
        if kind in REGISTRY_CHECKS:
            files = ("registry",) if kind == "concurrency" else ("registry", "suite" if kind == "scenario" else "scenario")
            for key in files:
                value = check.get(key)
                if not isinstance(value, str) or not (path.parent / value).is_file():
                    raise VerificationError(f"{check_id}: configure an existing {key} file")
                check[key] = str((path.parent / value).resolve())
            if kind == "service-compatibility":
                from injector_core.observation_contract import validate_document

                if not _strings([check.get("consumer"), check.get("profile"), check.get("openapi")]):
                    raise VerificationError(f"{check_id}: configure consumer, profile and checkout-relative openapi")
                if _relative(check["openapi"]).suffix.lower() not in {".json", ".yaml", ".yml"}:
                    raise VerificationError(f"{check_id}: use a JSON or YAML OpenAPI document")
                expected = validate_document(check.get("expect"), "expectedResponse")
                if not 200 <= expected["status"] < 300:
                    raise VerificationError(f"{check_id}: expect a successful consumer response")
            if kind == "concurrency":
                from .inventory_concurrency import validate_workload

                if not _strings([check.get("target"), check.get("profile")]):
                    raise VerificationError(f"{check_id}: configure target and profile")
                validate_workload(check.get("workload"))
            continue
        for field in (("command", "replayCommand") if kind == "counterexample" else ("command",)):
            command = check.get(field)
            if (not isinstance(command, dict) or set(command) - {"windows", "posix"}
                    or not command or not all(_strings(argv) for argv in command.values())):
                raise VerificationError(f"{check_id}: configure windows or posix {field} argument arrays")
        reports = check.get("reports")
        if not _strings(reports):
            raise VerificationError(f"{check_id}: configure fresh XML report paths")
        for pattern in reports:
            _relative(pattern)
        if kind == "counterexample":
            if not _strings([check.get(key) for key in ("property", "replayTest", "failureContains", "counterexample")]):
                raise VerificationError(f"{check_id}: configure property, replayTest, failureContains and counterexample")
            _relative(check["counterexample"])
        if kind == "migration":
            if not _strings([check.get(key) for key in ("baselineVersion", "candidateVersion", "schemaReport")]):
                raise VerificationError(f"{check_id}: configure baselineVersion, candidateVersion and schemaReport")
            if check["baselineVersion"] == check["candidateVersion"]:
                raise VerificationError(f"{check_id}: configure distinct migration versions")
            _relative(check["schemaReport"])
        if kind == "regression":
            if not _strings(check.get("testFiles")) or not _strings([check.get("test"), check.get("failureContains")]):
                raise VerificationError(f"{check_id}: configure testFiles, test and failureContains")
            for name in check["testFiles"]:
                _relative(name)
        if kind == "mutation-preservation":
            paths = []
            for field in ("testFiles", "scopeFiles"):
                if not _strings(check.get(field)):
                    raise VerificationError(f"{check_id}: configure {field} as reviewed files")
                for name in check[field]:
                    relative = _relative(name)
                    if name == "." or relative.as_posix() != name or any(char in name for char in "*?[]"):
                        raise VerificationError(f"{check_id}: use exact file paths in {field}")
                    paths.append(os.path.normcase(name))
            if len(paths) != len(set(paths)):
                raise VerificationError(f"{check_id}: testFiles and scopeFiles must be distinct")
        if kind == "architecture":
            store = check.get("violationStore")
            if not isinstance(store, str) or not store.strip():
                raise VerificationError(f"{check_id}: configure a reviewed ArchUnit violationStore directory")
            check["violationStore"] = str((path.parent / store).resolve())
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
    return checks, claims, modules, hashlib.sha256(body).hexdigest(), run_timeout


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


def _executable(checkout, name):
    local = checkout / name
    if local.is_file():
        return str(local)
    return sys.executable if name == "{python}" else name


def _require_sparse_inputs(check, names):
    directories = check.get("sparseCheckout")
    if not directories:
        return
    for name in names:
        if not in_checkout_scope(_relative(name).as_posix(), directories):
            raise PreflightError(
                "input_outside_sparse_checkout", f"{check['id']}: '{name}' is outside sparseCheckout. "
                "Include the directory required by this check.",
                check=check["id"], path=name,
            )


def _check_sparse_policy_inputs(project, check, platform, head):
    directories = check.get("sparseCheckout")
    if not directories:
        return
    missing = [name for name in directories if not _inside(project, name).is_dir()]
    if missing:
        entries = git(project, "ls-tree", "-dz", "--full-tree", head, "--", *(f":(literal){name}" for name in missing))
        trees = {os.fsdecode(entry.split(b"\t", 1)[1]) for entry in entries.split(b"\0")
                 if entry.startswith(b"040000 ")}
        if name := next((name for name in missing if name not in trees), None):
            raise PreflightError("sparse_directory_missing", f"{check['id']}: sparseCheckout directory does not exist: {name}",
                                 check=check["id"], path=name)
    names = []
    kind = check["kind"]
    if kind in REPEATED_COMPARISONS:
        names.extend(check["testFiles"])
    if kind == "mutation-preservation":
        names.extend(check["scopeFiles"])
    if kind == "service-compatibility":
        names.append(check["openapi"])
    if kind not in REGISTRY_CHECKS:
        fields = ("command", "replayCommand") if kind == "counterexample" else ("command",)
        for field in fields:
            command = check[field].get(platform)
            if not command:
                continue
            path = project / _executable(project, command[0])
            if path.is_file() and path.resolve().is_relative_to(project):
                names.append(path.resolve().relative_to(project).as_posix())
    _require_sparse_inputs(check, names)


def _missing_execution_inputs(checks):
    return [{"code": "missing_execution_input", "check": check["id"], "variable": name,
             "message": "Set the declared input in the execution environment"}
            for check in checks for name in check.get("environmentInputs", []) if name not in os.environ]


def doctor(project, policy):
    """Check the configured inputs without invoking build tools or creating a run."""
    project = _checkout_root(project)
    policy = policy.resolve(strict=True)
    checks, claims, _, digest, run_timeout = load_policy(policy)
    platform = "windows" if os.name == "nt" else "posix"
    issues = []
    sparse_git = None
    if any(check.get("sparseCheckout") for check in checks):
        try:
            sparse_git = _sparse_git(project)
        except PreflightError as error:
            issues.append(error.issue)
    head = git(project, "rev-parse", "HEAD").decode().strip()
    links = _gitlinks(project, head)
    if git(project, "ls-files", "-u"):
        issues.append({"code": "index_conflict", "message": "Resolve Git index conflicts before verification"})
    else:
        try:
            _check_gitlink_index(project, head)
        except PreflightError as error:
            issues.append(error.issue)
    for check in checks:
        try:
            _review_gitlinks(check, head, links)
            _check_sparse_policy_inputs(project, check, platform, head)
        except PreflightError as error:
            issues.append(error.issue)
        issues.extend(_missing_execution_inputs([check]))
        if check["kind"] == "migration" and not shutil.which("podman"):
            issues.append({"code": "executable_unavailable", "check": check["id"], "message": "Add Podman to PATH"})
        if check["kind"] == "architecture":
            try:
                _architecture_files(project, check)
            except (OSError, ValueError) as error:
                issues.append({"code": "invalid_violation_store", "check": check["id"], "message": str(error)})
        if check["kind"] in REGISTRY_CHECKS:
            try:
                _scenario_inputs([check], case_names={})
                _registry_launch_paths(project, check)
            except PreflightError as error:
                issues.append(error.issue)
            except (OSError, ValueError) as error:
                issues.append({"code": "invalid_scenario_inputs", "check": check["id"], "message": str(error)})
            if check["kind"] == "service-compatibility" and not shutil.which("oasdiff"):
                issues.append({"code": "executable_unavailable", "check": check["id"], "message": "Add oasdiff to PATH"})
            continue
        for field in (("command", "replayCommand") if check["kind"] == "counterexample" else ("command",)):
            command = check[field].get(platform)
            if not command:
                issues.append({"code": "missing_platform_command", "check": check["id"],
                               "message": f"Configure {field}.{platform}"})
                continue
            executable = _executable(project, command[0])
            if not Path(executable).is_absolute() and ("/" in executable or "\\" in executable):
                executable = str(project / executable)
            if not shutil.which(executable):
                issues.append({"code": "executable_unavailable", "check": check["id"],
                               "message": "Check the executable path, PATH and execute permission"})
    return {"schemaVersion": 1, "state": "blocked" if issues else "ready",
            "project": str(project), "policySha256": digest, "platform": platform,
            "head": head,
            "checks": [check_descriptor(item) for item in checks],
            "claims": claims, "issues": issues, "runTimeoutSeconds": run_timeout,
            **({"sparseGit": sparse_git} if sparse_git else {})}


def _resolve_base(project, base):
    return git(project, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}").decode().strip()


def _needs_base(check):
    return check["kind"] in REPEATED_COMPARISONS | (REGISTRY_CHECKS - {"concurrency"}) | {
        "test-preservation", "counterexample", "migration",
    }


def describe(project, policy, base=None, selected=None, claim=None, claim_id=None, affected=False):
    project = _checkout_root(project)
    policy = policy.resolve(strict=True)
    checks, claims, modules, digest, run_timeout = load_policy(policy)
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
        base = _resolve_base(project, base)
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
    if any(check.get("sparseCheckout") for check in chosen):
        _sparse_git(project)
    for check in chosen:
        if check["kind"] not in REGISTRY_CHECKS and platform not in check["command"]:
            raise VerificationError(f"{check['id']}: no command configured for {platform}")
        if check["kind"] == "counterexample" and platform not in check["replayCommand"]:
            raise VerificationError(f"{check['id']}: no replayCommand configured for {platform}")
    needs_base = any(map(_needs_base, chosen))
    if needs_base and not base:
        try:
            upstream = git(project, "rev-parse", "--verify", "@{upstream}^{commit}").decode().strip()
            base = git(project, "merge-base", head, upstream).decode().strip()
        except VerificationError:
            raise PreflightError("comparison_base_required",
                                 "Set --base or the MCP base argument to the task's comparison commit") from None
        if base == head and not _changed_paths(project, head):
            raise PreflightError("comparison_base_required",
                                 "The checkout matches its upstream baseline. Specify an earlier comparison commit.")
    _check_gitlink_index(project, head)
    revisions = {head: _gitlinks(project, head)}
    if needs_base and base != head:
        revisions[base] = _gitlinks(project, base)
    omitted = {}
    for check in chosen:
        _check_sparse_policy_inputs(project, check, platform, head)
        for revision, links in revisions.items():
            if revision != head and not _needs_base(check):
                continue
            _review_gitlinks(check, revision, links)
            if links:
                omitted.setdefault(check["id"], {})[revision] = sorted(links)
    report = {
        "schemaVersion": 1, "evidenceVersion": EVIDENCE_VERSION,
        "state": "planned", "project": str(project), "policy": str(policy), "runTimeoutSeconds": run_timeout,
        "policySha256": digest, "base": base, "head": head, "inputSha256": _verification_inputs(project, chosen),
        "claim": claim, "claimId": claim_id, "claims": claims,
        "checks": [check_descriptor(check) for check in chosen],
        "missingPolicyChecks": sorted(policy_checks - {check["id"] for check in chosen}),
    }
    if issues := _missing_execution_inputs(chosen):
        report["issues"] = issues
    if impact is not None:
        report.update(impact=impact, affectedSelection=affected)
        if affected and impact["fallback"]:
            report["warnings"] = [{
                "code": "affected_fallback_full_policy", "reasonCode": impact["fallback"],
                "message": "Affected selection expanded to the full policy. Review the selected checks before starting.",
            }]
    if omitted:
        report["omittedGitlinks"] = omitted
    if any(check.get("sparseCheckout") for check in chosen):
        paths = _impact_paths(project, base, head, _changed_paths(project, head))
        report["checkoutCoverage"] = checkout_coverage(paths, chosen)
    for check in chosen:
        if check["kind"] in REGISTRY_CHECKS:
            _registry_launch_paths(project, check)
        if check["kind"] == "service-compatibility":
            from .service_compatibility import plan_edge

            edge, _ = plan_edge(project, check)
            report.setdefault("serviceEdges", {})[check["id"]] = edge
    return report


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


def _scenario_inputs(checks, *, case_names=None):
    scenarios = [check for check in checks if check["kind"] in REGISTRY_CHECKS]
    if not scenarios:
        return {}

    from injector_core.observation_contract import read_document
    from injector_core.registry import registry_references

    fingerprints = {}
    seen = set()

    def registry_inputs(registry):
        registry = registry.resolve(strict=True)
        if registry in seen:
            return
        seen.add(registry)
        add(registry)
        nodes, imports = registry_references(registry)
        for node in nodes:
            add(node)
        for imported in imports:
            registry_inputs(imported)

    def add(path):
        path = path.resolve(strict=True)
        fingerprints[str(path)] = _file_hash(path)

    for check in scenarios:
        if check["kind"] == "concurrency":
            registry_inputs(Path(check["registry"]))
            continue
        if check["kind"] == "service-compatibility":
            add(Path(check["scenario"]))
            registry_inputs(Path(check["registry"]))
            continue
        suite = Path(check["suite"])
        add(suite)
        names = []
        for case in read_document(suite, "suite")["cases"]:
            path = suite.parent / case["scenario"]
            add(path)
            if case_names is not None:
                names.append(read_document(path, "scenario")["name"])
        if case_names is not None:
            if len(set(names)) != len(names):
                raise VerificationError("Duplicate scenario names in suite")
            case_names[check["id"]] = names
        registry_inputs(Path(check["registry"]))
    return fingerprints


def _registry_launch_paths(project, check):
    from injector_core.observation_contract import read_document
    from injector_core.runtime import ExecutionRequirementError, check_plan_launch_paths, select_plan

    if check["kind"] == "scenario":
        suite = read_document(Path(check["suite"]), "suite")
        target, profile = suite["target"], suite["profile"]
    else:
        target = check["consumer"] if check["kind"] == "service-compatibility" else check["target"]
        profile = check["profile"]
    data, plan = select_plan(project, target, profile, registry=check["registry"], checkout_source=project)
    inputs = {}
    try:
        for node, path in check_plan_launch_paths(project, data, plan):
            path = path.resolve()
            if path.is_relative_to(project):
                inputs[path.relative_to(project).as_posix()] = node
    except ExecutionRequirementError as error:
        raise PreflightError(error.code, str(error), check=check["id"], node=error.node) from error
    _require_sparse_inputs(check, inputs)
    if inputs:
        included = _paths(git(project, "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--",
                              *(f":(literal){name}" for name in inputs)))
        for name, node in inputs.items():
            if name not in included:
                raise PreflightError(
                    "launch_file_outside_snapshot", f"{node}: '{name}' is excluded from the candidate snapshot. "
                    "Use a tracked or unignored entry file in the selected checkout.",
                    check=check["id"], node=node, path=name,
                )


def _architecture_files(project, check):
    directory = Path(check["violationStore"])
    if directory.is_relative_to(project):
        raise VerificationError("Keep the reviewed ArchUnit violation store outside the candidate checkout")
    return store_files(directory)


def _verification_inputs(project, checks, *, case_names=None):
    fingerprints = _scenario_inputs(checks, case_names=case_names)
    for check in checks:
        if check["kind"] == "architecture":
            for file in _architecture_files(project, check).values():
                fingerprints[str(file)] = _file_hash(file)
    return fingerprints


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


def _current_verdict(report, run):
    def stale(reason, currentness="stale"):
        result = {**report, "recordedVerdict": report["verdict"], "verdict": "inconclusive",
                  "currentness": currentness, "currentnessReason": reason}
        for key in ("checksVerdict", "claimVerdict", "policyVerdict"):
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
        body = policy.read_bytes()
        if hashlib.sha256(body).hexdigest() != report["policySha256"]:
            return stale("Verification policy changed")
        checks, claims, _, _, _ = load_policy(policy, body=body)
        selected = validate_results(report, checks, claims)
        if any(check.get("sparseCheckout") for check in selected):
            if "sparseGit" not in report:
                return stale("Sparse checkout support was not verified for this run. Run verification again.")
            if _sparse_git(project) != report["sparseGit"]:
                return stale("Sparse checkout Git changed. Run verification again.")
        if fingerprint(run, selected) != report.get("executionInputs"):
            return stale("Execution inputs changed. Run verification again.")
        case_names = {}
        if _verification_inputs(project, selected, case_names=case_names) != report["inputSha256"]:
            return stale("Verification inputs changed")
        for item in report["results"]:
            if item["kind"] == "scenario" and item["verdict"] == "passed":
                expected = [{"scenario": name, "verdict": "PASS"} for name in case_names[item["id"]]]
                if item.get("cases") != expected:
                    raise InvalidEvidence("Recorded scenario results do not match the reviewed suite")
        changed, digest = snapshot(report)
        if digest != report["candidateSha256"]:
            return stale("Working tree changed")
        if any(check.get("sparseCheckout") for check in selected):
            paths = sorted(_impact_paths(project, report["base"], report["head"], changed))
            if paths != report.get("scopeChangedPaths") or checkout_coverage(paths, selected) != report.get("checkoutCoverage"):
                raise InvalidEvidence("Checkout scope evidence does not match the reviewed changes")
    except InvalidEvidence:
        raise
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return stale(str(error), "unknown")
    return {**report, "currentness": "current"}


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


def _remaining_budget():
    deadline = RUN_DEADLINE.get()
    if deadline is None:
        return float("inf")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RunBudgetExceeded
    return remaining


def _cancelled(run):
    if (run / "cancel").exists():
        raise Cancelled()
    _remaining_budget()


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


def _execute(command, checkout, step, run, timeout, *, env=None, output=None):
    _cancelled(run)
    deadline = time.monotonic() + timeout
    command = [_executable(checkout, command[0]), *command[1:]]
    log_path = output.with_suffix(".log") if output else step / "output.log"
    with log_path.open("wb") as log:
        with (output.open("wb") if output else nullcontext(log)) as stdout, subprocess.Popen(
                              command, cwd=checkout, env=env, stdin=subprocess.DEVNULL, stdout=stdout,
                              stderr=log if output else subprocess.STDOUT,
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


def _observe(check, checkout, run, label, command, *, env=None):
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
            code = _execute(command, checkout, step, run, check.get("timeoutSeconds", 300), env=env)
        result = evaluate_reports(check, checkout, step, code)
        if traffic is not None:
            result["faultTraffic"] = traffic
            if result["verdict"] == "passed" and traffic["after"] <= traffic["before"]:
                result.update(verdict="inconclusive", reason="No traffic was recorded on the affected proxy link")
        return {**result, "exitCode": code, "evidence": label}
    except (OSError, ValueError) as error:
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


def _attempt_directory(scratch, retain):
    if retain:
        return nullcontext(tempfile.mkdtemp(prefix="pair-", dir=scratch))
    return tempfile.TemporaryDirectory(prefix="pair-", dir=scratch)


def _verify_regression(check, plan, run, scratch, overlay, command, checkout):
    project = Path(plan["project"])
    results = {"baseline": [], "candidate": []}
    for attempt in range(check.get("repeat", 2)):
        _cancelled(run)
        with _attempt_directory(scratch, plan.get("keepFailedCheckouts")) as pair:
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


def _verify_preservation(check, plan, run, scratch, overlay, command, checkout):
    baseline, candidate = scratch / "baseline", scratch / "candidate"
    checkout(plan["base"], baseline)
    before = _observe(check, baseline, run, f"{check['id']}.baseline", command)
    original = before.pop("_inventory", {})
    if before["verdict"] != "passed":
        return {"verdict": "inconclusive", "baseline": before, "reason": "A passing baseline is required"}
    _cancelled(run)
    checkout(plan["head"], candidate, overlay, plan["changedFiles"])
    after = _observe(check, candidate, run, f"{check['id']}.candidate", command)
    current = after.pop("_inventory", {})
    result = {"verdict": after["verdict"], "baseline": before, "candidate": after}
    if not current:
        return result
    lost, examples = 0, []
    for key, counts in original.items():
        observed = current.get(key, {})
        passed = observed.get("passed", 0)
        if passed >= counts["passed"]:
            continue
        lost += counts["passed"] - passed
        if len(examples) < 50:
            directory, class_name, name = key
            examples.append({"directory": directory, "className": class_name, "name": name,
                             "baselinePassed": counts["passed"], "candidatePassed": passed,
                             "skipped": observed.get("skipped", 0)})
    if lost and result["verdict"] == "passed":
        result["verdict"] = "failed"
    return {**result, "lostCount": lost, "lostTests": examples, "preservedCount": before["executed"] - lost}


def _verify_mutation_preservation(check, plan, run, scratch, overlay, command, checkout):
    reviewed = scratch / "reviewed"
    checkout(plan["base"], reviewed)
    result = {"verdict": "inconclusive", "baseline": [], "candidate": []}
    inventories = {}
    for attempt in range(1, check.get("repeat", 2) + 1):
        _cancelled(run)
        with _attempt_directory(scratch, plan.get("keepFailedCheckouts")) as pair:
            baseline, candidate = Path(pair) / "baseline", Path(pair) / "candidate"
            checkout(plan["head"], candidate, overlay, plan["changedFiles"])
            if attempt == 1:
                changed = []
                for name in check["scopeFiles"]:
                    before, after = _inside(reviewed, name), _inside(candidate, name)
                    if (before.is_symlink() or after.is_symlink() or not before.is_file() or not after.is_file()
                            or (before.stat().st_mode ^ after.stat().st_mode) & 0o111
                            or not filecmp.cmp(before, after, shallow=False)):
                        changed.append(name)
                if changed:
                    return {**result, "changedScopeFiles": changed, "reason": "Reviewed PIT or test scope files differ"}
            checkout(plan["head"], baseline, overlay, plan["changedFiles"])
            for name in check["testFiles"]:
                original, target = _inside(reviewed, name), _inside(baseline, name)
                if original.is_symlink() or target.is_symlink():
                    raise VerificationError(f"Expected an ordinary test file: {name}")
                if original.is_file():
                    _copy_file(reviewed, baseline, name)
                elif not original.exists() and target.is_file():
                    target.unlink()
                else:
                    raise VerificationError(f"Expected a test file in the baseline or candidate: {name}")
            for side, path in (("baseline", baseline), ("candidate", candidate)):
                observation = _observe(check, path, run, f"{check['id']}-{side}-{attempt}", command)
                mutants = observation.pop("_mutants", {})
                result[side].append(observation)
                if observation["verdict"] != "passed":
                    return {**result, "reason": f"{side.capitalize()} PIT run did not yield usable results"}
                if attempt == 1:
                    inventories[side] = mutants
                elif any(observation[field] != result[side][0][field] for field in ("scopeSha256", "outcomeSha256")):
                    return {**result, "verdict": "flaky", "reason": f"{side.capitalize()} PIT results changed across runs"}
    original, current = inventories["baseline"], inventories["candidate"]
    before, after = result["baseline"][0], result["candidate"][0]
    if before["scopeSha256"] != after["scopeSha256"]:
        return {**result, "reason": "PIT mutation scopes differ", "missingCount": len(original.keys() - current.keys()),
                "addedCount": len(current.keys() - original.keys())}
    if not before["killed"]:
        return {**result, "reason": "The reviewed tests must kill at least one mutation"}
    lost, examples = compare_mutations(original, current)
    return {**result, "verdict": "failed" if lost else "passed", "lostCount": lost, "lostMutants": examples,
            "preservedCount": before["killed"] - lost}


def _verify_architecture(check, plan, run, scratch, overlay, command, checkout):
    label = f"{check['id']}-1"
    reviewed, evaluated, candidate = (scratch / name for name in ("reviewed-store", "evaluated-store", "candidate"))
    reviewed.mkdir()
    files = _architecture_files(Path(plan["project"]), check)
    directory = Path(check["violationStore"])
    expected = {path.name: digest for name, digest in plan["inputSha256"].items()
                if (path := Path(name)).parent == directory}
    copied = {}
    for name, source in files.items():
        destination = reviewed / name
        shutil.copyfile(source, destination)
        copied[name] = _file_hash(destination)
    if copied != expected:
        raise VerificationError("ArchUnit violation store changed after planning")
    shutil.copytree(reviewed, evaluated)
    checkout(plan["head"], candidate, overlay, plan["changedFiles"])
    observation = _observe(check, candidate, run, label, command,
                           env={**os.environ, "VERIFIER_ARCHUNIT_STORE": str(evaluated)})
    observation.pop("_tests", None)
    evidence = run / label
    try:
        observation["resolvedViolations"] = resolved_violations(reviewed, evaluated)
        evaluated.rename(evidence / evaluated.name)
    except (OSError, ValueError) as error:
        if observation["verdict"] == "passed":
            observation.update(verdict="inconclusive", reason=str(error))
    reviewed.rename(evidence / reviewed.name)
    return {"verdict": observation["verdict"], "attempts": [observation]}


def _verify_service_compatibility(check, plan, run, scratch, overlay, checkout):
    from .service_compatibility import compare_openapi, plan_edge, verify_matrix

    revisions = {"baseline": plan["base"], "candidate": plan["head"]}
    evidence = run / check["id"]
    evidence.mkdir()
    timeout = check.get("timeoutSeconds", 300)
    deadline = time.monotonic() + timeout

    def before_pair():
        _cancelled(run)
        if time.monotonic() >= deadline:
            raise VerificationError("Service compatibility time budget expired")

    def snapshot_side(side, destination):
        if side == "baseline":
            checkout(revisions[side], destination)
        else:
            checkout(revisions[side], destination, overlay, plan["changedFiles"])

    baseline, candidate = scratch / "base-spec", scratch / "current-spec"
    snapshot_side("baseline", baseline)
    snapshot_side("candidate", candidate)
    edge, scenario = plan_edge(candidate, check)
    if edge != plan["serviceEdges"][check["id"]]:
        raise VerificationError("The reviewed registry edge changed after planning")
    before_pair()
    specs = {"baseline": _inside(baseline, check["openapi"]), "candidate": _inside(candidate, check["openapi"])}
    def run_oasdiff(command, output, env):
        before_pair()
        return _execute(command, scratch, evidence, run, deadline - time.monotonic(), env=env, output=output)

    schema = compare_openapi(specs, evidence, run_oasdiff)
    pairs = verify_matrix(check, scenario, evidence, revisions, snapshot_side, before_pair,
                          lambda: _attempt_directory(scratch, plan.get("keepFailedCheckouts")))
    _cancelled(run)
    verdicts = {item["verdict"] for item in pairs}
    verdict = "inconclusive"
    if schema["verdict"] == "failed" or (pairs[0]["verdict"] == "passed" and "failed" in verdicts):
        verdict = "failed"
    elif schema["verdict"] == "passed" and verdicts == {"passed"}:
        verdict = "passed"
    return {"verdict": verdict, "edge": edge, "schema": schema, "pairs": pairs, "evidence": check["id"]}


def _verify_counterexample(check, plan, run, scratch, overlay, command, replay_command, checkout):
    check_id = check["id"]
    candidate = scratch / "generate"
    checkout(plan["head"], candidate, overlay, plan["changedFiles"])
    path = _inside(candidate, check["counterexample"])
    if path.exists() or path.is_symlink():
        raise VerificationError("Counterexample path already exists before generation")
    generation = _observe({**check, "kind": "regression", "test": check["property"]}, candidate, run,
                          f"{check_id}-generate", command)
    result = {"verdict": "inconclusive", "generation": generation}
    if generation["verdict"] == "passed" and not (path.exists() or path.is_symlink()):
        return {**result, "verdict": "passed"}
    if generation["verdict"] != "expected_failure":
        return {**result, "reason": "Expected one passing property or a matching assertion failure"}
    try:
        path = _inside(candidate, check["counterexample"])
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16 * 1024:
            raise VerificationError("Missing or invalid bounded counterexample artifact")
        data = read_json(path)
        if not isinstance(data.get("seed"), str) or not data["seed"].strip() or len(data["seed"]) > 120:
            raise VerificationError("The counterexample has no usable seed")
        if (set(data) != {"property", "input", "seed", "tool", "version"} or data["property"] != check["property"]
                or any(not isinstance(data[key], str) or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,80}", data[key])
                       for key in ("tool", "version"))):
            raise VerificationError("The counterexample must identify the configured property, tool and version")
    except (OSError, ValueError) as error:
        return {**result, "reason": str(error)}
    artifact = run / generation["evidence"] / "counterexample.json"
    write_json(artifact, data)
    replay_check = {**check, "kind": "regression", "test": check["replayTest"]}
    result.update(counterexample=data, replayArtifact=artifact.relative_to(run).as_posix(),
                  replayCommand=replay_command, replays={})
    for side, revision in (("baseline", plan["base"]), ("candidate", plan["head"])):
        _cancelled(run)
        directory = scratch / side
        if side == "baseline":
            checkout(revision, directory)
        else:
            checkout(revision, directory, overlay, plan["changedFiles"])
        input_path = scratch / f"{side}-counterexample.json"
        write_json(input_path, data)
        replay = _observe(replay_check, directory, run, f"{check_id}-{side}-replay", replay_command,
                          env={**os.environ, "VERIFIER_COUNTEREXAMPLE": str(input_path)})
        result["replays"][side] = {**replay, "revision": revision}
    before, after = (result["replays"][side]["verdict"] for side in ("baseline", "candidate"))
    if after != "expected_failure":
        return {**result, "reason": "The saved counterexample did not reproduce the matching candidate assertion"}
    if before not in {"passed", "expected_failure"}:
        return {**result, "reason": "The baseline replay did not yield a usable verdict"}
    return {**result, "verdict": "failed", "reproduction": "introduced" if before == "passed" else "pre-existing"}


def _verify_migration(check, plan, run, scratch, overlay, command, checkout):
    from .migration_verification import PHASES, disposable_database, migration_state

    evidence = run / check["id"]
    evidence.mkdir()
    result = {"verdict": "inconclusive", "phases": [], "evidence": check["id"]}

    def record(state):
        result["cleanup"] = state["cleanup"]
        write_json(evidence / "database.json", state)

    try:
        with disposable_database(lambda: _cancelled(run), record) as env:
            for phase in PHASES:
                _cancelled(run)
                path = scratch / phase
                if phase in {"baseline", "baseline-client"}:
                    checkout(plan["base"], path)
                else:
                    checkout(plan["head"], path, overlay, plan["changedFiles"])
                summary = _inside(path, check["schemaReport"])
                if summary.exists() or summary.is_symlink():
                    raise VerificationError("Migration schema report exists before the phase")
                observation = _observe(check, path, run, f"{check['id']}-{phase}", command,
                                       env={**env, "VERIFIER_MIGRATION_PHASE": phase})
                observation.pop("_tests", None)
                result["phases"].append({"phase": phase, **observation})
                if phase in {"baseline", "upgrade"} and observation["verdict"] != "passed":
                    break
                if phase in {"baseline", "upgrade"}:
                    summary = _inside(path, check["schemaReport"])
                    if summary.is_symlink() or not summary.is_file() or summary.stat().st_size > 16 * 1024:
                        raise VerificationError("Missing or invalid migration schema report")
                    state = migration_state(read_json(summary))
                    result[phase] = state
                    write_json(evidence / f"{phase}.json", state)
                    if phase == "baseline" and (state["version"] != check["baselineVersion"]
                                                or not any(state["rows"].values())
                                                or not all(state["invariants"].values())):
                        break
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return {**result, "reason": str(error)}
    before, after = result.get("baseline"), result.get("upgrade")
    if before is None or before["version"] != check["baselineVersion"] or not any(before["rows"].values()) \
            or not all(before["invariants"].values()):
        return {**result, "reason": "The populated baseline was not established"}
    verdicts = {phase["verdict"] for phase in result["phases"]}
    if "failed" in verdicts:
        return {**result, "verdict": "failed"}
    if after is not None and (after["version"] != check["candidateVersion"] or before["rows"] != after["rows"]
                              or before["invariants"] != after["invariants"]):
        return {**result, "verdict": "failed", "reason": "Schema version, row counts or invariants differ"}
    if len(result["phases"]) == len(PHASES) and verdicts == {"passed"} and result["cleanup"] == "removed":
        result["verdict"] = "passed"
    return result


def _verify(check, plan, run, scratch, *, overlay, checkout):
    check_id = check["id"]
    changed = plan["changedFiles"]
    kind = check["kind"]
    if kind == "concurrency":
        from injector_core.runtime import prepare
        from .inventory_concurrency import InventoryObservation

        candidate = scratch / "candidate"
        checkout(plan["head"], candidate, overlay, changed)
        observation = InventoryObservation(check["workload"], check.get("timeoutSeconds", 300), lambda: _cancelled(run))

        def checkpoint(event):
            if event["phase"] in {"planned", "starting", "waiting", "ready", "observing", "reused"}:
                _cancelled(run)

        result = prepare(candidate, check["target"], check["profile"], registry=check["registry"],
                         observation=observation, emit=checkpoint, checkout_source=Path(plan["project"]))
        evidence = run / check_id
        evidence.mkdir()
        write_json(evidence / "history.json", result)
        return {**result, "evidence": check_id}
    if kind == "service-compatibility":
        return _verify_service_compatibility(check, plan, run, scratch, overlay, checkout)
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
                              registry=check["registry"], emit=before_side, checkout_source=Path(plan["project"]))
        _cancelled(run)
        if time.monotonic() >= deadline:
            return {"verdict": "inconclusive", "reason": "Scenario exceeded its time budget", "evidence": check_id}
        verdict = "passed" if report.get("verdict") == "PASS" else (
            "failed" if report.get("verdict") == "FAIL" else "inconclusive")
        return {"verdict": verdict, "evidence": check_id, "cases": [
            {"scenario": case["scenario"], "verdict": case["verdict"]} for case in report.get("cases", [])
        ]}
    platform = "windows" if os.name == "nt" else "posix"
    command = check["command"][platform]
    if kind == "migration":
        return _verify_migration(check, plan, run, scratch, overlay, command, checkout)
    if kind == "counterexample":
        return _verify_counterexample(check, plan, run, scratch, overlay, command, check["replayCommand"][platform], checkout)
    if kind == "test-preservation":
        return _verify_preservation(check, plan, run, scratch, overlay, command, checkout)
    if kind == "mutation-preservation":
        return _verify_mutation_preservation(check, plan, run, scratch, overlay, command, checkout)
    if kind == "regression":
        return _verify_regression(check, plan, run, scratch, overlay, command, checkout)
    if kind == "architecture":
        return _verify_architecture(check, plan, run, scratch, overlay, command, checkout)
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
        if not plan.get("keepFailedCheckouts"):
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
    if plan["state"] != "queued":
        return _current_verdict(plan, run)
    plan.update(state="running", results=[])
    write_json(run / "worker.json", {"pid": os.getpid(), "created": psutil.Process().create_time()})
    write_json(report_path, plan)
    budget = RUN_DEADLINE.set(time.monotonic() + (plan.get("deadlineAt", time.time()) - time.time()))
    try:
        if plan.get("evidenceVersion") != EVIDENCE_VERSION:
            raise VerificationError("The verifier changed after this run was queued. Start a new run.")
        checks, _, _, digest, _ = load_policy(Path(plan["policy"]))
        if digest != plan["policySha256"]:
            raise VerificationError("Policy changed after planning. Start a new run.")
        by_id = {check["id"]: check for check in checks}
        selected = [by_id[item["id"]] for item in plan["checks"]]
        if [check_descriptor(check) for check in selected] != plan["checks"]:
            raise VerificationError("Planned checkout scopes do not match the policy. Start a new run.")
        project = Path(plan["project"])
        if any(check.get("sparseCheckout") for check in selected):
            plan["sparseGit"] = _sparse_git(project)
        if issues := _missing_execution_inputs(selected):
            plan.update(state="blocked", verdict="inconclusive", reasonCode="missing_execution_input",
                        reason="Required execution inputs are missing", issues=issues)
            write_json(report_path, plan)
            return plan
        plan.pop("issues", None)
        plan["executionInputs"] = fingerprint(run, selected)
        if _verification_inputs(Path(plan["project"]), selected) != plan.get("inputSha256"):
            raise VerificationError("Verification inputs changed after planning. Start a new run.")
        _cancelled(run)
        checkout = _checkout_runner(project)
        changed = plan.get("scopeChangedPaths", ())
        for item in plan["checks"]:
            _cancelled(run)
            check = by_id[item["id"]]
            started = time.monotonic()
            plan["activeCheck"] = {"id": check["id"], "kind": check["kind"], "startedAt": time.time()}
            write_json(report_path, plan)
            checkout_count = 0
            checkout_seconds = 0.0
            retained = []
            keep_failed = plan.get("keepFailedCheckouts")

            def timed_checkout(revision, path, overlay=None, changes=()):
                nonlocal checkout_count, checkout_seconds
                checkout_count += 1
                checkout_started = time.monotonic()
                try:
                    checkout(revision, path, overlay, changes, check=check)
                    if keep_failed:
                        retained.append({"path": path.relative_to(run).as_posix(), "revision": revision})
                finally:
                    checkout_seconds += time.monotonic() - checkout_started

            with ExitStack() as cleanup:
                if keep_failed:
                    step = Path(tempfile.mkdtemp(prefix="check-", dir=run))
                    cleanup.callback(shutil.rmtree, step)
                else:
                    step = Path(cleanup.enter_context(tempfile.TemporaryDirectory(prefix="check-", dir=run)))
                try:
                    result = _verify(check, plan, run, step, overlay=run / "inputs", checkout=timed_checkout)
                except RunBudgetExceeded:
                    result = {"verdict": "inconclusive", "reason": "Run time budget expired"}
                except PreflightError as error:
                    result = {"verdict": "inconclusive", "reason": str(error), "issues": [error.issue]}
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    result = {"verdict": "inconclusive", "reason": str(error), **(
                        {"evidence": item["id"]} if check["kind"] == "scenario" and (run / item["id"]).is_dir() else {})}
                preserve = retained and result["verdict"] not in {"passed", "proved"}
                if preserve:
                    result["retainedCheckouts"] = retained
                if directories := check.get("sparseCheckout"):
                    outside = sorted(name for name in changed if not in_checkout_scope(name, directories))
                    result["outsideSparseCheckout"] = {"count": len(outside), "paths": outside[:50]}
                plan["results"].append({**item, **result, "timing": {
                    "elapsedSeconds": round(time.monotonic() - started, 3),
                    "checkoutCount": checkout_count,
                    "checkoutSeconds": round(checkout_seconds, 3),
                }})
                plan.pop("activeCheck", None)
                write_json(report_path, plan)
                if preserve:
                    cleanup.pop_all()
            _cancelled(run)
        # Publish the cutoff before checking for requests accepted during result collection.
        (run / ".finalizing").touch()
        _cancelled(run)
        plan.update(state="complete", **summarize_results(plan))
    except (Cancelled, KeyboardInterrupt):
        plan.update(state="cancelled", verdict="inconclusive")
    except RunBudgetExceeded:
        plan.update(state="blocked", verdict="inconclusive", reasonCode="run_timeout", reason="Run time budget expired")
    except PreflightError as error:
        plan.update(blocked_result(error), verdict="inconclusive")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        plan.update(state="blocked", verdict="inconclusive", reason=str(error))
    finally:
        RUN_DEADLINE.reset(budget)
        plan.pop("activeCheck", None)
        shutil.rmtree(run / "inputs", ignore_errors=True)
    write_json(report_path, plan)
    return _current_verdict(plan, run)


def prepare_run(storage, plan, *, save_inputs=False, keep_failed_checkouts=False):
    run = storage / uuid4().hex
    run.mkdir(parents=True, mode=0o700)
    timeout = plan["runTimeoutSeconds"]
    modes = {"sparse" if "sparseCheckout" in check else "full" for check in plan["checks"]}
    report = {**plan, "state": "queued", "runId": run.name, "evidencePath": str(run),
              "deadlineAt": time.time() + timeout, "checkoutMode": "mixed" if len(modes) > 1 else next(iter(modes))}
    if keep_failed_checkouts:
        report["keepFailedCheckouts"] = True
    started = time.monotonic()
    budget = RUN_DEADLINE.set(started + timeout)
    try:
        create_key(run)
        changed, candidate = snapshot(plan, run / "inputs", save_all=save_inputs)
        snapshot_seconds = round(time.monotonic() - started, 3)
        if plan.get("affectedSelection") and not plan["impact"]["fallback"]:
            project = Path(plan["project"])
            if sorted(_impact_paths(project, plan["base"], plan["head"], changed)) != plan["impact"]["changedPaths"]:
                raise VerificationError("Changed paths moved during planning. Start a new affected run.")
        report.update(changedFiles=changed, candidateSha256=candidate, candidateSnapshotSeconds=snapshot_seconds)
        if any(check.get("sparseCheckout") for check in plan["checks"]):
            paths = sorted(_impact_paths(Path(plan["project"]), plan["base"], plan["head"], changed))
            report.update(scopeChangedPaths=paths, checkoutCoverage=checkout_coverage(paths, plan["checks"]))
        if save_inputs:
            report["candidateInputs"] = {"archive": "candidate-inputs.zip", "deleted": [
                name for name in changed if not (run / "inputs" / name).is_file()
            ]}
            shutil.make_archive(str(run / "candidate-inputs"), "zip", run / "inputs")
        _remaining_budget()
    except RunBudgetExceeded:
        shutil.rmtree(run / "inputs", ignore_errors=True)
        report.update(state="blocked", verdict="inconclusive", reasonCode="run_timeout", reason="Run time budget expired")
    except (OSError, ValueError, subprocess.SubprocessError):
        shutil.rmtree(run, ignore_errors=True)
        raise
    finally:
        RUN_DEADLINE.reset(budget)
    try:
        index_run(run, plan["project"], plan["policy"])
        write_json(run / "report.json", report)
    except (OSError, ValueError):
        shutil.rmtree(run, ignore_errors=True)
        raise
    return run


def start_run(storage, plan, *, keep_failed_checkouts=False):
    run = prepare_run(storage, plan, keep_failed_checkouts=keep_failed_checkouts)
    prepared = read_json(run / "report.json")
    if prepared["state"] != "queued":
        return prepared
    try:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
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
    return _current_verdict(read_json(run / "report.json"), run)


def _read_report(run, project, policy):
    path = run / "report.json"
    if path.resolve() != path or not path.is_file():
        raise VerificationError("Unknown verification run")
    report = read_json(path)
    if report.get("project") != str(project) or report.get("policy") != str(policy):
        raise VerificationError("Unknown verification run")
    validate_record(report, run.name, EVIDENCE_VERSION)
    return report


def list_runs(storage, project, policy, limit=10):
    """Discover recent run IDs without launching Git or treating saved verdicts as current."""
    if not 1 <= limit <= 50:
        raise VerificationError("Select a run limit from 1 to 50")
    runs = []
    for updated, run, _ in scoped_runs(storage, project, policy, read_json):
        try:
            report = _read_report(run, project, policy)
        except (OSError, ValueError, RuntimeError):
            # Unreadable reports cannot establish checkout and policy scope.
            continue
        if len(runs) == limit:
            return {"schemaVersion": 1, "runs": runs, "hasMore": True}
        runs.append({"runId": run.name, "updatedAt": updated / 1_000_000_000,
                     "recordedState": report["state"], "base": report.get("base"), "head": report.get("head"),
                     "claimId": report.get("claimId"), "checks": [item["id"] for item in report["checks"]],
                     "completedChecks": len(report.get("results", []))})
    return {"schemaVersion": 1, "runs": runs, "hasMore": False}


def prune_runs(storage, project, policy, older_than_days, *, confirm=False):
    if not 1 <= older_than_days <= 36500:
        raise VerificationError("Select a retention age from 1 to 36500 days")
    cutoff = time.time_ns() - older_than_days * 86400 * 1_000_000_000
    removed, candidates = [], []
    for updated, run, entry in scoped_runs(storage, project, policy, read_json):
        if updated >= cutoff:
            continue
        try:
            report = _read_report(run, project, policy)
        except (OSError, ValueError, RuntimeError):
            continue
        if report["state"] not in {"complete", "blocked", "cancelled"}:
            continue
        candidates.append(run.name)
        if confirm:
            if run.resolve() != run or run.parent != storage:
                raise VerificationError("Run evidence directory is outside the selected storage")
            shutil.rmtree(run)
            entry.unlink(missing_ok=True)
            removed.append(run.name)
    return {"schemaVersion": 1, "preview": not confirm, "olderThanDays": older_than_days,
            "runIds": candidates, "removedRunIds": removed}


def get_run(storage, run_id, project, policy, *, cancel=False, wait_ms=0):
    if not re.fullmatch("[0-9a-f]{32}", run_id):
        raise VerificationError("Invalid verification run ID")
    run = storage / run_id
    deadline = time.monotonic() + min(max(wait_ms, 0), 20000) / 1000
    while True:
        report = _read_report(run, project, policy)
        if report["state"] not in {"queued", "running"}:
            return _current_verdict(report, run)
        try:
            worker = read_json(run / "worker.json")
            if type(worker.get("pid")) is not int or worker["pid"] <= 0 or type(worker.get("created")) not in (int, float):
                raise InvalidEvidence("Invalid worker record")
            proc = psutil.Process(worker["pid"])
            if proc.create_time() != worker["created"] or proc.status() == psutil.STATUS_ZOMBIE:
                raise psutil.NoSuchProcess(worker["pid"])
        except (psutil.NoSuchProcess, FileNotFoundError):
            report = _read_report(run, project, policy)
            if report["state"] in {"queued", "running"}:
                report.update(state="blocked", verdict="inconclusive", reason="Worker exited. See worker.log.")
            return _current_verdict(report, run)
        except psutil.AccessDenied as error:
            raise VerificationError("Cannot verify the worker identity") from error
        if cancel:
            (run / "cancel").touch()
            if (run / ".finalizing").exists():
                return _current_verdict(_read_report(run, project, policy), run)
            return {**report, "cancelRequested": True}
        if time.monotonic() >= deadline:
            return report
        time.sleep(0.2)


def gate_run(storage, run_id, project, policy, *, claim_id=None, base=None):
    report = get_run(storage, run_id, project, policy)
    decision = check_completion(report, claim_id)
    if base is not None:
        expected = _resolve_base(project, base)
        decision.update(base=report.get("base"), expectedBase=expected)
        if report.get("base") != expected:
            decision.update(verdict="needs_attention", reason="Run baseline differs from the requested commit")
    return decision


def storage_root():
    return Path(os.environ.get("INJECTOR_VERIFIER_DATA", ROOT / ".local" / "cv")).resolve()
