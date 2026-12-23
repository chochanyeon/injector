from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from injector_core import sandbox, sandbox_logs


class SandboxStorageTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        scope = patch.object(sandbox, "ROOT", self.root)
        scope.start()
        self.addCleanup(scope.stop)

    def session(self, identity, checkout="source", status="stopped"):
        session = sandbox.Session(identity * 32)
        session.directory.mkdir(parents=True)
        session.state = {"sessionId": session.id, "status": status, "attempt": 1,
                         "input": {"project": str(self.root / checkout), "registry": str(self.root / "registry.json"),
                                   "target": "main"},
                         "nodes": {"main": {"runner": "process", "endpoints": {}}}}
        session.update()
        return session

    def file(self, session, relative, content):
        path = session.directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_inventory_reports_categories_totals_scope_and_limit(self):
        first, second = self.session("a"), self.session("b", "other")
        self.file(first, "log-main.txt", b"log")
        self.file(first, "snapshots/one/volume.tar", b"seed")
        self.file(first, "data/db", b"db")
        self.file(first, "restore-work/tmp/staged/db", b"staged")
        self.file(first, "attempt-2/verifications/report.json", b"result")
        self.file(first, "data-jobs/job/status.json", b"job")
        self.file(second, "data/db", b"x" * 4096)
        all_sessions = sandbox.dispatch("storage", limit=1)
        self.assertEqual(all_sessions["sessionCount"], 2, all_sessions)
        self.assertEqual(all_sessions["truncated"], 1)
        self.assertEqual(all_sessions["sessions"][0]["sessionId"], second.id)
        self.assertEqual(all_sessions["categories"]["scratch"], 4098)
        scoped = sandbox.dispatch("storage", scope={"project": first.state["input"]["project"]})
        self.assertEqual(scoped["sessionCount"], 1, scoped)
        self.assertEqual(scoped["categories"] | {"evidence": 0},
                         {"nodeLogs": 3, "snapshots": 4, "scratch": 2, "restoreStaging": 6,
                          "verification": 6, "dataJobs": 3, "evidence": 0})
        self.assertEqual(scoped["bytes"], sum(scoped["categories"].values()))
        self.assertFalse(scoped["partial"])
        denied = sandbox.dispatch("storage", session=second.id, scope={"project": first.state["input"]["project"]})
        self.assertEqual(denied["error"]["code"], "unknown_session")
        self.assertEqual(sandbox.dispatch("storage", limit=0)["error"]["code"], "invalid_storage_limit")

    def test_prune_requires_fresh_preview_and_invalidates_old_cursor(self):
        session = self.session("a")
        path = session.log_path("main")
        sandbox_logs.capture(BytesIO(b"old\n"), path, [])
        self.file(session, "log-main.oversized-lines", b"")
        keep = [self.file(session, name, b"keep") for name in
                ("snapshots/one/status.json", "verifications/one/report.json", "data/db", "worker.log")]
        previous = sandbox.dispatch("logs", session=session.id)
        preview = sandbox.dispatch("prune-logs", session=session.id)
        self.assertEqual(preview["status"], "preview", preview)
        sandbox_logs.capture(BytesIO(b"later\n"), path, [])
        rejected = sandbox.dispatch("prune-logs", session=session.id, confirm=True, token=preview["previewToken"])
        self.assertEqual(rejected["error"]["code"], "log_prune_preview_changed")
        self.assertTrue(path.exists())
        preview = sandbox.dispatch("prune-logs", session=session.id)
        applied = sandbox.dispatch("prune-logs", session=session.id, confirm=True, token=preview["previewToken"])
        self.assertEqual(applied["status"], "pruned", applied)
        self.assertEqual(applied["removedFiles"], preview["fileCount"])
        self.assertEqual(applied["removedBytes"], preview["bytes"])
        self.assertFalse(path.exists())
        self.assertTrue(all(file.read_bytes() == b"keep" for file in keep))
        sandbox_logs.capture(BytesIO(b"new\n"), path, [])
        stale = sandbox.dispatch("logs", session=session.id, cursor=previous["cursor"])
        self.assertEqual(stale["error"]["code"], "invalid_cursor")
        fresh = sandbox.dispatch("logs", session=session.id)
        self.assertEqual([event["text"] for event in fresh["events"]], ["new"])
        self.assertEqual(sandbox.dispatch("logs", session=session.id, cursor=fresh["cursor"])["events"], [])

    def test_prune_blocks_active_worker_and_missing_token(self):
        session = self.session("a", status="ready")
        path = self.file(session, "log-main.txt", b"data")
        self.assertEqual(sandbox.dispatch("prune-logs", session=session.id)["error"]["code"], "log_prune_requires_stop")
        session.update(status="stopped")
        with patch.object(sandbox, "_worker_alive", return_value=True):
            blocked = sandbox.dispatch("prune-logs", session=session.id)
        self.assertEqual(blocked["error"]["code"], "log_prune_requires_stop")
        self.assertEqual(sandbox.dispatch("prune-logs", session=session.id, confirm=True)["error"]["code"],
                         "log_prune_preview_changed")
        self.assertTrue(path.exists())

    def test_inventory_skips_special_paths_without_traversal(self):
        session = self.session("a")
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "unrelated").write_bytes(b"outside")
        link = session.directory / "link"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.assertFalse(link.exists())
            return
        result = sandbox.dispatch("storage", session=session.id)
        self.assertTrue(result["partial"])
        self.assertEqual(result["sessions"][0]["skippedLinksOrSpecialFiles"], 1)
        self.assertEqual(result["sessions"][0]["fileCount"], 1)
