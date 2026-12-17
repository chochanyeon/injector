import importlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


demo = importlib.import_module("examples.demo.parcel-quote.seed")


class ParcelDemoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.observation = Path(temp.name) / "observation.json"
        self.observation.write_text(json.dumps({
            "calls": [{"responseFields": {"/baseCents": 1200}}],
            "target": {"fields": {"/totalCents": 1400}},
        }), encoding="utf-8")

    def test_gate_uses_change_id_and_seed_base_after_pending_http_and_reset(self):
        calls = []
        replies = iter([
            {"status": "ready"}, {"sessionId": "ours"}, {"status": "starting"}, {"status": "ready"},
            {"runId": "http"}, {"status": "running"},
            {"status": "complete", "verdict": "PASS", "observation": str(self.observation)},
            {"status": "reset"}, {"runId": "change", "verdict": "supported", "evidencePath": "logs"},
            {"verdict": "supported", "currentness": "current"},
        ])

        def invoke(*args):
            calls.append(args)
            return next(replies)

        with patch.object(demo, "injector", invoke):
            result = demo.verify(self.inputs())
        self.assertEqual(result["verdict"], "supported")
        self.assertEqual((result["baseCents"], result["totalCents"]), (1200, 1400))
        self.assertIn("http", calls[6])
        self.assertEqual(calls[7], ("sandbox", "reset", "--session", "ours", "--confirm"))
        self.assertEqual(calls[-1][:3], ("verify-change", "gate", "change"))
        self.assertIn("seed-sha", calls[-1])

    def test_inconclusive_http_still_resets_and_skips_change_run(self):
        with patch.object(demo, "injector", side_effect=[
            {"status": "ready"}, {"sessionId": "ours"}, {"status": "ready"}, {"runId": "http"},
            {"status": "complete", "verdict": "INCONCLUSIVE"}, {"status": "reset"},
        ]) as invoke:
            with self.assertRaisesRegex(RuntimeError, "INCONCLUSIVE"):
                demo.verify(self.inputs())
        self.assertEqual(invoke.call_args.args, ("sandbox", "reset", "--session", "ours", "--confirm"))

    def test_invalid_explicit_home_fails_before_seeding(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"JAVA_HOME": tmp}):
            with self.assertRaisesRegex(RuntimeError, "JAVA_HOME"):
                demo.java_home()

    def test_busy_port_names_the_blocker_without_dumping_the_plan(self):
        failure = {"springValues": {}, "error": {"code": "port_in_use", "message": "gateway port 19841 busy"}}
        with patch.object(demo, "run", side_effect=RuntimeError(json.dumps(failure))):
            with self.assertRaisesRegex(RuntimeError, "^port_in_use: gateway port 19841 busy$"):
                demo.injector("sandbox", "check")

    def test_interrupt_cancels_startup_before_reset(self):
        with patch.object(demo, "injector", side_effect=[
            {"status": "ready"}, {"sessionId": "ours"}, KeyboardInterrupt,
            {"status": "starting"}, {"status": "cancelling"}, {"status": "cancelled"}, {"status": "reset"},
        ]) as invoke:
            with self.assertRaises(KeyboardInterrupt):
                demo.verify(self.inputs())
        self.assertEqual(invoke.call_args_list[4].args, ("sandbox", "cancel", "--session", "ours"))
        self.assertEqual(invoke.call_args.args, ("sandbox", "reset", "--session", "ours", "--confirm"))

    def test_stale_gate_does_not_report_success(self):
        with patch.object(demo, "injector", side_effect=[
            {"status": "ready"}, {"sessionId": "ours"}, {"status": "ready"}, {"runId": "http"},
            {"status": "complete", "verdict": "PASS", "observation": str(self.observation)},
            {"status": "reset"}, {"runId": "change"}, {"verdict": "supported", "currentness": "stale"},
        ]):
            with self.assertRaisesRegex(RuntimeError, "stale"):
                demo.verify(self.inputs())

    def test_existing_checkout_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "keep"
            marker.write_text("mine", encoding="utf-8")
            with patch("sys.argv", ["seed.py", "--output", tmp]), patch("sys.stderr"):
                with self.assertRaises(SystemExit) as exit:
                    demo.main()
            self.assertEqual(exit.exception.code, 1)
            self.assertEqual(list(Path(tmp).iterdir()), [marker])

    @staticmethod
    def inputs():
        return dict(project="checkout", registry="registry.json", scenario="scenario.json",
                    base="seed-sha", policy="policy.json")
