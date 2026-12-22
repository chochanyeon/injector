import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
INJECTOR = ROOT / "injector.py"


def sparse_git_available(project):
    from verifier.change_verification import PreflightError, _sparse_git

    try:
        _sparse_git(project)
    except PreflightError:
        return False
    return True


FIXTURE = """\
import os
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

mode = sys.argv[1]
report = Path("output.xml")
if mode == "crash" and Path("orders.txt").read_text().strip() == "2":
    raise SystemExit(42)
if mode.startswith("coupon-"):
    behavior = Path("orders.txt").read_text().strip()
    generating = mode == "coupon-generate"
    fails = behavior in ("1", "missing-seed", "unstable") if generating else behavior == "1"
    if generating and fails:
        artifact = {"property": "Coupon#appliesOnce", "seed": "424242", "tool": "jqwik",
                    "version": "1.9.3", "input": [1, 1]}
        if behavior == "missing-seed":
            artifact.pop("seed")
        Path("sample.json").write_text(json.dumps(artifact))
    if not generating:
        artifact = json.loads(Path(os.environ["VERIFIER_COUNTEREXAMPLE"]).read_text())
        assert artifact["input"] == [1, 1]
    suite = ET.Element("testsuite")
    case = ET.SubElement(suite, "testcase", classname="Coupon", name="appliesOnce" if generating else "replay")
    if fails:
        ET.SubElement(case, "failure", type="AssertionError", message="coupon-applied-twice")
    ET.ElementTree(suite).write(report)
    raise SystemExit(fails)
if mode == "mutation":
    report.write_text('<mutations><mutation status="SURVIVED"><mutatedClass>Order</mutatedClass>'
                      '<lineNumber>7</lineNumber><description>changed limit</description></mutation></mutations>')
    raise SystemExit(0)
if mode == "mutation-pair":
    assert Path("orders.txt").read_text().strip() == "1"
    xml = Path("mutation-test.xml").read_text()
    if xml == "compile error":
        raise SystemExit(2)
    if xml.startswith("flaky:"):
        counter = Path(os.environ["VERIFIER_TEST_COUNTER"])
        xml = xml.removeprefix("flaky:")
        if counter.exists():
            xml = xml.replace("KILLED", "SURVIVED")
        counter.touch()
    report.write_text(xml)
    raise SystemExit(0)
if mode == "architecture":
    store = Path(os.environ["VERIFIER_ARCHUNIT_STORE"])
    rules = store / "stored.rules"
    violations = store / "forbidden-rule"
    assert rules.read_text() == "forbidden=forbidden-rule\\n"
    assert "Legacy" in violations.read_text()
    case = Path("orders.txt").read_text()
    suite = ET.Element("testsuite")
    test = ET.SubElement(suite, "testcase", classname="ArchitectureTest", name="dependencies")
    if case == "repair":
        violations.write_text("")
    if case == "unknown-rule":
        rules.write_text("new=forbidden-rule\\n")
    if case == "refreeze":
        violations.write_text("demo.orders.New -> demo.catalog.Catalog\\n")
    if case == "new-dependency":
        ET.SubElement(test, "failure", message="demo.orders.New depends on demo.catalog.Catalog")
    ET.ElementTree(suite).write(report)
    raise SystemExit(test.find("failure") is not None)
if mode == "slow":
    from time import sleep
    sleep(60)
if mode == "context":
    ok = os.environ.get("VERIFIER_TEST_MODE") == "ready"
    case = "" if ok else "<failure/>"
    report.write_text(f'<testsuite><testcase classname="DependencyTest" name="accepts">{case}</testcase></testsuite>')
    raise SystemExit(not ok)
if mode == "modules":
    count = int(Path("orders.txt").read_text())
    for module, copies in (("orders", count), ("other", 3 - count)):
        Path(module).mkdir()
        cases = '<testcase classname="OrderTest" name="unique"/>' * copies
        (Path(module) / report).write_text(f"<testsuite>{cases}</testsuite>")
    raise SystemExit(0)
from regression_test import check
count = int(Path("orders.txt").read_text())
if mode == "flaky":
    counter = Path(os.environ["VERIFIER_TEST_COUNTER"])
    count = 1 if counter.exists() else 2
    counter.touch()
suite = ET.Element("testsuite")
case = ET.SubElement(suite, "testcase", classname="OrderTest", name="unique")
try:
    check(count)
except AssertionError as error:
    ET.SubElement(case, "failure", type="java.lang.AssertionError", message=str(error))
ET.ElementTree(suite).write(report)
raise SystemExit(case.find("failure") is not None)
"""


def pit_mutant(status, index):
    return (f'<mutation status="{status}"><sourceFile>Order.java</sourceFile><mutatedClass>Order</mutatedClass>'
            '<mutatedMethod>count</mutatedMethod><methodDescription>()I</methodDescription>'
            '<mutator>PrimitiveReturnsMutator</mutator>'
            f'<indexes><index>{index}</index></indexes><lineNumber>7</lineNumber></mutation>')


@unittest.skipUnless(shutil.which("git"), "Git is required")
class ChangeVerificationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.project = self.root / "app"
        self.project.mkdir()
        self.policy = self.root / "policy.json"
        self.env = {
            **os.environ, "INJECTOR_VERIFIER_DATA": str(self.root / "reports"),
            "VERIFIER_TEST_COUNTER": str(self.root / "counter"),
        }
        self.git("init", "-q")
        self.git("config", "user.email", "test@local")
        self.git("config", "user.name", "Verifier Test")
        (self.project / ".gitignore").write_text("output.xml\n__pycache__/\n", encoding="utf-8")
        (self.project / "orders.txt").write_text("2", encoding="utf-8")
        (self.project / "runner.py").write_text(FIXTURE, encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "Baseline")
        self.base = self.git("rev-parse", "HEAD").strip()
        (self.project / "orders.txt").write_text("1", encoding="utf-8")
        (self.project / "regression_test.py").write_text(
            'def check(count):\n    assert count == 1, f"expected one order, got {count}"\n', encoding="utf-8")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.project), *args], text=True)

    def check(self, check_id, kind, mode, **fields):
        command = ["{python}", "runner.py", mode]
        return {"id": check_id, "kind": kind, "command": {"posix": command, "windows": command},
                "reports": ["output.xml"], **fields}

    def regression(self, mode="regression"):
        return self.check("order-fix", "regression", mode, testFiles=["regression_test.py"],
                          test="OrderTest#unique", failureContains="expected one order, got 2")

    def configure(self, *checks, claims=(), modules=None):
        self.policy.write_text(json.dumps({"schemaVersion": 1, "checks": checks, "claims": claims,
                                           "modules": modules or {}}), encoding="utf-8")

    def order_claim(self, *checks):
        return {"id": "order-once", "description": "Each order is created once.", "requiredChecks": list(checks)}

    def cli(self, action, *options):
        return [str(INJECTOR), "verify-change", action, "--project", str(self.project),
                "--policy", str(self.policy), *options]

    def run_cli(self, *options):
        result = subprocess.run([sys.executable, *self.cli("run", "--base", self.base, *options)],
                                env=self.env, capture_output=True, text=True, timeout=60)
        return result.returncode, json.loads(result.stdout)

    def status_cli(self, run):
        result = subprocess.run([sys.executable, *self.cli("status", run["runId"])],
                                env=self.env, capture_output=True, text=True, timeout=15)
        return result.returncode, json.loads(result.stdout)

    def test_counterexample_replays_and_requires_seed_and_reproduction(self):
        replay = self.check("replay", "test", "coupon-replay")["command"]
        self.configure(self.check("coupon", "counterexample", "coupon-generate", replayCommand=replay,
                                  property="Coupon#appliesOnce", replayTest="Coupon#replay",
                                  failureContains="coupon-applied-twice", counterexample="sample.json"))
        code, report = self.run_cli()
        self.assertEqual(code, 1, report)
        result = report["results"][0]
        self.assertEqual((result["verdict"], result["reproduction"]), ("failed", "introduced"))
        self.assertEqual(result["replays"]["baseline"]["verdict"], "passed")
        artifact = Path(report["evidencePath"]) / result["replayArtifact"]
        self.assertEqual(json.loads(artifact.read_bytes())["input"], [1, 1])
        self.assertFalse((self.project / "sample.json").exists())
        for behavior, reason in (("missing-seed", "seed"), ("unstable", "did not reproduce")):
            (self.project / "orders.txt").write_text(behavior, encoding="utf-8")
            code, report = self.run_cli()
            self.assertEqual(code, 1, report)
            result = report["results"][0]
            self.assertEqual(result["verdict"], "inconclusive")
            self.assertIn(reason, result["reason"])
        (self.project / "orders.txt").write_text("2", encoding="utf-8")
        code, report = self.run_cli()
        self.assertEqual(code, 0, report)
        self.assertEqual(self.preservation_gate(report)[0], 0)

    def test_regression_uses_the_same_test_in_both_snapshots_and_keeps_the_checkout_intact(self):
        self.configure(self.regression(), claims=[self.order_claim("order-fix")])
        status, report = self.run_cli("--claim-id", "order-once")
        self.assertEqual(status, 0, report)
        self.assertEqual(report["results"][0]["verdict"], "proved")
        self.assertEqual(report["claimVerdict"], "supported")
        self.assertEqual(report["results"][0]["baseline"]["verdict"], "expected_failure")
        self.assertEqual(report["results"][0]["candidate"]["verdict"], "passed")
        self.assertTrue((Path(report["evidencePath"]) / "order-fix-baseline/report-0.xml").is_file())
        self.assertFalse((self.project / "output.xml").exists())
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.base)
        self.assertEqual(report["changedFiles"], ["orders.txt", "regression_test.py"])

    def test_runner_crash_does_not_prove_reproduction_and_other_checks_keep_their_verdicts(self):
        self.configure(self.regression("crash"), self.check("mutation", "mutation", "mutation"),
                       self.check("repeat", "test", "flaky", repeat=2))
        status, report = self.run_cli()
        self.assertEqual(status, 1, report)
        self.assertEqual([check["verdict"] for check in report["results"]],
                         ["inconclusive", "gaps_found", "flaky"])
        self.assertEqual(report["results"][1]["attempts"][0]["examples"][0]["line"], "7")

    @unittest.skipUnless(os.name == "nt", "Windows may deny replacement while the report is open")
    def test_report_write_retries_a_transient_sharing_failure(self):
        from verifier.change_verification import read_json, write_json

        path = self.project / "report.json"
        write_json(path, {"state": "running"})
        original = Path.replace
        failures = 0

        def replace_once_blocked(temporary, destination):
            nonlocal failures
            if failures == 0:
                failures += 1
                raise PermissionError(13, "file in use")
            return original(temporary, destination)

        with patch.object(Path, "replace", replace_once_blocked):
            write_json(path, {"state": "complete"})
        self.assertEqual(read_json(path), {"state": "complete"})

    def test_identical_effective_inputs_cannot_prove_a_fix(self):
        (self.project / "orders.txt").write_text("2", encoding="utf-8")
        self.configure(self.regression("flaky"))
        status, report = self.run_cli()
        self.assertEqual(status, 1, report)
        self.assertEqual(report["results"][0]["verdict"], "inconclusive")
        self.assertIn("identical", report["results"][0]["reason"])
        self.assertFalse(Path(self.env["VERIFIER_TEST_COUNTER"]).exists())

    def test_status_qualifies_evidence_after_checkout_or_policy_changes(self):
        check = self.check("orders", "test", "dummy")
        self.configure(check)
        status, run = self.run_cli()
        self.assertEqual(status, 0, run)
        self.assertEqual(self.status_cli(run)[1]["currentness"], "current")
        runtime = self.project / "fixtures/.local/injector"
        runtime.mkdir(parents=True)
        (runtime / "runtime.lock").touch()
        self.assertEqual(self.status_cli(run)[1]["currentness"], "current")
        evidence = Path(run["evidencePath"]) / "report.json"
        saved = json.loads(evidence.read_text(encoding="utf-8"))
        evidence.write_text(json.dumps({**saved, "evidenceVersion": 4}), encoding="utf-8")
        old = self.status_cli(run)[1]
        self.assertIn("earlier evidence contract", old["currentnessReason"])
        self.assertEqual((old["verdict"], old["recordedVerdict"]), ("inconclusive", "supported"))
        evidence.write_text(json.dumps(saved), encoding="utf-8")
        (self.project / "orders.txt").write_text("2", encoding="utf-8")
        status, report = self.status_cli(run)
        self.assertEqual((status, report["currentness"], report["verdict"], report["recordedVerdict"]),
                         (1, "stale", "inconclusive", "supported"))
        self.assertEqual(report["checksVerdict"], "inconclusive")
        self.assertEqual(report["recordedChecksVerdict"], "supported")
        from verifier.change_verification import compact_status

        compact = compact_status(report)
        self.assertEqual((compact["checksVerdict"], compact["recordedChecksVerdict"]), ("inconclusive", "supported"))
        self.configure({**check, "timeoutSeconds": 20})
        self.assertIn("policy changed", self.status_cli(run)[1]["currentnessReason"])
        self.policy.unlink()
        self.assertEqual(self.status_cli(run)[1]["currentness"], "unknown")

    def test_archive_retains_uncommitted_files_and_deletions_on_request(self):
        (self.project / "receipt.txt").write_text("receipt", encoding="utf-8")
        self.git("add", "receipt.txt")
        self.git("commit", "-qm", "Add receipt")
        (self.project / "receipt.txt").unlink()
        self.configure(self.check("orders", "test", "dummy"))
        status, run = self.run_cli("--save-inputs")
        self.assertEqual(status, 0, run)
        self.assertEqual(run["candidateInputs"]["deleted"], ["receipt.txt"])
        archive = Path(run["evidencePath"]) / run["candidateInputs"]["archive"]
        with ZipFile(archive) as inputs:
            self.assertEqual(inputs.read("orders.txt"), b"1")
            self.assertIn("regression_test.py", inputs.namelist())
            self.assertNotIn("receipt.txt", inputs.namelist())

    def test_implicit_baseline_rejects_clean_checkout_already_in_upstream(self):
        self.git("add", ".")
        self.git("commit", "-qm", "Fix")
        branch = self.git("branch", "--show-current").strip()
        self.git("update-ref", f"refs/remotes/origin/{branch}", "HEAD")
        self.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
        self.git("config", f"branch.{branch}.remote", "origin")
        self.git("config", f"branch.{branch}.merge", f"refs/heads/{branch}")
        self.configure(self.regression())
        result = subprocess.run([sys.executable, *self.cli("plan")], env=self.env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 2)
        blocked = json.loads(result.stdout)
        self.assertEqual((blocked["state"], blocked["reasonCode"]), ("blocked", "comparison_base_required"))
        self.assertIn("earlier comparison commit", blocked["reason"])

    def test_regression_matches_gradle_empty_parentheses_without_accepting_ambiguous_cases(self):
        from verifier.change_reports import _observed_test

        test = "demo.parcel.PricingTest#includesHandlingAtThreshold"
        reported = test + "()"
        check = {"kind": "regression", "test": test, "failureContains": "handling fee"}
        failure = ("failure", "the handling fee is missing", "AssertionFailedError")
        result = _observed_test(check, {reported: [failure]}, 1)
        self.assertEqual((result["verdict"], result["reportedTest"]), ("expected_failure", reported))
        passed = ("passed", "", "")
        self.assertEqual(_observed_test(check, {reported: [passed]}, 0)["verdict"], "passed")
        for ambiguous in ({test: [passed], reported: [passed]}, {test + "(int)": [passed]}):
            self.assertEqual(_observed_test(check, ambiguous, 0)["verdict"], "inconclusive")

    def test_inconsistent_regression_is_flaky(self):
        self.configure(self.regression("flaky"))
        status, report = self.run_cli()
        self.assertEqual(status, 1, report)
        self.assertEqual(report["results"][0]["verdict"], "flaky")

    def replace_runner(self, xml, exit_code):
        (self.project / "runner.py").write_text(
            f"from pathlib import Path\nPath('output.xml').write_text({xml!r})\nraise SystemExit({exit_code})\n",
            encoding="utf-8")

    def preservation_base(self, cases, code=0):
        self.replace_runner(f"<testsuite>{cases}</testsuite>", code)
        self.git("add", "runner.py")
        self.git("commit", "-qm", "Baseline suite")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.configure(self.check("orders", "test-preservation", "dummy"))

    def preservation_gate(self, report):
        result = subprocess.run([sys.executable, *self.cli("gate", report["runId"], "--base", self.base)],
                                env=self.env, capture_output=True, text=True, timeout=15)
        return result.returncode, json.loads(result.stdout)

    def test_preservation_blocks_deletion_skip_and_replacement_with_equal_count(self):
        kept = '<testcase name="kept"/>'
        self.preservation_base(kept + '<testcase classname="OrderTest" name="unique"/>')
        for extra, skipped in [("", 0), ('<testcase classname="OrderTest" name="unique"><skipped/></testcase>', 1),
                               ('<testcase classname="OtherTest" name="unique"/>', 0)]:
            with self.subTest(extra=extra):
                self.replace_runner(f"<testsuite>{kept}{extra}</testsuite>", 0)
                code, report = self.run_cli()
                self.assertEqual(code, 1, report)
                result = report["results"][0]
                self.assertEqual((result["verdict"], result["lostCount"]), ("failed", 1))
                self.assertEqual(result["lostTests"], [{"directory": ".", "className": "OrderTest", "name": "unique",
                                                        "baselinePassed": 1, "candidatePassed": 0, "skipped": skipped}])
                self.assertEqual(self.preservation_gate(report)[0], 1)

    def test_preservation_tracks_duplicates_accepts_additions_and_checks_saved_counts(self):
        case = '<testcase name="same"/>'
        self.preservation_base(case * 2)
        self.replace_runner(f'<testsuite>{case}<testcase name="new"/></testsuite>', 0)
        code, report = self.run_cli()
        self.assertEqual(code, 1, report)
        self.assertEqual(report["results"][0]["lostCount"], 1)
        self.replace_runner(f'<testsuite>{case * 2}<testcase name="new"/></testsuite>', 0)
        code, report = self.run_cli()
        self.assertEqual(code, 0, report)
        self.assertEqual(self.preservation_gate(report)[0], 0)
        result = report["results"][0]
        self.assertEqual((result["preservedCount"], result["candidate"]["executed"]), (2, 3))
        for side in ("baseline", "candidate"):
            self.assertTrue((Path(report["evidencePath"]) / result[side]["evidence"] / "report-0.xml").is_file())
        self.replace_runner("<testsuite/>", 0)
        self.assertEqual(self.preservation_gate(report)[1]["currentness"], "stale")
        path = Path(report["evidencePath"]) / "report.json"
        saved = json.loads(path.read_bytes())
        saved["results"][0]["preservedCount"] = 1
        path.write_text(json.dumps(saved), encoding="utf-8")
        self.assertEqual(self.preservation_gate(report)[0], 2)

    def test_preservation_cannot_approve_a_broken_baseline(self):
        self.preservation_base('<testcase name="broken"><failure/></testcase>', 1)
        self.replace_runner('<testsuite><testcase name="fixed"/></testsuite>', 0)
        code, report = self.run_cli()
        self.assertEqual(code, 1, report)
        self.assertEqual(report["results"][0]["verdict"], "inconclusive")
        self.assertNotIn("candidate", report["results"][0])
        self.assertEqual(self.preservation_gate(report)[0], 1)

    def test_preservation_requires_a_baseline_and_stable_names(self):
        self.preservation_base('<testcase name="valid"/>')
        result = subprocess.run([sys.executable, *self.cli("plan")], env=self.env, capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("--base", json.loads(result.stdout)["reason"])
        self.replace_runner("<testsuite><testcase/></testsuite>", 0)
        code, report = self.run_cli()
        self.assertEqual(code, 1, report)
        self.assertEqual(report["results"][0]["verdict"], "inconclusive")

    def mutation_preservation_base(self, baseline_xml):
        fixture = self.project / "mutation-test.xml"
        fixture.write_text(baseline_xml, encoding="utf-8")
        self.git("add", fixture.name)
        self.git("commit", "-qm", "Baseline PIT tests")
        self.base = self.git("rev-parse", "HEAD").strip()
        return fixture, self.check("pit", "mutation-preservation", "mutation-pair",
                                   testFiles=[fixture.name], scopeFiles=["runner.py"])

    def test_mutation_preservation_compares_lost_kills_and_missing_mutants(self):
        keep, gap = pit_mutant("KILLED", 4), pit_mutant("SURVIVED", 8)
        fixture, check = self.mutation_preservation_base(f'<mutations partial="true">{keep}{gap}</mutations>')
        self.configure(check)
        candidates = [
            ("unchanged", gap + keep, "passed", 0),
            ("lost kill at equal score", pit_mutant("KILLED", 8) + pit_mutant("SURVIVED", 4), "failed", 1),
            ("missing mutant", gap, "inconclusive", 0),
            ("different index", gap + pit_mutant("KILLED", 5), "inconclusive", 0),
            ("duplicate identity", gap + keep + keep, "inconclusive", 0),
            ("timeout", gap + pit_mutant("TIMED_OUT", 4), "inconclusive", 0),
            ("unstable", gap + keep, "flaky", 0),
        ]
        for name, xml, verdict, lost in candidates:
            with self.subTest(case=name):
                body = f'<mutations partial="true">{xml}</mutations>'
                fixture.write_text("flaky:" + body if name == "unstable" else body, encoding="utf-8")
                code, report = self.run_cli()
                self.assertEqual(code, int(verdict != "passed"), report)
                result = report["results"][0]
                self.assertEqual(result["verdict"], verdict)
                self.assertEqual(result.get("lostCount", 0), lost)
                self.assertEqual(self.preservation_gate(report)[0], code)
                if lost:
                    self.assertEqual(result["lostMutants"][0]["indexes"], [4])
                if verdict == "passed":
                    path = Path(report["evidencePath"]) / "report.json"
                    saved = json.loads(path.read_bytes())
                    saved["results"][0]["candidate"][1]["outcomeSha256"] = "0" * 64
                    path.write_text(json.dumps(saved), encoding="utf-8")
                    self.assertEqual(self.preservation_gate(report)[0], 2)

    def test_mutation_preservation_blocks_changed_scope_and_broken_baseline(self):
        fixture, check = self.mutation_preservation_base("compile error")
        fixture.write_text(f'<mutations>{pit_mutant("KILLED", 4)}</mutations>', encoding="utf-8")
        self.configure(check)
        code, report = self.run_cli()
        self.assertEqual(code, 1, report)
        result = report["results"][0]
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertEqual(result["baseline"][0]["exitCode"], 2)
        runner = self.project / "runner.py"
        runner.write_text(FIXTURE + "\n# changed test filters\n", encoding="utf-8")
        code, report = self.run_cli()
        self.assertEqual(code, 1, report)
        result = report["results"][0]
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertEqual(result["changedScopeFiles"], [runner.name])

    def architecture_store(self):
        store = self.root / "reviewed-store"
        store.mkdir()
        (store / "stored.rules").write_bytes(b"forbidden=forbidden-rule\n")
        detail = store / "forbidden-rule"
        detail.write_bytes(b"demo.orders.Legacy -> demo.catalog.Catalog\\\n  at Legacy.java:3\n")
        return detail, self.check("arch", "architecture", "architecture", violationStore=store.name)

    def test_architecture_uses_a_private_store_and_invalidates_stale_approval(self):
        detail, check = self.architecture_store()
        self.configure(check)
        original = detail.read_bytes()
        (self.project / "orders.txt").write_text("repair", encoding="utf-8")
        code, report = self.run_cli()
        self.assertEqual(code, 0, report)
        result = report["results"][0]
        self.assertEqual(result["attempts"][0]["resolvedViolations"], 1)
        self.assertEqual(detail.read_bytes(), original)
        self.assertEqual(report["inputSha256"].keys(), {str(detail), str(detail.parent / "stored.rules")})
        self.assertEqual(self.preservation_gate(report)[0], 0)
        detail.write_bytes(b"")
        self.assertEqual(self.preservation_gate(report)[1]["currentness"], "stale")

    def test_architecture_blocks_missing_store_new_violations_and_rule_updates(self):
        detail, check = self.architecture_store()
        self.configure(check)
        for case, expected in [("new-dependency", "failed"), ("unknown-rule", "inconclusive"),
                               ("refreeze", "inconclusive")]:
            with self.subTest(case=case):
                (self.project / "orders.txt").write_text(case, encoding="utf-8")
                code, report = self.run_cli()
                self.assertEqual(code, 1, report)
                observation = report["results"][0]["attempts"][0]
                self.assertEqual(observation["verdict"], expected)
                if case == "new-dependency":
                    self.assertEqual(observation["architectureFailures"][0]["message"],
                                     "demo.orders.New depends on demo.catalog.Catalog")
        (detail.parent / "stored.rules").unlink()
        code, report = self.run_cli()
        self.assertEqual(code, 2, report)
        self.assertIn("stored.rules", report["reason"])

    def test_unrelated_exception_cannot_prove_a_fix(self):
        self.replace_runner('<testsuite><testcase classname="OrderTest" name="unique">'
                            '<failure type="java.lang.IllegalStateException" message="expected one order, got 2"/>'
                            '</testcase></testsuite>', 1)
        self.git("add", "runner.py")
        self.git("commit", "-qm", "Broken baseline fixture")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.replace_runner('<testsuite><testcase classname="OrderTest" name="unique"/></testsuite>', 0)
        self.configure(self.regression())
        status, report = self.run_cli()
        self.assertEqual(status, 1, report)
        self.assertFalse(report["results"][0]["baseline"]["assertionMatched"])

    def test_each_report_is_required_and_retry_failures_are_flaky(self):
        self.replace_runner('<testsuite><testcase classname="OrderTest" name="unique">'
                            '<flakyFailure message="first attempt failed"/></testcase></testsuite>', 0)
        self.configure(self.check("missing", "test", "dummy", reports=["output.xml", "payments/*.xml"]),
                       self.check("retry", "test", "dummy"))
        status, report = self.run_cli()
        self.assertEqual(status, 1, report)
        self.assertEqual([check["verdict"] for check in report["results"]], ["inconclusive", "flaky"])

    def test_each_required_module_needs_executed_tests_or_mutations(self):
        (self.project / "runner.py").write_text(
            "from pathlib import Path\n"
            "Path('test-orders.xml').write_text('<testsuite><testcase name=\"saved\"/></testsuite>')\n"
            "Path('test-empty.xml').write_text('<testsuite><testcase name=\"paid\"><skipped/></testcase></testsuite>')\n"
            "Path('pit.xml').write_text('<mutations><mutation status=\"KILLED\"/></mutations>')\n"
            "Path('empty-pit.xml').write_text('<mutations/>')\n", encoding="utf-8")
        self.configure(self.check("tests", "test", "dummy", reports=["test-orders.xml", "test-empty.xml"]),
                       self.check("pit", "mutation", "dummy", reports=["pit.xml", "empty-pit.xml"]),
                       self.check("overlap", "test", "dummy", reports=["test-orders.xml", "test-*.xml"]))
        status, report = self.run_cli()
        self.assertEqual(status, 1, report)
        tests, pit, overlap = report["results"]
        for result, pattern in ((tests, "test-empty.xml"), (pit, "empty-pit.xml")):
            self.assertEqual(result["verdict"], "inconclusive")
            self.assertIn(pattern, result["attempts"][0]["reason"])
        self.assertEqual(overlap["verdict"], "passed")
        self.assertEqual(overlap["attempts"][0]["executed"], 1)

    def test_scenario_plan_uses_registry_directory_imports_and_rejects_invalid_imports(self):
        from test_registry_imports import node, write_registry
        from test_runtime import process_variant

        registry = self.root / "app.json"
        imported = self.root / "catalog/registry.json"
        suite = ROOT / "examples/demo/monorepo/scenarios/checkout-fix-suite.json"
        write_registry(imported, self.project, "catalog", [node("catalog", process_variant(10001))])
        self.configure({"kind": "scenario", "id": "checkout", "registry": str(registry), "suite": str(suite)})
        for link in ({"registry": "catalog", "target": "catalog"}, {"target": "catalog"}):
            write_registry(registry, self.project, "storefront",
                           [node("storefront", process_variant(10002, ["catalog"]))],
                           {"catalog": link}, profile_name="mock")
            proc = subprocess.run([sys.executable, *self.cli("plan", "--base", self.base)],
                                  env=self.env, capture_output=True, text=True, timeout=15)
            self.assertTrue(proc.stdout, proc.stderr)
            result = json.loads(proc.stdout)
            if "registry" in link:
                self.assertEqual(proc.returncode, 0, result)
                self.assertIn(str(imported), result["inputSha256"])
            else:
                self.assertEqual((proc.returncode, result["state"]), (2, "blocked"))
                self.assertIn("imports", result["reason"])

    def test_imported_services_use_each_verification_snapshot(self):
        from test_registry_imports import write_registry
        from test_runtime import free_port

        demo = ROOT / "examples/demo/http-observation"
        data = json.loads((demo / "registry.json").read_bytes())
        orders, catalog = data["nodes"]
        service = self.project / "catalog"
        service.mkdir()
        for node, directory in ((orders, self.project), (catalog, service)):
            shutil.copyfile(demo / "service.py", directory / "service.py")
            variant = node["variants"]["local"]
            variant["execution"]["command"][0] = "{python}"
            port = free_port()
            variant["env"]["DEMO_PORT"] = str(port)
            endpoint = variant["endpoints"]["http"]
            endpoint["bind"]["port"] = endpoint["addresses"]["host"]["port"] = port
        self.env["INJECTOR_DEMO_WAREHOUSE"] = "seoul"
        self.git("add", "service.py", "catalog/service.py")
        self.git("commit", "-qm", "Baseline services")
        self.base = self.git("rev-parse", "HEAD").strip()
        script = service / "service.py"
        script.write_text(script.read_text(encoding="utf-8").replace('"available": True', '"available": False'),
                          encoding="utf-8")
        registry = self.root / "orders.json"
        write_registry(registry, self.project, "orders", [orders],
                       {"catalog": {"registry": "catalog.json", "target": "catalog"}})
        write_registry(self.root / "catalog.json", service, "catalog", [catalog])
        scenario = self.root / "scenario.json"
        shutil.copyfile(demo / "scenario.json", scenario)
        suite = self.root / "suite.json"
        suite.write_text(json.dumps({"schemaVersion": 1, "name": "orders", "target": "orders", "profile": "daily",
                                     "cases": [{"scenario": scenario.name}]}), encoding="utf-8")
        self.configure({"id": "orders", "kind": "scenario", "registry": str(registry), "suite": str(suite)})
        code, report = self.run_cli()
        self.assertEqual((code, report["verdict"], report["results"][0]["verdict"]),
                         (1, "needs_attention", "failed"), report)
        self.assertEqual(report["sourceProjects"]["orders"], {"catalog": "catalog", "orders": "."})
        from verifier.change_evidence import select_check_evidence

        self.assertEqual(select_check_evidence(report, "orders")["sourceProjects"], report["sourceProjects"]["orders"])
        evidence = Path(report["evidencePath"]) / "orders/suite/01"
        before, after = (json.loads((evidence / f"{side}.json").read_bytes()) for side in ("baseline", "candidate"))
        self.assertEqual([document["calls"][0]["responseFields"]["/available"] for document in (before, after)],
                         [True, False])
        original = self.project
        alternate = self.root / "alternate-worktree"
        self.git("worktree", "add", "--detach", str(alternate), self.base)
        self.project = alternate
        try:
            shutil.copyfile(script, alternate / "catalog/service.py")
            code, report = self.run_cli()
            self.assertEqual((code, report["verdict"], report["results"][0]["verdict"]),
                             (1, "needs_attention", "failed"), report)
        finally:
            self.project = original
            self.git("worktree", "remove", "--force", str(alternate))
        external = self.root / "external"
        external.mkdir()
        write_registry(self.root / "catalog.json", external, "catalog", [catalog])
        code, report = self.run_cli()
        self.assertEqual((code, report["state"]), (2, "blocked"), report)
        self.assertIn("outside the verification checkout", report["reason"])

    def test_unrelated_or_partial_checks_do_not_support_a_claim(self):
        self.configure(self.check("other", "test", "dummy"), self.check("orders", "test", "dummy"),
                       self.check("mutation", "mutation", "mutation"),
                       claims=[self.order_claim("orders", "mutation")])
        status, report = self.run_cli("--check", "other", "--claim", "Each order is created once.")
        self.assertEqual(status, 1, report)
        self.assertEqual((report["checksVerdict"], report["claimVerdict"], report["policyVerdict"]),
                         ("supported", "unmapped", "incomplete"))
        status, report = self.run_cli("--check", "other")
        self.assertEqual(status, 1, report)
        self.assertEqual(report["verdict"], "incomplete")
        status, report = self.run_cli("--claim-id", "order-once", "--check", "orders")
        self.assertEqual(status, 1, report)
        self.assertEqual(report["claims"][0]["missingChecks"], ["mutation"])
        self.assertEqual(report["claimVerdict"], "inconclusive")
        status, report = self.run_cli("--claim-id", "order-once")
        self.assertEqual(status, 1, report)
        self.assertEqual(report["claims"][0]["unsuccessfulChecks"], ["mutation"])
        self.assertEqual(report["claimVerdict"], "needs_attention")

    def test_junit_totals_cannot_hide_failures_or_errors_in_a_partial_report(self):
        self.configure(self.check("orders", "test", "dummy"))
        for attribute in ("failures", "errors"):
            with self.subTest(attribute=attribute):
                self.replace_runner(f'<testsuites {attribute}="1"><testsuite>'
                                    '<testcase classname="OrderTest" name="unique"/>'
                                    '</testsuite></testsuites>', 0)
                status, report = self.run_cli()
                self.assertEqual(status, 1, report)
                attempt = report["results"][0]["attempts"][0]
                self.assertEqual(attempt["verdict"], "inconclusive")
                self.assertIn(f"JUnit {attribute} total", attempt["reason"])

    def test_junit_partial_and_disabled_results_cannot_support_verification(self):
        self.configure(self.check("orders", "test", "dummy"))
        for xml in (
            '<testsuite tests="42"><testcase name="one"/></testsuite>',
            '<testsuite tests="1" skipped="1"><testcase name="one" status="notrun" result="skipped"/></testsuite>',
            '<testsuite tests="2" disabled="2"><testcase name="one" status="disabled"/><testcase name="two"/></testsuite>',
            '<testsuite tests="0"><testcase name="one"/></testsuite>',
        ):
            with self.subTest(xml=xml):
                self.replace_runner(xml, 0)
                code, report = self.run_cli()
                self.assertEqual((code, report["results"][0]["verdict"]), (1, "inconclusive"), report)
        self.replace_runner('<testsuite tests="2" skipped="1"><testcase name="one" result="skipped"/>'
                            '<testcase name="two"/></testsuite>', 0)
        code, report = self.run_cli()
        self.assertEqual((code, report["results"][0]["attempts"][0]["executed"]), (0, 1), report)

    def test_pit_separates_timeout_from_uncovered_mutation(self):
        self.replace_runner('<mutations>' + '<mutation status="TIMED_OUT"/><mutation status="NO_COVERAGE"/>' * 51
                            + '</mutations>', 0)
        self.configure(self.check("mutation", "mutation", "dummy"))
        status, report = self.run_cli()
        self.assertEqual(status, 1, report)
        attempt = report["results"][0]["attempts"][0]
        self.assertEqual((attempt["verdict"], attempt["gaps"], attempt["executionErrors"]), ("inconclusive", 51, 51))
        self.assertEqual((len(attempt["examples"]), len(attempt["errorExamples"])), (50, 50))

    def test_affected_selection_includes_consumers_global_and_claim_checks(self):
        for directory in ("shared", "orders", "frontend", "catalog"):
            (self.project / directory).mkdir()
            (self.project / directory / "source.txt").touch()
        self.git("add", ".")
        self.git("commit", "-qm", "Module fixtures")
        self.base = self.git("rev-parse", "HEAD").strip()
        (self.project / "shared/source.txt").unlink()
        self.git("add", ".")
        self.git("commit", "-qm", "Remove shared source")
        modules = {
            "shared": {"path": "shared"},
            "orders": {"path": "orders", "dependsOn": ["shared"]},
            "frontend": {"path": "frontend", "dependsOn": ["orders"]},
            "catalog": {"path": "catalog"},
        }
        self.configure(self.check("global-tests", "test", "dummy"),
                       self.check("frontend-tests", "test", "dummy", modules=["frontend"]),
                       self.check("catalog-tests", "test", "dummy", modules=["catalog"]),
                       self.check("claim-tests", "test", "dummy", paths=["catalog"]),
                       modules=modules, claims=[self.order_claim("claim-tests")])
        code, run = self.run_cli("--affected", "--claim-id", "order-once")
        self.assertEqual(code, 0, run)
        self.assertEqual(run["policyVerdict"], "incomplete")
        self.assertNotIn("warnings", run)
        self.assertEqual(run["missingPolicyChecks"], ["catalog-tests"])
        self.assertEqual(run["impact"]["changedPaths"], ["shared/source.txt"])
        reasons = {entry["id"]: entry["reasons"] for entry in run["impact"]["recommendedChecks"]}
        self.assertEqual(reasons["frontend-tests"][0]["dependencyChain"], ["shared", "orders", "frontend"])
        self.assertEqual(reasons["claim-tests"], [{"code": "required_by_claim"}])
        (self.project / "settings.gradle").touch()

        def plan(*options):
            return json.loads(subprocess.check_output([sys.executable, *self.cli("plan", *options)],
                                                      env=self.env, text=True, timeout=15))

        for options, fallback in (([], "baseline_unavailable"), (["--base", self.base], "unmapped_paths")):
            with self.subTest(fallback=fallback):
                expanded = plan("--affected", *options)
                warning = expanded["warnings"][0]
                self.assertEqual((warning["code"], warning["reasonCode"]), ("affected_fallback_full_policy", fallback))
                self.assertEqual(expanded["missingPolicyChecks"], [])
        self.assertNotIn("warnings", plan("--base", self.base, "--check", "global-tests"))
        code, run = self.run_cli("--affected")
        self.assertEqual(code, 0, run)
        self.assertEqual(run["policyVerdict"], "supported")
        self.assertEqual(run["impact"]["unmappedPaths"], ["settings.gradle"])
        self.assertEqual(run["impact"]["fallback"], "unmapped_paths")

    def test_init_drafts_each_modules_report_without_executing_gradle(self):
        for name in ("gradlew", "gradlew.bat", "orders/src/test/java/OrdersTest.java",
                     "payments/src/test/kotlin/PaymentsTest.kt", "tools/gradlew",
                     "tools/src/test/java/ToolTest.java"):
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("wrappers must stay unexecuted", encoding="utf-8")
        entry = [sys.executable, str(INJECTOR), "verify-change", "init", "--project", str(self.project)]
        ambiguous = subprocess.run(entry, capture_output=True, text=True, timeout=15)
        self.assertEqual(ambiguous.returncode, 1, ambiguous.stderr)
        self.assertEqual(json.loads(ambiguous.stdout)["buildRoots"], [".", "tools"])
        scoped = json.loads(subprocess.check_output([*entry[:-1], str(self.project / "tools/src")],
                                                    text=True, timeout=15))
        self.assertEqual(scoped["project"], str(self.project))
        self.assertEqual(scoped["requestedProject"], str(self.project / "tools/src"))
        self.assertEqual(scoped["buildRoots"], ["tools"])
        self.assertEqual(scoped["draftPolicy"]["checks"][0]["reports"], ["tools/build/test-results/test/TEST-*.xml"])
        report = json.loads(subprocess.check_output([*entry, "--build-root", "."], text=True, timeout=15))
        self.assertEqual(report["state"], "review_required")
        check = report["draftPolicy"]["checks"][0]
        self.assertEqual(check["reports"], ["orders/build/test-results/test/TEST-*.xml",
                                             "payments/build/test-results/test/TEST-*.xml"])
        self.assertEqual(check["command"]["windows"][0], "gradlew.bat")
        self.policy.write_text(json.dumps(report["draftPolicy"]), encoding="utf-8")
        plan = json.loads(subprocess.check_output([sys.executable, *self.cli("plan")], text=True, timeout=15))
        self.assertEqual(plan["checks"], [{"id": "gradle-tests", "kind": "test"}])

    def test_init_limits_reports_to_the_service_and_requires_review_for_dynamic_mapping(self):
        from verifier.change_onboarding import draft_policy

        for name in ("gradlew", "orders/src/test/java/OrdersTest.java", "catalog/src/test/java/CatalogTest.java"):
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        settings = self.project / "settings.gradle"
        settings.write_text("include 'orders', 'catalog'\n", encoding="utf-8")
        service = self.project / "orders"
        scoped = draft_policy(service)["draftPolicy"]["checks"][0]
        self.assertEqual(scoped["reports"], ["orders/build/test-results/test/TEST-*.xml"])
        self.assertIn(":orders:test", scoped["command"]["posix"])

        settings.write_text('include(\n  ":orders",\n  ":catalog",\n)\n', encoding="utf-8")
        self.assertEqual(draft_policy(service)["testTask"], ":orders:test")

        settings.write_text("include(':custom')\nproject(':custom').projectDir = file('orders')\n", encoding="utf-8")
        report = draft_policy(service)
        self.assertNotIn("draftPolicy", report)
        self.assertIn("--task", report["reason"])
        scoped = draft_policy(service, task=":custom:test")["draftPolicy"]["checks"][0]
        self.assertIn(":custom:test", scoped["command"]["posix"])
        self.assertEqual(scoped["reports"], ["orders/build/test-results/test/TEST-*.xml"])

    def test_init_reports_wrapper_version_and_path_java_without_running_wrapper(self):
        from verifier import change_onboarding

        for name in ("gradlew", "src/test/java/Test.java", "gradle/wrapper/gradle-wrapper.properties"):
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("distributionUrl=https\\://services.gradle.org/distributions/gradle-8.5-bin.zip\n",
                            encoding="utf-8")
        env = {name: value for name, value in os.environ.items() if name != "JAVA_HOME"}
        with (patch.object(change_onboarding.os, "environ", env),
              patch.object(change_onboarding, "_java_version", return_value=26),
              patch.object(change_onboarding.shutil, "which", return_value="java-on-path")):
            report = change_onboarding.draft_policy(self.project)
        self.assertEqual(report["gradleRuntime"], {"wrapperVersion": "8.5", "javaSource": "PATH",
                                                  "javaExecutable": "java-on-path", "javaMajor": 26})
        self.assertTrue(any("JAVA_HOME" in note for note in report["review"]))

    def test_scenario_gate_requires_all_reviewed_cases_in_order(self):
        from verifier import change_verification

        demo = ROOT / "examples/demo/monorepo"
        suite = demo / "scenarios/checkout-fix-suite.json"
        (self.project / "infra").mkdir()
        shutil.copyfile(demo / "infra/compose.yaml", self.project / "infra/compose.yaml")
        self.git("add", "infra/compose.yaml")
        self.git("commit", "-qm", "Reviewed Compose fixture")
        self.base = self.git("rev-parse", "HEAD").strip()
        cases = json.loads(suite.read_bytes())["cases"]
        names = [json.loads((suite.parent / item["scenario"]).read_bytes())["name"] for item in cases]
        self.configure({"kind": "scenario", "id": "checkout", "registry": str(demo / "registry.json"),
                        "suite": str(suite)})
        plan = change_verification.describe(self.project, self.policy, base=self.base)
        storage = self.root / "runs"
        directory = change_verification.prepare_run(storage, plan)
        report = {"verdict": "PASS", "cases": [{"scenario": name, "verdict": "PASS"} for name in names]}
        with patch("verifier.worktree_suite.verify_suite", return_value=report):
            verified = change_verification.run_checks(directory)
        self.assertEqual(verified["verdict"], "supported")
        saved = directory / "report.json"
        data = json.loads(saved.read_bytes())
        data["results"][0]["cases"].pop()
        saved.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "reviewed suite"):
            change_verification.get_run(storage, directory.name, self.project, self.policy)

    def test_gate_blocks_missing_inconsistent_and_misfiled_results(self):
        self.configure(self.check("orders", "test", "dummy"), self.check("payments", "test", "dummy"),
                       claims=[self.order_claim("orders")])
        code, run = self.run_cli()
        self.assertEqual(code, 0, run)
        path = Path(run["evidencePath"]) / "report.json"
        saved = json.loads(path.read_bytes())
        results = saved["results"]
        changes = [
            {"results": results[:1]}, {"results": results[:1] * 2},
            {"results": [{**results[0], "verdict": "failed"}, results[1]]},
            {"results": [{**results[0], "attempts": []}, results[1]]},
            {"results": [{**results[0], "attempts": [{"verdict": "failed"}]}, results[1]]},
            {"claims": [{**saved["claims"][0], "requiredChecks": ["payments"]}]},
            {"runId": "a" * 32}, {"checks": []}, {"state": "unknown"},
        ]
        for change in changes:
            with self.subTest(fields=list(change)):
                path.write_text(json.dumps({**saved, **change}), encoding="utf-8")
                result = subprocess.run([sys.executable, *self.cli("gate", run["runId"])],
                                        env=self.env, capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertEqual(json.loads(result.stdout)["state"], "blocked")

    def test_doctor_checks_policy_and_commands_without_starting_checks(self):
        valid = self.check("orders", "test", "slow")
        missing = self.check("payments", "test", "dummy",
                             command={"posix": ["./absent-wrapper"], "windows": ["absent-wrapper.bat"]})
        self.configure(valid, missing, claims=[self.order_claim("orders")])

        def doctor():
            result = subprocess.run([sys.executable, *self.cli("doctor")], env=self.env,
                                    capture_output=True, text=True, timeout=15)
            self.assertTrue(result.stdout, result.stderr)
            return result.returncode, json.loads(result.stdout)

        code, diagnostics = doctor()
        self.assertEqual((code, diagnostics["state"]), (2, "blocked"))
        self.assertEqual(diagnostics["issues"][0]["code"], "executable_unavailable")
        self.assertEqual(diagnostics["issues"][0]["check"], "payments")
        self.configure(valid, claims=[self.order_claim("orders")])
        code, diagnostics = doctor()
        self.assertEqual((code, diagnostics["state"]), (0, "ready"))
        self.assertEqual(diagnostics["claims"][0]["requiredChecks"], ["orders"])
        self.assertFalse(Path(self.env["INJECTOR_VERIFIER_DATA"]).exists())
        body = self.policy.read_text(encoding="utf-8")
        for replacement in ('"schemaVersion": 1, "schemaVersion": 1', '"schemaVersion": true'):
            self.policy.write_text(body.replace('"schemaVersion": 1', replacement), encoding="utf-8")
            code, diagnostics = doctor()
            self.assertEqual((code, diagnostics["state"]), (2, "blocked"))

    def test_monorepo_discovery_bounds_choices_and_checkout_error_names_root(self):
        from verifier.change_onboarding import draft_policy
        from verifier.change_verification import VerificationError, _checkout_root

        group = self.project / "service group"
        for number in range(12):
            folder = group / f"service-{number:02}"
            folder.mkdir(parents=True)
            (folder / "gradlew").touch()
        report = draft_policy(group)
        self.assertEqual(report["buildRootCount"], 12)
        self.assertEqual(report["buildRoots"], [f"service group/service-{n:02}" for n in range(8)])
        self.assertIsNone(report["buildRoot"])
        with self.assertRaises(VerificationError) as context:
            _checkout_root(group)
        reason = str(context.exception)
        self.assertIn(str(group), reason)
        self.assertIn(f'--project "{self.project}"', reason)
        self.assertIn("--build-root", reason)

    def test_devin_setup_surfaces_policy_blockers_without_podman_or_a_build(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from scripts import devin_setup

        self.configure(self.check("orders", "test", "slow"))
        argv = ["devin_setup.py", "--check", "--change-only", "--project", str(self.project),
                "--change-policy", str(self.policy)]
        with (patch.object(sys, "argv", argv), patch.object(devin_setup, "PYTHON", Path(sys.executable)),
              patch.object(devin_setup, "prepare_environment", return_value={"status": "ready"}),
              patch.object(devin_setup, "diagnose", side_effect=AssertionError("Podman not needed"))):
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(devin_setup.main(), 0)
                self.assertEqual(json.loads(output.getvalue())["changeDiagnostics"]["state"], "ready")
            self.policy.write_text('{"schemaVersion":1, "checks":[]}', encoding="utf-8")
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(devin_setup.main(), 1)
                result = json.loads(output.getvalue())
                self.assertEqual((result["status"], result["changeDiagnostics"]["state"]), ("blocked", "blocked"))

    def test_list_recovers_only_scoped_runs_without_approving_historical_evidence(self):
        from verifier import change_verification as verification

        self.configure(self.check("orders", "test", "dummy"))
        status, report = self.run_cli()
        self.assertEqual(status, 0, report)
        storage = Path(self.env["INJECTOR_VERIFIER_DATA"])

        def listing(*options):
            result = subprocess.run([sys.executable, *self.cli("list", *options)], env=self.env,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        for number, changes in enumerate(({"project": str(self.root)}, {"policy": str(self.root / "other.json")},
                                          {"state": "cancelled"}, {"runId": "wrong"}), 1):
            directory = storage / f"{number:032x}"
            directory.mkdir()
            path = directory / "report.json"
            path.write_text(json.dumps({**report, "runId": directory.name, **changes}), encoding="utf-8")
            os.utime(path, (2000000000 + number,) * 2)
        (self.project / "orders.txt").write_text("3", encoding="utf-8")
        page = listing("--limit", "1")
        self.assertTrue(page["hasMore"])
        self.assertEqual(page["runs"][0]["recordedState"], "cancelled")
        result = listing()
        self.assertEqual([item["runId"] for item in result["runs"]], [f"{3:032x}", report["runId"]])
        self.assertFalse(result["hasMore"])
        self.assertEqual(result["runs"][1]["checks"], ["orders"])
        self.assertEqual(result["runs"][1]["base"], self.base)
        self.assertNotIn("verdict", result["runs"][1])
        self.assertNotIn("results", result["runs"][1])
        with patch.object(verification, "read_json", wraps=verification.read_json) as read:
            verification.list_runs(storage, self.project, self.policy, limit=1)
        self.assertEqual(read.call_count, 2)
        newer = verification.prepare_run(storage, verification.describe(self.project, self.policy))
        indexed = verification.list_runs(storage, self.project, self.policy)
        self.assertIn(newer.name, {item["runId"] for item in indexed["runs"]})
        self.assertEqual(self.status_cli(report)[1]["currentness"], "stale")
        invalid = subprocess.run([sys.executable, *self.cli("list", "--limit", "51")],
                                 env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual((invalid.returncode, json.loads(invalid.stdout)["state"]), (2, "blocked"))

    def test_gate_rejects_changed_execution_inputs_and_uses_declared_scope(self):
        for fields in ({}, {"environmentInputs": ["VERIFIER_TEST_MODE"]}):
            with self.subTest(fields=fields):
                self.configure(self.check("dependency", "test", "context", **fields))
                self.env["VERIFIER_TEST_MODE"] = "ready"
                code, report = self.run_cli()
                self.assertEqual(code, 0, report)
                self.assertNotIn('"ready"', json.dumps(report))

                def gate(**environment):
                    result = subprocess.run([sys.executable, *self.cli("gate", report["runId"])],
                                            env={**self.env, **environment}, capture_output=True, text=True, timeout=15)
                    return result.returncode, json.loads(result.stdout)

                self.assertEqual(gate()[0], 0)
                self.assertEqual(gate(VERIFIER_UNRELATED="changed")[0], int(not fields))
                code, changed = gate(VERIFIER_TEST_MODE="unavailable")
                self.assertEqual((code, changed["currentness"], changed["verdict"]), (1, "stale", "needs_attention"))
                self.env["VERIFIER_TEST_MODE"] = "unavailable"
                code, fresh = self.run_cli()
                self.assertEqual((code, fresh["results"][0]["verdict"]), (1, "failed"))
        self.env.pop("VERIFIER_TEST_MODE")
        code, missing = gate()
        self.assertEqual((code, missing["currentness"]), (1, "unknown"))
        self.assertIn("VERIFIER_TEST_MODE", missing["reason"])

    def test_plan_reports_missing_inputs_for_selected_checks_without_blocking(self):
        self.env.pop("VERIFIER_REQUIRED_FIXTURE", None)
        self.configure(self.check("requires-env", "test", "dummy", environmentInputs=["VERIFIER_REQUIRED_FIXTURE"]),
                       self.check("plain", "test", "dummy"))

        def inspect(action, *options):
            result = subprocess.run([sys.executable, *self.cli(action, *options)], env=self.env,
                                    capture_output=True, text=True, timeout=15)
            return result.returncode, json.loads(result.stdout)

        code, plan = inspect("plan")
        self.assertEqual((code, plan["state"]), (0, "planned"))
        issue = plan["issues"][0]
        self.assertEqual((issue["code"], issue["check"], issue["variable"]),
                         ("missing_execution_input", "requires-env", "VERIFIER_REQUIRED_FIXTURE"))
        self.assertNotIn("issues", inspect("plan", "--check", "plain")[1])
        self.assertEqual(inspect("doctor")[1]["issues"], [issue])
        code, blocked = self.run_cli()
        self.assertEqual((code, blocked["state"], blocked["issues"], blocked["results"]), (1, "blocked", [issue], []))
        _, compact = inspect("status", blocked["runId"], "--compact")
        self.assertEqual((compact["reasonCode"], compact["issues"], compact["issueCount"]),
                         ("missing_execution_input", [issue], 1))
        self.assertEqual(compact["checkResults"], [])
        self.env["VERIFIER_REQUIRED_FIXTURE"] = "available"
        self.assertNotIn("issues", inspect("plan")[1])

    def test_retain_only_unsuccessful_checkouts_with_build_outputs(self):
        self.env.pop("VERIFIER_TEST_MODE", None)
        source = FIXTURE.replace('if mode == "context":', 'if mode == "context":\n    Path("build.txt").write_text("debug")')
        (self.project / "runner.py").write_text(source, encoding="utf-8")
        self.configure(self.check("passing", "test", "dummy"), self.check("failure", "test", "context", repeat=2))
        ordinary = self.run_cli()[1]
        self.assertFalse(list(Path(ordinary["evidencePath"]).glob("check-*")))
        code, report = self.run_cli("--keep-failed-checkouts")
        self.assertEqual((code, report["verdict"]), (1, "needs_attention"))
        self.assertNotIn("retainedCheckouts", report["results"][0])
        retained = report["results"][1]["retainedCheckouts"]
        self.assertEqual(len(retained), 2)
        evidence = Path(report["evidencePath"])
        for copy in retained:
            checkout = evidence / copy["path"]
            self.assertEqual((checkout / "build.txt").read_text(encoding="utf-8"), "debug")
            self.assertTrue((checkout / "output.xml").is_file())
        self.assertEqual(len(list(evidence.glob("check-*"))), 1)
        self.assertEqual(self.status_cli(report)[1]["results"][1]["retainedCheckouts"], retained)

    def test_retain_checkouts_from_nested_regression_attempts(self):
        self.configure(self.regression("crash"))
        code, report = self.run_cli("--keep-failed-checkouts")
        self.assertEqual((code, report["verdict"]), (1, "needs_attention"))
        retained = report["results"][0]["retainedCheckouts"]
        self.assertEqual(len(retained), 4)
        evidence = Path(report["evidencePath"])
        for copy in retained:
            self.assertTrue((evidence / copy["path"] / "runner.py").is_file())

    def test_run_budget_preserves_completed_checks_and_stops_scheduling(self):
        self.configure(self.check("first", "test", "dummy"), self.check("slow", "test", "slow"),
                       self.check("unstarted", "test", "dummy"))
        content = json.loads(self.policy.read_bytes())
        self.policy.write_text(json.dumps({**content, "runTimeoutSeconds": 5}), encoding="utf-8")
        code, report = self.run_cli()
        self.assertEqual((code, report["state"], report["reasonCode"]), (1, "blocked", "run_timeout"), report)
        self.assertEqual([(item["id"], item["verdict"]) for item in report["results"]],
                         [("first", "passed"), ("slow", "inconclusive")])
        run = Path(report["evidencePath"])
        self.assertTrue((run / "slow-1/output.log").is_file())
        self.assertFalse((run / "inputs").exists())
        self.assertFalse(list(run.glob("check-*")))

    def test_prune_previews_and_removes_only_old_terminal_runs_in_scope(self):
        from verifier import change_verification as verification

        self.configure(self.check("orders", "test", "dummy"))
        code, report = self.run_cli()
        self.assertEqual(code, 0, report)
        run = Path(report["evidencePath"])
        recent = verification.prepare_run(run.parent, verification.describe(self.project, self.policy))
        for path in (run / "report.json", recent / "report.json"):
            os.utime(path, (1000000000, 1000000000))
        outside = run.parent / ("1" * 32)
        outside.mkdir()
        (outside / "report.json").write_text(json.dumps({**report, "runId": outside.name,
                                                        "policy": str(self.root / "other.json")}), encoding="utf-8")
        os.utime(outside / "report.json", (1000000000, 1000000000))

        def prune(*options):
            output = subprocess.check_output([sys.executable, *self.cli("prune", "--older-than-days", "30", *options)],
                                             env=self.env, text=True, timeout=15)
            return json.loads(output)

        self.assertEqual(prune()["runIds"], [run.name])
        self.assertTrue(run.is_dir())
        self.assertEqual(prune("--confirm")["removedRunIds"], [run.name])
        self.assertFalse(run.exists())
        self.assertTrue(recent.is_dir())
        self.assertTrue(outside.is_dir())
        self.assertEqual(prune("--confirm")["removedRunIds"], [])

    def test_cancellation_during_last_result_collection_prevents_approval(self):
        from verifier import change_verification as verification

        self.configure(self.check("orders", "test", "dummy"))
        plan = verification.describe(self.project, self.policy)
        run = verification.prepare_run(self.root / "runs", plan)
        original = verification.evaluate_reports

        def cancel_during_collection(*args):
            result = original(*args)
            self.assertTrue(verification.get_run(run.parent, run.name, self.project, self.policy,
                                                 cancel=True)["cancelRequested"])
            return result

        with patch.object(verification, "evaluate_reports", cancel_during_collection):
            report = verification.run_checks(run)
        self.assertEqual((report["state"], report["verdict"]), ("cancelled", "inconclusive"))
        self.assertEqual(report["results"][0]["verdict"], "passed")

    def test_gate_requires_current_evidence_for_the_requested_scope(self):
        self.configure(self.check("orders", "test", "dummy"), self.check("payments", "test", "dummy"),
                       claims=[self.order_claim("orders")])
        def gate(run, *options):
            result = subprocess.run([sys.executable, *self.cli("gate", run["runId"], *options)],
                                    env=self.env, capture_output=True, text=True, timeout=15)
            return result.returncode, json.loads(result.stdout)

        code, focused = self.run_cli("--claim-id", "order-once")
        self.assertEqual(code, 0, focused)
        code, decision = gate(focused)
        self.assertEqual((code, decision["verdict"], decision["missingChecks"]), (1, "incomplete", ["payments"]))
        self.assertEqual(gate(focused, "--claim-id", "order-once")[0], 0)
        code, full = self.run_cli()
        self.assertEqual(code, 0, full)
        self.assertEqual(gate(full)[0], 0)
        self.assertEqual(gate(full, "--base", self.base[:10])[0], 0)
        other = self.git("commit-tree", "HEAD^{tree}", "-m", "Different baseline").strip()
        code, decision = gate(full, "--base", other)
        self.assertEqual((code, decision["verdict"]), (1, "needs_attention"))
        self.assertEqual((decision["base"], decision["expectedBase"]), (self.base, other))
        (self.project / "orders.txt").write_text("2", encoding="utf-8")
        code, decision = gate(full)
        self.assertEqual((code, decision["currentness"]), (1, "stale"))

    def test_monorepo_gitlinks_require_review_and_are_omitted_by_exact_path(self):
        link = "mobile/.dart skills/flutter"
        missing_oid = "1" * len(self.base)
        self.git("update-index", "--add", "--cacheinfo", f"160000,{missing_oid},{link}")
        (self.project / "mobile").mkdir()
        (self.project / "mobile/settings.txt").write_text("keep", encoding="utf-8")
        (self.project / "runner.py").write_text(
            f'from pathlib import Path\nassert not Path({link!r}).exists()\n'
            'assert Path("mobile/settings.txt").read_text() == "keep"\n' + FIXTURE, encoding="utf-8")
        self.git("add", "runner.py", "mobile/settings.txt")
        self.git("commit", "-qm", "Monorepo with a dangling gitlink and no gitmodules")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.configure(self.regression())
        code, report = self.run_cli()
        self.assertEqual((code, report["state"]), (2, "blocked"), report)
        self.assertEqual(report["issues"][0]["code"], "unreviewed_gitlink")
        self.assertEqual(report["issues"][0]["path"], link)

        reviewed = {**self.regression(), "excludeGitlinks": [link]}
        self.configure(reviewed, self.check("other", "test", "dummy"), claims=[self.order_claim("order-fix")])
        code, report = self.run_cli("--claim-id", "order-once")
        self.assertEqual((code, report["verdict"]), (0, "supported"), report)
        self.assertEqual(report["omittedGitlinks"]["order-fix"], {self.base: [link]})
        self.assertEqual(report["results"][0]["timing"]["checkoutCount"], 4)
        code, report = self.run_cli()
        self.assertEqual((code, report["issues"][0]["check"]), (2, "other"))

        self.configure({**reviewed, "excludeGitlinks": ["mobile"]})
        code, report = self.run_cli()
        self.assertEqual((code, report["issues"][0]["path"]), (2, link))
        self.configure(reviewed)
        self.git("update-index", "--add", "--cacheinfo", f"160000,{'2' * len(self.base)},{link}")
        code, report = self.run_cli()
        self.assertEqual((code, report["issues"][0]["code"]), (2, "changed_gitlink"))

    def test_sparse_checkout_materializes_only_reviewed_paths_on_both_sides(self):
        from verifier.change_verification import describe, prepare_run

        if not sparse_git_available(self.project):
            self.skipTest("Successful cone checkout requires Git 2.35 or newer")
        orders = self.project / "services/orders"
        mobile = self.project / "services/mobile"
        orders.mkdir(parents=True)
        mobile.mkdir()
        (orders / "count.txt").write_text("2", encoding="utf-8")
        (orders / "obsolete.txt").write_text("remove", encoding="utf-8")
        (self.project / "services/settings.txt").write_text("shared", encoding="utf-8")
        (mobile / "asset.txt").write_text("unrelated", encoding="utf-8")
        (self.project / "runner.py").write_text(
            "from pathlib import Path\n"
            "import sys\n"
            "assert Path('services/mobile').exists() == (sys.argv[1] == 'full')\n"
            "assert Path('services/settings.txt').read_text() == 'shared'\n"
            "assert Path('services/orders/obsolete.txt').exists() == "
            "(Path('services/orders/count.txt').read_text() == '2')\n"
            + FIXTURE.replace('Path("orders.txt")', 'Path("services/orders/count.txt")'), encoding="utf-8")
        self.git("add", "runner.py", "services")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * len(self.base)},services/mobile/stray")
        self.git("commit", "-qm", "Multi-module baseline")
        self.base = self.git("rev-parse", "HEAD").strip()
        (mobile / "committed.txt").write_text("candidate", encoding="utf-8")
        self.git("add", "services/mobile/committed.txt")
        self.git("commit", "-qm", "Change outside the selected cone")
        (orders / "count.txt").write_text("1", encoding="utf-8")
        (orders / "obsolete.txt").unlink()
        (mobile / "local.txt").write_text("candidate overlay outside the cone", encoding="utf-8")
        check = {**self.regression(), "sparseCheckout": ["services/orders"]}
        self.configure(check)
        staged = prepare_run(self.root / "queued", describe(self.project, self.policy, base=self.base))
        self.assertFalse((staged / "inputs/services/mobile/local.txt").exists())
        self.assertTrue((staged / "inputs/services/orders/count.txt").is_file())
        code, report = self.run_cli("--save-inputs")
        self.assertEqual((code, report.get("verdict")), (0, "supported"), report)
        self.assertEqual(report["checkoutMode"], "sparse")
        self.assertEqual(report["results"][0]["sparseCheckout"], ["services/orders"])
        self.assertEqual(report["results"][0]["outsideSparseCheckout"]["paths"],
                         ["services/mobile/committed.txt", "services/mobile/local.txt"])
        from verifier.change_evidence import check_completion, compact_status

        summary = compact_status(report)
        decision = check_completion(report)
        for view in (summary, decision):
            self.assertEqual(view["checkoutCoverage"]["excludedFiles"], 2)
            self.assertEqual(view["checkoutCoverage"]["excludedPaths"],
                             ["services/mobile/committed.txt", "services/mobile/local.txt"])
        self.assertEqual(summary["checkResults"][0]["outsideSparseCheckout"]["count"], 2)
        self.assertEqual(decision["scopeWarning"]["code"], "changed_files_outside_verification_scope")
        with ZipFile(Path(report["evidencePath"]) / report["candidateInputs"]["archive"]) as archive:
            self.assertIn("services/mobile/local.txt", archive.namelist())
        self.assertTrue((mobile / "local.txt").is_file())
        self.assertEqual(self.status_cli(report)[1]["currentness"], "current")
        evidence = Path(report["evidencePath"]) / "report.json"
        previous = json.loads(evidence.read_bytes())
        sparse_git = previous.pop("sparseGit")
        evidence.write_text(json.dumps(previous), encoding="utf-8")
        self.assertIn("Sparse checkout support was not verified", self.status_cli(report)[1]["currentnessReason"])
        evidence.write_text(json.dumps({**previous, "sparseGit": sparse_git}), encoding="utf-8")
        (mobile / "local.txt").write_text("modified after the sparse run", encoding="utf-8")
        self.assertEqual(self.status_cli(report)[1]["currentness"], "stale")
        full = self.check("full", "test", "full", excludeGitlinks=["services/mobile/stray"])
        self.configure(check, full)
        code, report = self.run_cli()
        self.assertEqual((code, report["checkoutMode"]), (0, "mixed"), report)
        self.assertNotIn("sparseCheckout", report["results"][1])
        self.assertEqual(check_completion(report)["checkoutCoverage"]["excludedFiles"], 0)

        self.configure({**check, "sparseCheckout": ["services/typo"]})
        code, report = self.run_cli()
        self.assertEqual((code, report["issues"][0]["code"]), (2, "sparse_directory_missing"))

        self.configure({**check, "testFiles": ["services/mobile/test.py"]})
        code, report = self.run_cli()
        self.assertEqual((code, report["issues"][0]["code"]), (2, "input_outside_sparse_checkout"))
        self.configure({**check, "sparseCheckout": ["services"]})
        code, report = self.run_cli()
        self.assertEqual((code, report["issues"][0]["code"]), (2, "unreviewed_gitlink"))

    def test_sparse_requires_supported_git_in_doctor_plan_and_worker(self):
        from verifier import change_checkout, change_verification as verification

        scope = self.project / "service"
        scope.mkdir()
        (scope / "input.txt").touch()
        self.configure(self.check("sparse", "test", "dummy", sparseCheckout=["service"]),
                       self.check("full", "test", "dummy"))
        git = change_checkout.git
        with patch.object(change_checkout, "git", side_effect=lambda project, *args: (
                b"git version 2.35.0\n" if args == ("--version",) else git(project, *args))):
            plan = verification.describe(self.project, self.policy, selected=["sparse"])
        run = verification.prepare_run(self.root / "queued", plan)

        def git_233(project, *args):
            if args == ("--version",):
                return b"git version 2.33.0\n"
            self.assertNotIn("sparse-checkout", args)
            return git(project, *args)

        with patch.object(change_checkout, "git", git_233):
            doctor = verification.doctor(self.project, self.policy)
            self.assertEqual(doctor["state"], "blocked")
            issue = doctor["issues"][0]
            self.assertEqual(issue["code"], "sparse_git_unsupported")
            self.assertEqual(issue["executable"], shutil.which("git"))
            self.assertEqual(issue["minimumVersion"], "2.35.0")
            self.assertIn("2.33.0", issue["version"])
            with self.assertRaisesRegex(verification.PreflightError, "PATH selects"):
                verification.describe(self.project, self.policy, selected=["sparse"])
            full = verification.describe(self.project, self.policy, selected=["full"])
            self.assertEqual([check["id"] for check in full["checks"]], ["full"])
            report = verification.run_checks(run)
        self.assertEqual((report["state"], report["issues"][0]["code"], report["results"]),
                         ("blocked", "sparse_git_unsupported", []))

    def test_sparse_never_executes_with_inactive_cone_or_missing_root_file(self):
        from verifier import change_checkout, change_verification as verification

        if not sparse_git_available(self.project):
            self.skipTest("Successful cone setup requires Git 2.35 or newer")
        scope = self.project / "service"
        scope.mkdir()
        (scope / "input.txt").touch()
        self.configure(self.check("sparse", "test", "dummy", sparseCheckout=["service"]))
        plan = verification.describe(self.project, self.policy)
        git = change_checkout.git
        for cone_enabled, expected in ((False, "sparse_cone_inactive"), (True, "sparse_root_file_missing")):
            with self.subTest(cone_enabled=cone_enabled):
                run = verification.prepare_run(self.root / "queued", plan)

                def incomplete_checkout(project, *args):
                    if not cone_enabled and args[:2] == ("sparse-checkout", "set"):
                        return b""
                    output = git(project, *args)
                    if "checkout" in args:
                        (project / "runner.py").unlink()
                    return output

                with (patch.object(change_checkout, "git", incomplete_checkout),
                      patch.object(verification, "_observe") as observe):
                    report = verification.run_checks(run)
                observe.assert_not_called()
                self.assertNotEqual(report["verdict"], "supported")
                self.assertEqual(report["results"][0]["issues"][0]["code"], expected)

    def test_registry_script_preflight_uses_selected_checkout_and_working_directory(self):
        from test_runtime import free_port
        from verifier.change_verification import describe, doctor

        demo = ROOT / "examples/demo/inventory-race"
        nested = self.project / "examples/inventory"
        nested.mkdir(parents=True)
        shutil.copyfile(demo / "service.py", nested / "service.py")
        registry = self.root / "registry.json"
        shutil.copyfile(demo / "registry.json", registry)
        check = json.loads((demo / "policy.json").read_bytes())["checks"][0]
        self.configure({**check, "registry": str(registry)})
        for action in ("plan", "doctor"):
            result = subprocess.run([sys.executable, *self.cli(action)], env=self.env, capture_output=True,
                                    text=True, timeout=15)
            report = json.loads(result.stdout)
            self.assertEqual((result.returncode, report["state"]), (2, "blocked"), report)
            issue = report["issues"][0]
            self.assertEqual((issue["code"], issue["node"], issue["check"]),
                             ("launch_script_missing", "inventory", "inventory-race"))
            self.assertIn(str(self.project), issue["message"])
            self.assertIn("service.py", issue["message"])

        data = json.loads(registry.read_bytes())
        variant = data["nodes"][0]["variants"]["local"]
        variant["execution"]["workingDirectory"] = "examples/inventory"
        port = free_port()
        variant["env"]["APP_PORT"] = str(port)
        variant["endpoints"]["http"]["bind"]["port"] = port
        variant["endpoints"]["http"]["addresses"]["host"]["port"] = port
        registry.write_text(json.dumps(data), encoding="utf-8")

        self.assertEqual(describe(self.project, self.policy)["state"], "planned")
        self.assertEqual(doctor(self.project, self.policy)["state"], "ready")
        if sparse_git_available(self.project):
            (self.project / "other").mkdir()
            self.configure({**check, "registry": str(registry), "sparseCheckout": ["other"]})
            self.assertEqual(doctor(self.project, self.policy)["issues"][0]["code"], "input_outside_sparse_checkout")
            self.configure({**check, "registry": str(registry), "sparseCheckout": ["examples/inventory"]})
        code, report = self.run_cli()
        self.assertEqual((code, report["verdict"]), (0, "supported"), report)
        (nested / ".gitignore").write_text("service.py\n", encoding="utf-8")
        self.assertEqual(doctor(self.project, self.policy)["issues"][0]["code"], "launch_file_outside_snapshot")
        code, report = self.run_cli()
        self.assertEqual((code, report["issues"][0]["code"]), (2, "launch_file_outside_snapshot"))

    def test_gradle_compose_preflight_reports_wrapper_outside_sparse_checkout(self):
        from verifier.change_verification import doctor

        demo = ROOT / "examples/demo/inventory-race"
        data = json.loads((demo / "registry.json").read_bytes())
        data["schemaVersion"] = "1.1"
        data["nodes"][0]["variants"]["local"]["execution"] = {
            "type": "compose", "file": "compose.yaml", "service": "inventory", "projectName": "inventory",
            "gradleBootJar": {"buildRoot": "server", "task": ":bootJar"},
        }
        registry = self.root / "registry.json"
        registry.write_text(json.dumps(data), encoding="utf-8")
        (self.project / "compose.yaml").touch()
        (self.project / "selected").mkdir()
        wrapper = self.project / "server/gradle/wrapper"
        wrapper.mkdir(parents=True)
        check = json.loads((demo / "policy.json").read_bytes())["checks"][0]
        self.configure({**check, "registry": str(registry), "sparseCheckout": ["selected"]})
        self.assertEqual(doctor(self.project, self.policy)["issues"][0]["code"], "gradle_wrapper_missing")
        for name in ("gradle-wrapper.jar", "gradle-wrapper.properties"):
            (wrapper / name).touch()
        self.assertEqual(doctor(self.project, self.policy)["issues"][0]["code"], "input_outside_sparse_checkout")
        self.configure({**check, "registry": str(registry), "sparseCheckout": ["server"]})
        self.assertEqual(doctor(self.project, self.policy)["state"], "ready")

        execution = data["nodes"][0]["variants"]["local"]["execution"]
        execution.pop("gradleBootJar")
        execution["file"] = "selected/compose.yaml"
        registry.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(doctor(self.project, self.policy)["issues"][0]["code"], "project_path")
        (self.project / execution["file"]).touch()
        self.assertEqual(doctor(self.project, self.policy)["issues"][0]["code"], "input_outside_sparse_checkout")

    def test_verifier_compact_failure_and_selected_evidence(self):
        from verifier.change_evidence import compact_status, select_check_evidence
        self.configure(self.check("orders", "test", "dummy"), self.check("payments", "test", "crash"))
        # Replace the command for the second check so it cannot emit a report.
        policy = json.loads(self.policy.read_bytes())
        command = ["{python}", "-c", "raise SystemExit(42)"]
        policy["checks"][1]["command"] = {"posix": command, "windows": command}
        self.policy.write_text(json.dumps(policy), encoding="utf-8")
        code, report = self.run_cli()
        self.assertEqual(code, 1, report)
        compact = compact_status(report)
        diagnostic = compact["checkResults"][1]["diagnostic"]
        self.assertEqual(diagnostic["exitCode"], 42)
        self.assertIn("reports", diagnostic["reason"])
        self.assertEqual(diagnostic["evidence"], "payments-1")
        pending = {**report, "state": "running", "activeCheck": {"id": "payments", "kind": "test"}, "results": report["results"][:1]}
        self.assertEqual(compact_status(pending)["activeCheck"]["id"], "payments")
        self.assertIsNone(select_check_evidence(pending, "payments")["result"])
        result = subprocess.run([sys.executable, *self.cli("status", report["runId"], "--check-id", "payments")],
                                env=self.env, capture_output=True, text=True, timeout=15)
        selected = json.loads(result.stdout)
        self.assertEqual(selected["result"]["id"], "payments")
        self.assertNotIn("results", selected)
        self.assertEqual(selected["currentness"], "current")
        with self.assertRaisesRegex(ValueError, "selected check"):
            select_check_evidence(report, "unknown")

    def test_repeats_reuse_git_metadata_and_keep_each_checkout_fresh(self):
        from verifier import change_checkout, change_verification

        self.configure(self.regression())
        plan = change_verification.describe(self.project, self.policy, base=self.base)
        run = change_verification.prepare_run(self.root / "runs", plan)
        with patch.object(change_checkout, "git", wraps=change_checkout.git) as git:
            result = change_verification.run_checks(run)
        self.assertEqual(result["verdict"], "supported", result)
        calls = [call.args for call in git.call_args_list]
        self.assertEqual(sum("--git-path" in args for args in calls), 1)
        self.assertEqual(sum(args[1] == "ls-tree" for args in calls), 1)
        self.assertEqual(len({args[0] for args in calls if args[1] == "init"}), 4)
        self.assertEqual(result["checkoutMode"], "full")
        self.assertGreaterEqual(result["candidateSnapshotSeconds"], 0)
        timing = result["results"][0]["timing"]
        self.assertEqual(timing["checkoutCount"], 4)
        self.assertGreaterEqual(timing["elapsedSeconds"], timing["checkoutSeconds"])

    def test_resilience_removes_only_its_own_fault_after_a_failed_command(self):
        requests = []

        class ToxiproxyFixture(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.command, self.path, body))
                self.send_response(201)
                self.end_headers()

            def do_DELETE(self):
                requests.append((self.command, self.path, None))
                self.send_response(204)
                self.end_headers()

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'toxiproxy_proxy_received_bytes_total{direction="downstream",proxy="other"} 42\n')

        with ThreadingHTTPServer(("127.0.0.1", 0), ToxiproxyFixture) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(thread.join, 5)
            self.configure(self.check("timeout", "resilience", "flaky", fault={
                "controlPort": server.server_port, "proxy": "checkout-fixture",
                "type": "timeout", "milliseconds": 150,
            }))
            try:
                status, report = self.run_cli()
                second_status, second_report = self.run_cli()
            finally:
                server.shutdown()
        self.assertEqual(status, 1, report)
        self.assertEqual(report["results"][0]["verdict"], "failed")
        self.assertEqual(second_status, 1, second_report)
        self.assertEqual(second_report["results"][0]["verdict"], "inconclusive")
        self.assertIn("No traffic", second_report["results"][0]["attempts"][0]["reason"])
        name = requests[0][2]["name"]
        self.assertEqual(name, f"injector-{report['runId']}")
        self.assertEqual(requests[0][2]["attributes"], {"timeout": 150})
        self.assertEqual(requests[1], ("DELETE", f"/proxies/checkout-fixture/toxics/{name}", None))

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Install requirements-mcp.txt for STDIO coverage")
    def test_stdio_instructions_run_reconnect_and_cancel(self):
        (self.project / "selected").mkdir()
        (self.project / "selected/input.txt").write_text("required directory", encoding="utf-8")
        self.git("add", "selected")
        self.git("commit", "-qm", "Define sparse input directory")
        fixture, pit = self.mutation_preservation_base(f'<mutations>{pit_mutant("KILLED", 4)}</mutations>')
        detail, architecture = self.architecture_store()
        sparse = {"sparseCheckout": ["selected"]} if sparse_git_available(self.project) else {}
        self.configure({**self.regression(), "paths": ["orders.txt", "regression_test.py"]},
                       self.check("slow", "test", "slow", paths=["unrelated"],
                                  environmentInputs=["VERIFIER_TEST_COUNTER"]),
                       self.check("keep", "test-preservation", "modules", paths=["unrelated"],
                                  reports=["*/output.xml"], **sparse),
                       {**pit, "paths": [fixture.name]},
                       {**architecture, "paths": ["architecture-rules"]},
                       claims=[self.order_claim("order-fix"),
                               {"id": "suite", "description": "Keep module tests", "requiredChecks": ["keep"]},
                               {"id": "strength", "description": "Preserve mutant kills", "requiredChecks": ["pit"]},
                               {"id": "architecture", "description": "Preserve rules", "requiredChecks": ["arch"]}])
        asyncio.run(self.exercise_stdio(fixture, detail, "sparse" if sparse else "full"))

    async def exercise_stdio(self, mutation_fixture, architecture_detail, checkout_mode):
        from mcp.client.session import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        entry = INJECTOR
        if os.name == "nt":
            # Start the broker outside the MCP client's Job Object. Keep it separate from user sessions.
            checkout = self.root / "injector"
            checkout.mkdir()
            for package in ("verifier", "injector_core", "plugins", "schemas"):
                shutil.copytree(ROOT / package, checkout / package,
                                ignore=shutil.ignore_patterns("__pycache__", ".gradle", "build"))
            entry = checkout / INJECTOR.name
            shutil.copyfile(INJECTOR, entry)

            def broker(action):
                result = subprocess.check_output([sys.executable, str(entry), "sandbox", "broker", action],
                                                 env=self.env, timeout=25)
                return json.loads(result)

            started = broker("start")
            self.assertEqual(started["status"], "running", started)
            self.addCleanup(broker, "stop")
        client_env = self.env if os.name != "nt" else {**self.env, "VERIFIER_TEST_MCP_CLIENT": "client-only"}
        if os.name == "nt":
            client_env.pop("VERIFIER_TEST_COUNTER")
        parameters = StdioServerParameters(command=sys.executable, args=[str(entry), *self.cli("mcp")[1:]],
                                            env=client_env, cwd=str(entry.parent))

        async def call(client, tool, arguments):
            result = await asyncio.wait_for(client.call_tool(tool, arguments), timeout=25)
            self.assertFalse(result.is_error, result)
            return json.loads(result.content[0].text)

        if os.name == "nt":
            other_env = {**self.env, "INJECTOR_VERIFIER_DATA": str(self.root / "other-storage")}
            other = StdioServerParameters(command=sys.executable, args=parameters.args, env=other_env, cwd=str(entry.parent))
            async with stdio_client(other) as streams, ClientSession(*streams) as client:
                await asyncio.wait_for(client.initialize(), timeout=15)
                refused = await call(client, "change_run", {"base": self.base, "checks": ["order-fix"]})
                self.assertEqual(refused.get("state"), "blocked", refused)
                self.assertEqual(refused["reasonCode"], "broker_storage_mismatch")
                self.assertIn("INJECTOR_VERIFIER_DATA", refused["reason"])
                self.assertFalse(Path(self.env["INJECTOR_VERIFIER_DATA"]).exists())

        async with stdio_client(parameters) as streams, ClientSession(*streams) as client:
            initialized = await asyncio.wait_for(client.initialize(), timeout=15)
            self.assertIn("Start with the project's targeted tests", initialized.instructions)
            self.assertIn("when the user requests it, repository policy requires it", initialized.instructions)
            refused = await call(client, "change_plan", {"project": str(self.root)})
            self.assertEqual(refused["state"], "blocked", refused)
            doctor = await call(client, "change_doctor", {})
            self.assertEqual(doctor["state"], "ready", doctor)
            planned = await call(client, "change_plan", {"checks": ["slow"]})
            self.assertEqual(planned["state"], "planned", planned)
            self.assertNotIn("issues", planned)
            self.assertEqual(doctor["claims"][0]["id"], "order-once")
            self.assertEqual((await call(client, "change_doctor", {"project": str(self.root)}))["state"], "blocked")
            run = await call(client, "change_run", {"base": self.base, "claim_id": "order-once", "affected": True,
                                                     "project": str(self.project)})
            self.assertIn("runId", run)
            active = await call(client, "change_status", {"run_id": run["runId"]})
            self.assertIn(active["state"], {"queued", "running", "complete"},
                          (active, (Path(run["evidencePath"]) / "worker.log").read_text(errors="replace")))
        async with stdio_client(parameters) as streams, ClientSession(*streams) as client:
            await asyncio.wait_for(client.initialize(), timeout=15)
            history = await call(client, "change_list", {"limit": 1})
            self.assertEqual(history["runs"][0]["runId"], run["runId"])
            self.assertEqual(history["runs"][0]["claimId"], "order-once")
            self.assertEqual((await call(client, "change_list", {"project": str(self.root)}))["state"], "blocked")
            result = await call(client, "change_status", {"run_id": run["runId"], "wait_ms": 10000, "compact": True})
            self.assertEqual(result.get("verdict"), "supported",
                             (result, (Path(run["evidencePath"]) / "worker.log").read_text(errors="replace")))
            self.assertEqual((result["completedChecks"], result["totalChecks"]), (1, 1))
            self.assertEqual(result["checkResults"], [{"id": "order-fix", "verdict": "proved"}])
            self.assertNotIn("results", result)
            saved = await call(client, "change_evidence", {"run_id": run["runId"]})
            self.assertEqual(saved["candidateSha256"], run["candidateSha256"])
            self.assertIn("results", saved)
            self.assertEqual(saved["claimVerdict"], "supported")
            self.assertEqual(saved["policyVerdict"], "incomplete")
            selected = await call(client, "change_evidence", {"run_id": run["runId"], "check_id": "order-fix"})
            self.assertEqual(selected["result"], saved["results"][0])
            self.assertNotIn("results", selected)
            self.assertEqual((await call(client, "change_gate", {"run_id": run["runId"]}))["verdict"], "incomplete")
            gate = await call(client, "change_gate", {"run_id": run["runId"], "claim_id": "order-once", "base": self.base})
            self.assertEqual(gate["verdict"], "supported", gate)
            comparison = await call(client, "change_run", {"base": self.base, "claim_id": "suite",
                                                            "keep_failed_checkouts": True})
            args = {"run_id": comparison["runId"]}
            result = await call(client, "change_status", {**args, "wait_ms": 10000})
            self.assertEqual(result["checkoutMode"], checkout_mode)
            self.assertEqual(result["results"][0]["lostTests"][0]["directory"], "orders")
            retained = result["results"][0]["retainedCheckouts"]
            self.assertEqual(len(retained), 2)
            self.assertTrue(all((Path(result["evidencePath"]) / copy["path"]).is_dir() for copy in retained))
            gate = await call(client, "change_gate", {**args, "claim_id": "suite", "base": self.base})
            self.assertEqual(gate["verdict"], "needs_attention", gate)
            mutation_fixture.write_text(f'<mutations>{pit_mutant("NO_COVERAGE", 4)}</mutations>', encoding="utf-8")
            mutation = await call(client, "change_run", {"base": self.base, "claim_id": "strength"})
            args = {"run_id": mutation["runId"]}
            result = await call(client, "change_status", {**args, "wait_ms": 10000})
            self.assertEqual(result["results"][0]["lostMutants"][0]["candidateStatus"], "NO_COVERAGE")
            gate = await call(client, "change_gate", {**args, "claim_id": "strength", "base": self.base})
            self.assertEqual(gate["verdict"], "needs_attention", gate)
            architecture = await call(client, "change_run", {"claim_id": "architecture"})
            args = {"run_id": architecture["runId"]}
            result = await call(client, "change_status", {**args, "wait_ms": 10000})
            self.assertEqual(result["results"][0]["attempts"][0]["resolvedViolations"], 0)
            gate_args = {**args, "claim_id": "architecture"}
            self.assertEqual((await call(client, "change_gate", gate_args))["verdict"], "supported")
            architecture_detail.write_bytes(b"")
            self.assertEqual((await call(client, "change_gate", gate_args))["currentness"], "stale")
            slow = await call(client, "change_run", {"base": self.base, "checks": ["slow"]})
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                running = await call(client, "change_status", {"run_id": slow["runId"], "compact": True})
                if running.get("activeCheck"):
                    break
                await asyncio.sleep(0.2)
            self.assertEqual(running["activeCheck"]["id"], "slow")
            await call(client, "change_cancel", {"run_id": slow["runId"]})
            stopped = await call(client, "change_status", {"run_id": slow["runId"], "wait_ms": 10000})
            self.assertEqual(stopped["state"], "cancelled", stopped)
