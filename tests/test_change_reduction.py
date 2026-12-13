import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from test_change_verification import sparse_git_available


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = """\
from pathlib import Path
import xml.etree.ElementTree as ET

left = Path('left.txt').read_text() == '1'
right = Path('right.txt').read_text() == '1'
compile_error = Path('z-build.txt').read_text() == 'broken'
if compile_error and not left:
    raise SystemExit(2)
suite = ET.Element('testsuite')
case = ET.SubElement(suite, 'testcase', classname='Inventory', name='order')
if left and right:
    ET.SubElement(case, 'failure', type='AssertionError', message='duplicate-accounting')
elif Path('z-unrelated.txt').read_text() == 'unrelated-failure':
    ET.SubElement(case, 'failure', type='AssertionError', message='different failure')
ET.ElementTree(suite).write('junit.xml')
raise SystemExit(case.find('failure') is not None)
"""


@unittest.skipUnless(shutil.which("git"), "Git is required")
class ChangeReductionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.git("init", "-q")
        for name in ("left.txt", "right.txt", "z-build.txt", "z-unrelated.txt"):
            self.write(name, "0")
        self.write("verify.py", FIXTURE)
        self.commit("Reviewed baseline")
        self.base = self.git("rev-parse", "HEAD")
        self.policy = self.root / "policy.json"
        command = ["{python}", "verify.py"]
        check = {"id": "inventory", "kind": "regression", "command": {"windows": command, "posix": command},
                 "reports": ["junit.xml"], "testFiles": ["verify.py"], "test": "Inventory#order",
                 "failureContains": "duplicate-accounting"}
        self.policy.write_text(json.dumps({"schemaVersion": 1, "checks": [check]}), encoding="utf-8")

    def write(self, name, value):
        (self.project / name).write_text(value, encoding="utf-8")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.project), *args], text=True).strip()

    def commit(self, name):
        self.git("add", ".")
        self.git("-c", "user.name=Verifier Test", "-c", "user.email=test@local", "commit", "-qm", name)

    def reduce(self, mode, *, trials=32, output="evidence"):
        command = [sys.executable, str(ROOT / "injector.py"), "verify-change", "reduce",
                   "--project", str(self.project), "--policy", str(self.policy), "--base", self.base,
                   "--check", "inventory", "--mode", mode, "--max-trials", str(trials), "--output", str(self.root / output)]
        run = subprocess.run(command, capture_output=True, text=True, timeout=120, env=os.environ.copy())
        return run.returncode, json.loads(run.stdout)

    def test_reduce_two_interacting_files_and_skip_a_nonbuilding_subset(self):
        (self.project / "selected").mkdir()
        (self.project / "other").mkdir()
        self.write("selected/input.txt", "required directory")
        self.write("other/input.txt", "outside the cone")
        self.commit("Scoped modules")
        self.base = self.git("rev-parse", "HEAD")
        policy = json.loads(self.policy.read_bytes())
        sparse = sparse_git_available(self.project)
        if sparse:
            policy["checks"][0]["sparseCheckout"] = ["selected"]
        self.policy.write_text(json.dumps(policy), encoding="utf-8")
        self.write("other/input.txt", "unrelated edit")
        for name, value in (("left.txt", "1"), ("right.txt", "1"), ("z-build.txt", "broken"), ("z-unrelated.txt", "noise")):
            self.write(name, value)
        dirty = self.git("status", "--porcelain=v1")
        code, report = self.reduce("files")
        self.assertEqual(code, 0, report)
        self.assertEqual(report["files"], ["left.txt", "right.txt"])
        if sparse:
            self.assertTrue(all("other/input.txt" not in trial["files"] for trial in report["trials"]))
        self.assertTrue(report["oneMinimal"])
        self.assertTrue(any(trial["verdict"] == "inconclusive" for trial in report["trials"]))
        self.assertEqual(report["trials"][-1]["verdict"], "expected_failure")
        with ZipFile(self.root / "evidence" / report["archive"]) as artifact:
            self.assertEqual(set(artifact.namelist()), {"left.txt", "right.txt", "verify.py"})
        self.assertEqual(self.git("status", "--porcelain=v1"), dirty)
        code, bounded = self.reduce("files", trials=4, output="bounded")
        self.assertEqual(code, 1, bounded)
        self.assertLessEqual(len(bounded["trials"]), 4)
        self.assertEqual(bounded["reason"], "Trial budget reached")
        self.assertFalse(bounded["oneMinimal"])

    def test_bisect_finds_first_matching_commit_with_verified_parent(self):
        self.write("left.txt", "1")
        self.commit("First half")
        parent = self.git("rev-parse", "HEAD")
        self.write("right.txt", "1")
        self.commit("Interaction")
        first_bad = self.git("rev-parse", "HEAD")
        self.write("z-unrelated.txt", "noise")
        self.commit("Later edit")
        head = self.git("rev-parse", "HEAD")
        code, report = self.reduce("commits")
        self.assertEqual(code, 0, report)
        self.assertEqual((report["firstBadCommit"], report["passingParent"]), (first_bad, parent))
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("status", "--porcelain=v1"), "")

    def test_bisect_accepts_quoted_term_from_git_2_56(self):
        from verifier.change_reduction import _bisect

        base, head = "a" * 40, "b" * 40
        output = f"{head} is the first 'bad' commit\n"
        with (patch("verifier.change_reduction.git", return_value=f"{head}\n{base}\n".encode()),
              patch("verifier.change_reduction.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, stdout=output, stderr=""))):
            result = _bisect(self.project, base, head, lambda _: self.fail("Unexpected trial"), self.root)
        self.assertEqual(result, head)

    def test_bisect_stops_if_git_does_not_advance(self):
        from verifier.change_reduction import ReductionStopped, _bisect

        base, head = "a" * 40, "b" * 40
        responses = [f"{head}\n{base}\n".encode(), head.encode(), head.encode()]
        with (patch("verifier.change_reduction.git", side_effect=responses),
              patch("verifier.change_reduction.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, stdout="", stderr=""))):
            with self.assertRaisesRegex(ReductionStopped, "revisited"):
                _bisect(self.project, base, head, lambda _: "expected_failure", self.root)

    def test_bisect_keeps_nonbuilding_and_unrelated_commits_uncertain(self):
        self.write("z-build.txt", "broken")
        self.commit("Unbuildable intermediate")
        self.write("left.txt", "1")
        self.write("z-unrelated.txt", "unrelated-failure")
        self.commit("Different assertion")
        self.write("right.txt", "1")
        self.write("z-unrelated.txt", "0")
        self.commit("Matching assertion")
        code, report = self.reduce("commits")
        self.assertEqual(code, 1, report)
        self.assertNotIn("firstBadCommit", report)
        self.assertGreaterEqual(sum(trial["verdict"] == "inconclusive" for trial in report["trials"]), 2)
        self.assertEqual(self.git("status", "--porcelain=v1"), "")

    def test_cancelled_reduction_keeps_a_report_and_removes_scratch(self):
        from verifier.change_reduction import reduce_change
        from verifier.change_verification import Cancelled

        output = self.root / "cancelled"
        with patch("verifier.change_reduction._observe", side_effect=Cancelled):
            result = reduce_change(self.project, self.policy, self.base, "inventory", "files", 8, output)
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual([path.name for path in output.iterdir()], ["report.json"])
        self.assertEqual(self.git("status", "--porcelain=v1"), "")

    def test_unstable_assertion_stops_the_search(self):
        from verifier.change_reduction import reduce_change

        attempts = [{"verdict": "passed"}, {"verdict": "expected_failure"}]
        with patch("verifier.change_reduction._observe", side_effect=attempts):
            result = reduce_change(self.project, self.policy, self.base, "inventory", "files", 8,
                                   self.root / "unstable")
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertEqual(result["reason"], "Reproduction was inconsistent across fresh attempts")
        self.assertEqual(len(result["trials"]), 1)
