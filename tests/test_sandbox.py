import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from uuid import uuid4

from injector_core.sandbox import Session, dispatch
from test_runtime import fixture, write_registry


class SandboxTests(unittest.TestCase):
    def wait_for_start(self, session):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            result = dispatch("status", session=session)
            if result["status"] not in ("starting", "queued"):
                return result
            time.sleep(0.1)
        self.fail(f"startup did not complete for {session}")

    def test_session_reconnects_masks_logs_and_resets_scratch(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            registry = root / "registry.json"
            data = fixture(root)
            variant = data["nodes"][0]["variants"]["local"]
            variant["env"]["PROBE_TOKEN"] = "fixture-do-not-log"
            variant["readiness"]["timeoutSeconds"] = 8
            command = variant["execution"]["command"]
            command[-1] = (
                "import os,time; from pathlib import Path; "
                "Path(os.environ['INJECTOR_SANDBOX_DATA'], 'test-state').write_text('state'); "
                "print('startup: ' + os.environ['PROBE_TOKEN'], flush=True); time.sleep(2.5); " + command[-1]
            )
            write_registry(root, data)
            inputs = {"registry": str(registry), "target": "main", "profile": "dummy", "request_id": uuid4().hex}
            result = dispatch("start", **inputs)
            session = result["sessionId"]
            try:
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    page = dispatch("logs", session=session, node="main", limit=1, wait_ms=250)
                    if page.get("events"):
                        break
                    time.sleep(0.1)
                self.assertEqual(page["events"][0]["text"], "startup: <redacted>")
                self.assertEqual(dispatch("status", session=session)["status"], "starting")
                status = self.wait_for_start(session)
                self.assertEqual(status["status"], "ready", status)
                self.assertEqual(dispatch("start", **inputs)["sessionId"], session)
                self.assertEqual(dispatch("start", **{**inputs, "target": "other"})["error"]["code"], "request_conflict")
                self.assertEqual(dispatch("status", session=session, scope={"project": "another"})["error"]["code"],
                                 "unknown_session")
                self.assertNotIn("fixture-do-not-log", json.dumps(page))
                after = dispatch("logs", session=session, node="main", cursor=page["cursor"])
                self.assertNotIn("startup:", json.dumps(after["events"]))
                preview = dispatch("reset", session=session, preview=True)
                scratch = Path(preview["scratch"])
                self.assertTrue((scratch / "main/test-state").is_file())
                self.assertEqual(dispatch("stop", session=session)["status"], "stopped")
                self.assertTrue(scratch.is_dir())
                self.assertEqual(dispatch("reset", session=session)["status"], "reset")
                self.assertEqual(dispatch("reset", session=session)["status"], "reset")
                self.assertFalse(scratch.exists())
                self.assertTrue(dispatch("logs", session=session, node="main")["events"])
                self.assertTrue(registry.is_file())
            finally:
                dispatch("reset", session=session)

    def test_intellij_target_writes_configuration_only_to_session_storage(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            variant = data["nodes"][0]["variants"]["local"]
            variant["execution"] = {"type": "intellij", "projectPath": ".", "module": "demo",
                                    "mainClass": "probe.Main", "runConfigPath": ".run/User.run.xml"}
            write_registry(root, data)
            result = dispatch("start", registry=str(root / "registry.json"), target="main", profile="dummy")
            session = result["sessionId"]
            try:
                status = self.wait_for_start(session)
                self.assertEqual(status["status"], "debug-ready", status)
                artifact = Path(status["result"]["runConfiguration"])
                self.assertTrue(artifact.is_relative_to(Session(session).directory) and artifact.is_file())
                self.assertFalse((root / ".run").exists())
            finally:
                dispatch("reset", session=session)

    def test_failed_sandbox_keeps_startup_log_after_rollback(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            command = data["nodes"][0]["variants"]["local"]["execution"]["command"]
            command[-1] = "print('startup blocked by test fixture', flush=True); raise SystemExit(2)"
            write_registry(root, data)
            result = dispatch("start", registry=str(root / "registry.json"), target="main", profile="dummy")
            session = result["sessionId"]
            try:
                status = self.wait_for_start(session)
                self.assertEqual(status["status"], "failed", status)
                self.assertFalse((Session(session).directory / "session.json").exists())
                page = dispatch("logs", session=session, node="main")
                self.assertEqual([event["text"] for event in page["events"]], ["startup blocked by test fixture"])
            finally:
                dispatch("reset", session=session)

    def test_clean_profile_rejects_foreign_or_writable_storage(self):
        session = Session(uuid4().hex)
        for config, service in (({"volumes": {"data": {"external": True}}}, {}),
                                ({}, {"volumes": ["./checkout:/data"]}),
                                ({}, {"volumes": ["./checkout:/data:ro,U"]}),
                                ({}, {"container_name": "shared"})):
            with self.subTest(config=config, service=service), self.assertRaisesRegex(ValueError, "sandbox"):
                session.check_compose(config, service)
        session.check_compose({"volumes": {"data": {}}}, {"volumes": ["data:/data", "./seed:/seed:ro"]})
