from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from verifier.verify_environment import Verification


class SandboxVerificationTests(unittest.TestCase):
    def test_demo_failure_preserves_blocked_stage_and_runs_live_sandbox_checks_once(self):
        for blocked in ("shop-build", "spring-build", "python-dependencies", None):
            with self.subTest(blocked=blocked), TemporaryDirectory() as folder:
                verification = Verification(Path(folder))
                verification.java = "java"
                verification.node = "node"
                verification.mvn = "mvn"
                verification.bash = "bash"
                with (patch.object(verification, "stage", return_value=True),
                      patch.object(verification, "command", side_effect=lambda name, *a, **kw: name != blocked) as commands,
                      patch.object(verification, "python_tests") as full):
                    verification.run()
                live = [call for call in commands.call_args_list if call.args[0] == "sandbox-tests"]
                self.assertEqual(len(live), int(blocked in ("shop-build", "spring-build")))
                self.assertEqual(full.called, blocked is None)
                if blocked:
                    self.assertEqual(verification.stages[0]["status"], "NOT_RUN")
                    self.assertEqual(verification.stages[0]["id"], "python-tests")
                if live:
                    self.assertEqual(live[0].args[1][-1], "test_sandbox*.py")
                    env = live[0].kwargs["env"]
                    self.assertEqual((env["INJECTOR_TEST_PODMAN"], env["INJECTOR_TEST_MCP"]), ("1", "1"))
