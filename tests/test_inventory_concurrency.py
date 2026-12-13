import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_runtime import free_port


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/demo/inventory-race"


@unittest.skipUnless(shutil.which("git"), "Git is required")
class InventoryConcurrencyTests(unittest.TestCase):
    def test_inventory_race_and_unconfirmed_outcome(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory).resolve()
            project = work / "project"
            shutil.copytree(DEMO, project)
            variant = project / "registry.json"
            registry = json.loads(variant.read_bytes())
            node = registry["nodes"][0]["variants"]["local"]
            port = free_port()
            node["env"]["APP_PORT"] = str(port)
            node["endpoints"]["http"]["bind"]["port"] = port
            node["endpoints"]["http"]["addresses"]["host"]["port"] = port
            variant.write_text(json.dumps(registry), encoding="utf-8")

            git_executable = shutil.which("git")

            def git(*args):
                subprocess.run([git_executable, "-C", str(project), *args], check=True, capture_output=True)

            git("init", "-q")
            git("add", ".")
            git("-c", "user.name=Verifier Test", "-c", "user.email=test@local", "commit", "-qm", "Inventory fixture")
            service = project / "service.py"
            source = service.read_text(encoding="utf-8")
            env = {**os.environ, "PATH": str(Path(git_executable).parent),
                   "INJECTOR_VERIFIER_DATA": str(work / "runs")}
            cli = [sys.executable, str(ROOT / "injector.py"), "verify-change"]
            args = ["--project", str(project), "--policy", str(project / "policy.json")]
            for defect, expected in (("", "passed"), ("oversell", "failed"), ("duplicate", "failed"),
                                     ("lost-response", "inconclusive"), ("", "passed")):
                with self.subTest(defect=defect):
                    service.write_text(source.replace('DEFECT = ""', f'DEFECT = "{defect}"'), encoding="utf-8")
                    run = subprocess.run([*cli, "run", *args], env=env, capture_output=True, text=True, timeout=60)
                    self.assertEqual(run.returncode, int(expected != "passed"), run.stdout + run.stderr)
                    report = json.loads(run.stdout)
                    result = report["results"][0]
                    self.assertEqual(result["verdict"], expected, result)
                    self.assertEqual(len(result["history"]), 100)
                    totals = result["outcomes"]
                    if defect == "oversell":
                        self.assertGreater(totals["accepted"], 10)
                    elif defect == "duplicate":
                        self.assertEqual(result["final"]["actual"]["fields"]["/events"], 20)
                    elif defect == "lost-response":
                        self.assertEqual(totals["unknown"], 1)
                    else:
                        self.assertEqual(totals, {"accepted": 10, "rejected": 90, "unknown": 0})
                    gate = subprocess.run([*cli, "gate", report["runId"], *args], env=env, capture_output=True,
                                          text=True, timeout=15)
                    self.assertEqual(gate.returncode, run.returncode, gate.stdout + gate.stderr)
