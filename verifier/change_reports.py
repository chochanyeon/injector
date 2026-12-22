"""Evaluate fresh JUnit and PIT reports from a single verification attempt."""
from collections import Counter, defaultdict
import hashlib
import json
import xml.etree.ElementTree as ET


MAX_REPORT_BYTES = 16 * 1024 * 1024
ASSERTION_TYPES = {"AssertionError", "AssertionFailedError", "ComparisonFailure", "MultipleFailuresError"}
SKIPPED_STATES = {"skipped", "disabled", "notrun", "not_run", "not-run", "ignored", "suppressed"}


def _skipped(case):
    return case.find("skipped") is not None or any(
        case.get(attribute, "").strip().lower() in SKIPPED_STATES for attribute in ("status", "result"))


def evaluate_reports(check, checkout, evidence, code):
    paired = check["kind"] == "mutation-preservation"
    mutation = paired or check["kind"] == "mutation"
    reports = _xml_reports(checkout, check["reports"], evidence, mutation)
    if mutation:
        return _mutation_results(reports, code, paired)
    inventory = defaultdict(Counter) if check["kind"] == "test-preservation" else None
    cases = _test_results(reports, inventory)
    result = _observed_test(check, cases, code)
    if inventory is not None:
        result.pop("_tests", None)
        result["_inventory"] = inventory
    if check["kind"] == "architecture":
        result["architectureFailures"] = [
            {"test": name, "message": message[:4096]}
            for name, entries in sorted(cases.items()) for status, message, _ in entries
            if status in {"failure", "error"}
        ][:50]
        if result["verdict"] == "passed" and any(status == "skipped" for entries in cases.values()
                                                for status, _, _ in entries):
            result.update(verdict="inconclusive", reason="The architecture reports include skipped tests")
    return result


def _xml_reports(checkout, patterns, evidence, mutation):
    # Overlapping patterns can share a report. Parse, archive and count each file once.
    files = defaultdict(set)
    for pattern in patterns:
        matches = [path for path in checkout.glob(pattern) if path.is_file()]
        if not matches:
            raise ValueError(f"No XML reports matched {pattern}")
        for path in matches:
            files[path].add(pattern)
    missing = set(patterns)
    for index, path in enumerate(sorted(files)):
        if not path.resolve().is_relative_to(checkout) or path.stat().st_size > MAX_REPORT_BYTES:
            raise ValueError(f"Invalid XML report: {path.name}")
        source = path.read_bytes()
        (evidence / f"report-{index}.xml").write_bytes(source)
        try:
            root = ET.fromstring(source)
        except (ET.ParseError, LookupError) as error:
            raise ValueError(f"Invalid XML report {path.name}: {error}") from error
        if mutation:
            executed = root.find("mutation") is not None
        else:
            executed = any(not _skipped(case) for case in root.iter("testcase"))
        if executed:
            missing.difference_update(files[path])
        yield path.parent.relative_to(checkout).as_posix(), root
    if missing:
        required = "mutations" if mutation else "executed tests"
        raise ValueError(f"No {required} for report patterns: {', '.join(sorted(missing))}")


def _test_results(reports, inventory):
    cases = defaultdict(list)
    for directory, root in reports:
        if root.tag not in {"testsuite", "testsuites"}:
            raise ValueError("Expected JUnit XML")
        _validate_junit_totals(root)
        for case in root.iter("testcase"):
            name = f"{case.get('classname', '')}#{case.get('name', '')}"
            result = "skipped" if _skipped(case) else "passed"
            message, failure_type = "", ""
            for tag in ("error", "failure", "skipped"):
                if (detail := case.find(tag)) is not None:
                    result = tag
                    message = detail.get("message", "")
                    failure_type = detail.get("type", "").rsplit(".", 1)[-1]
                    break
            if any(child.tag in {"flakyFailure", "flakyError", "rerunFailure", "rerunError"} for child in case):
                result = "flaky"
            if inventory is not None:
                if not case.get("name", "").strip():
                    raise ValueError("Test preservation requires named JUnit cases")
                inventory[directory, case.get("classname", ""), case.get("name")][result] += 1
            cases[name].append((result, message, failure_type))
    return cases


def _validate_junit_totals(root):
    for suite in root.iter():
        if suite.tag not in {"testsuite", "testsuites"}:
            continue
        cases = list(suite.iter("testcase"))
        observed = {"tests": len(cases), "skipped": sum(_skipped(case) for case in cases),
                    "disabled": sum(_skipped(case) for case in cases)}
        for attribute, tags in (("failures", ("failure", "flakyFailure", "rerunFailure")),
                                ("errors", ("error", "flakyError", "rerunError"))):
            observed[attribute] = sum(any(case.find(tag) is not None for tag in tags) for case in cases)
        for attribute, actual in observed.items():
            declared = suite.get(attribute)
            if declared is None:
                continue
            try:
                count = int(declared)
            except ValueError:
                raise ValueError(f"Invalid JUnit {attribute} total") from None
            if count < 0:
                raise ValueError(f"Invalid JUnit {attribute} total")
            if count > actual:
                raise ValueError(f"JUnit {attribute} total exceeds the recorded test cases")
            if attribute == "tests" and count != actual:
                raise ValueError("JUnit tests total differs from the recorded test cases")


def _observed_test(check, cases, code):
    flaky = sorted(name for name, entries in cases.items() if any(entry[0] == "flaky" for entry in entries))
    if flaky:
        return {"verdict": "flaky", "flakyTests": flaky[:50]}
    failures = {name for name, entries in cases.items() if any(entry[0] in {"error", "failure"} for entry in entries)}
    if check["kind"] != "regression":
        executed = sum(entry[0] != "skipped" for entries in cases.values() for entry in entries)
        verdict = "inconclusive"
        if failures and code != 0:
            verdict = "failed"
        elif not failures and code == 0 and executed:
            verdict = "passed"
        observations = {name: entries[0][0] for name, entries in cases.items() if len(entries) == 1}
        return {"verdict": verdict, "executed": executed, "failedTests": sorted(failures)[:50], "_tests": observations}
    test = check["test"]
    class_name, _, method = test.rpartition("#")
    # Gradle's JUnit writer can append an empty parameter list to a method name.
    names = [test, test + "()"] if class_name and method.replace("$", "_").isidentifier() else [test]
    observed = [(name, entry) for name in names for entry in cases.get(name, [])]
    if len(observed) != 1:
        return {"verdict": "inconclusive", "reason": "Expected exactly one matching regression test"}
    name, (result, message, failure_type) = observed[0]
    matched = result == "failure" and failure_type in ASSERTION_TYPES and check["failureContains"] in message
    verdict = "inconclusive"
    if matched and code != 0 and failures == {name}:
        verdict = "expected_failure"
    elif result == "passed" and code == 0 and not failures:
        verdict = "passed"
    return {"verdict": verdict, "test": test, "observation": result, "assertionMatched": matched,
            **({"reportedTest": name} if name != test else {})}


def _mutation_results(reports, code, paired):
    total = gaps = errors = 0
    examples, error_examples = [], []
    outcomes, scopes = {}, []
    for directory, root in reports:
        if root.tag != "mutations":
            raise ValueError("Expected PIT mutations.xml")
        if paired:
            scopes.append((directory, root.get("partial", "")))
        for mutant in root.iterfind("mutation"):
            total += 1
            status = mutant.get("status")
            if paired:
                key = _mutation_identity(directory, mutant)
                if key in outcomes:
                    raise ValueError("Duplicate PIT mutation identity")
                outcomes[key] = status
            if status == "KILLED":
                continue
            if status in {"SURVIVED", "NO_COVERAGE"}:
                gaps += 1
                samples = examples
            else:
                errors += 1
                samples = error_examples
            if len(samples) < 50:
                samples.append(dict(status=status, className=mutant.findtext("mutatedClass"),
                                    line=mutant.findtext("lineNumber"), mutation=mutant.findtext("description")))
    verdict = "inconclusive"
    if total and not errors:
        if gaps and not paired:
            verdict = "gaps_found"
        elif code == 0:
            verdict = "passed"
    result = {"verdict": verdict, "mutations": total, "gaps": gaps, "examples": examples,
              "executionErrors": errors, "errorExamples": error_examples}
    if paired:
        result.update(killed=total - errors - gaps, _mutants=outcomes,
                      scopeSha256=_digest((sorted(scopes), sorted(outcomes))),
                      outcomeSha256=_digest(sorted(outcomes.items())))
    return result


def _digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def _mutation_identity(directory, mutant):
    fields = ("sourceFile", "mutatedClass", "mutatedMethod", "methodDescription", "mutator")
    values = []
    for field in fields:
        nodes = mutant.findall(field)
        if len(nodes) != 1 or not (value := (nodes[0].text or "").strip()):
            raise ValueError("Incomplete or ambiguous PIT mutation identity")
        values.append(value)
    if len(mutant.findall("indexes")) != 1:
        raise ValueError("Incomplete or ambiguous PIT mutation identity")
    try:
        indexes = tuple(sorted(int(index.text) for index in mutant.findall("indexes/index")))
    except (TypeError, ValueError):
        raise ValueError("Invalid PIT instruction index") from None
    if not indexes or indexes[0] < 0 or len(set(indexes)) != len(indexes):
        raise ValueError("Incomplete or ambiguous PIT mutation identity")
    return (directory, *values, indexes)


def compare_mutations(original, current):
    lost = [key for key in sorted(original.keys() & current.keys())
            if original[key] == "KILLED" and current[key] != "KILLED"]
    fields = ("directory", "sourceFile", "className", "method", "descriptor", "mutator", "indexes")
    return len(lost), [dict(zip(fields, key), candidateStatus=current[key]) for key in lost[:50]]
