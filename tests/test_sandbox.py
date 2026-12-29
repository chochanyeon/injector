from copy import deepcopy
from contextlib import redirect_stderr
import errno
from io import BytesIO, StringIO, TextIOWrapper
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from injector_core import runtime, sandbox
from injector_core.runtime import check_requirements
from injector_core.sandbox import Session, dispatch
from injector_core.sandbox_logs import capture, read
from test_registry_imports import node, write_registry as write_import_registry
from test_runtime import fixture, free_port, process_variant, write_registry


class SandboxTests(unittest.TestCase):
    def test_session_read_rechecks_a_replaced_file_and_rejects_null(self):
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = Session("a" * 32)
            session.directory.mkdir(parents=True)
            state = {"sessionId": session.id, "status": "queued", "nodes": {},
                     "input": {"registry": "registry.json", "project": folder}}
            session.state_path.write_text(json.dumps(state), encoding="utf-8")
            with patch.object(Path, "read_text", side_effect=[FileNotFoundError(), json.dumps(state)]):
                self.assertEqual(session.read_state(), state)
            session.state_path.write_text("null", encoding="utf-8")
            with self.assertRaisesRegex(sandbox.SandboxError, "invalid sandbox status"):
                session.read_state()

    def test_start_creates_only_selected_fixtures_before_running_process(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            data["schemaVersion"] = "1.1"
            choices = data["nodes"][0]["variants"]
            execution = choices["local"]["execution"]
            execution["fixtureManifest"] = "files.json"
            execution["command"][-1] = "from pathlib import Path; assert Path('local/redis').is_file(); " + execution["command"][-1]
            choices["unused"] = process_variant(free_port())
            choices["unused"]["execution"]["fixtureManifest"] = "absent.json"
            (root / "redis.sample").write_bytes(b"localhost")
            (root / "files.json").write_text(json.dumps({"schemaVersion": 1, "files": [
                {"path": "local/redis", "template": "redis.sample"}]}), encoding="utf-8")
            request = {"registry": str(root / "registry.json"), "target": "main"}
            execution["fixtureManifest"] = "../outside.json"
            write_registry(root, data)
            self.assertNotEqual(dispatch("check", **request)["status"], "ready")
            execution["fixtureManifest"] = "files.json"
            write_registry(root, data)
            self.assertEqual(dispatch("check", **request)["status"], "ready")
            self.assertFalse((root / "local/redis").exists())
            result = dispatch("start", wait_ms=15000, **request)
            try:
                self.assertEqual(result["status"], "ready", result)
                self.assertEqual((root / "local/redis").read_bytes(), b"localhost")
            finally:
                dispatch("reset", session=result["sessionId"], confirm=True)

    def test_independent_dependencies_launch_together_and_publish_complete_evidence(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            main = data["nodes"][0]["variants"]["local"]
            main["dependencies"].append("other")
            other = deepcopy(data["nodes"][1])
            other["id"] = "other"
            other["variants"]["local"] = process_variant(free_port())
            data["nodes"].append(other)
            data["profiles"]["dummy"]["selections"]["other"] = "local"
            for node, sibling in (("dependency", "other"), ("other", "dependency")):
                variant = next(item for item in data["nodes"] if item["id"] == node)["variants"]["local"]
                command = variant["execution"]["command"]
                command[-1] = (
                    "from pathlib import Path; import time\n"
                    f"Path('{node}.started').touch()\n"
                    f"while not Path('{sibling}.started').exists(): time.sleep(0.05)\n"
                    + command[-1]
                )
                variant["readiness"]["timeoutSeconds"] = 10
            write_registry(root, data)
            result = dispatch("start", registry=str(root / "registry.json"), target="main", jobs=4, wait_ms=15000)
            session = result["sessionId"]
            try:
                self.assertEqual(result["status"], "ready", result)
                manifest = runtime._session(Session(session).directory)
                self.assertEqual({item["node"] for item in manifest["resources"]}, {"dependency", "other", "main"})
                self.assertEqual(manifest["resources"][-1]["node"], "main")
                evidence = json.loads(Path(result["environmentEvidence"]).read_bytes())
                self.assertEqual(set(evidence["processes"]), {"dependency", "other", "main"})
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_parallel_failure_drains_siblings_and_skips_dependent(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            main = data["nodes"][0]["variants"]["local"]
            main["dependencies"].append("broken")
            other = process_variant(free_port())
            other["execution"]["command"][-1] = "import time; time.sleep(0.5); raise SystemExit(3)"
            data["nodes"].append({"id": "broken", "kind": "infrastructure", "variants": {"local": other}})
            data["profiles"]["dummy"]["selections"]["broken"] = "local"
            write_registry(root, data)
            result = dispatch("start", registry=str(root / "registry.json"), target="main", jobs=2, wait_ms=15000)
            session = result["sessionId"]
            try:
                self.assertEqual(result["status"], "failed", result)
                self.assertEqual(result.get("error", {}).get("node"), "broken", result)
                self.assertFalse(runtime._session(Session(session).directory))
                self.assertEqual(dispatch("status", session=session)["nodes"]["main"]["phase"], "pending")
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_action_wait_rejects_invalid_deadline_before_side_effects(self):
        from injector_core import sandbox
        for operation in sandbox.WAITABLE_ACTIONS:
            with self.subTest(operation=operation), patch.object(sandbox, "start") as start, patch.object(sandbox, "_session") as lookup:
                args = ["--registry", "unused", "--target", "main"] if operation in ("start", "reuse") else ["--session", "a" * 32]
                options = vars(sandbox.argument_parser().parse_args([operation, *args, "--wait-ms", "20001"]))
                self.assertEqual(dispatch(**options)["error"]["code"], "invalid_wait")
                start.assert_not_called()
                lookup.assert_not_called()

    def test_pending_verify_wait_resumes_the_same_run(self):
        from injector_core import sandbox
        run = {"status": "queued", "runId": "b" * 32}
        with (patch.object(sandbox, "_session"), patch.object(sandbox, "verify", return_value=run),
              patch.object(sandbox, "verifications", return_value=dict(run))):
            reply = dispatch("verify", session="a" * 32, wait_ms=10)
        self.assertEqual(reply["nextAction"], {"tool": "sandbox_verifications", "arguments": {
            "session": "a" * 32, "run": run["runId"], "wait_ms": 10}})

    def test_reuse_detects_input_changes_even_when_file_size_is_identical(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            data["schemaVersion"] = "1.1"
            dependency = data["nodes"][1]["variants"]["local"]
            dependency["reuseInputs"] = ["fixtures"]
            seed = root / "fixtures" / "seed.json"
            seed.parent.mkdir()
            seed.write_bytes(b'{"amount":1}')
            write_registry(root, data)
            inputs = {"registry": str(root / "registry.json"), "target": "main", "wait_ms": 15000}
            started = dispatch("reuse", **inputs)
            session = started["sessionId"]
            try:
                self.assertEqual(started["status"], "ready", started)
                seed.write_bytes(b'{"amount":2}')
                rejected = dispatch("reuse", **inputs)
                self.assertEqual(rejected["error"]["code"], "dependency_settings_changed", rejected)
                self.assertEqual(rejected["runtimeAttempt"], 1)
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_reuse_refreshes_changed_target_but_rejects_changed_dependencies(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            inputs = {"registry": str(root / "registry.json"), "target": "main", "wait_ms": 15000}
            started = dispatch("reuse", **inputs)
            session = started["sessionId"]
            directory = Session(session).directory
            try:
                self.assertEqual((started["status"], started["reuseDecision"]), ("ready", "new"), started)
                resources = lambda: {item["node"]: item for item in runtime._session(directory)["resources"]}
                original = resources()
                data["nodes"][0]["variants"]["local"]["env"]["PROBE_VALUE"] = "new target value"
                write_registry(root, data)
                refreshed = dispatch("reuse", **inputs)
                self.assertEqual((refreshed["status"], refreshed["reuseDecision"], refreshed["sessionId"]),
                                 ("ready", "target-restart", session), refreshed)
                current = resources()
                self.assertEqual(original["dependency"], current["dependency"])
                self.assertNotEqual(original["main"]["created"], current["main"]["created"])
                data["nodes"][1]["variants"]["local"]["env"] = {"PROBE_VALUE": "changed dependency"}
                write_registry(root, data)
                rejected = dispatch("reuse", **inputs)
                self.assertEqual((rejected["status"], rejected["error"]["code"], rejected["runtimeAttempt"]),
                                 ("failed", "dependency_settings_changed", 2), rejected)
                self.assertEqual(resources(), current)
                self.assertEqual(dispatch("stop", session=session)["status"], "stopped")
                resumed = dispatch("reuse", **inputs)
                self.assertEqual((resumed["status"], resumed["reuseDecision"], resumed["sessionId"]),
                                 ("ready", "resume", session), resumed)
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_reuse_allows_target_environment_reference_but_checks_other_inherited_and_declared_values(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            data["nodes"][0]["variants"]["local"]["env"]["PROBE_VALUE"] = {"fromEnv": "FIXTURE_TARGET_VALUE"}
            write_registry(root, data)
            inputs = {"registry": str(root / "registry.json"), "target": "main", "wait_ms": 15000}
            with patch.dict(os.environ, {"FIXTURE_TARGET_VALUE": "initial-private-value", "FIXTURE_AMBIENT": "stable"}):
                started = dispatch("start", **inputs)
            session = started["sessionId"]
            directory = Session(session).directory
            try:
                self.assertEqual(started["status"], "ready", started)
                original = runtime._session(directory)
                with patch.dict(os.environ, {"FIXTURE_TARGET_VALUE": "updated-private-value", "FIXTURE_AMBIENT": "stable"}):
                    refreshed = dispatch("restart-target", session=session, wait_ms=15000)
                self.assertEqual(refreshed["status"], "ready", refreshed)
                current = runtime._session(directory)
                self.assertEqual(original["resources"][0], current["resources"][0])
                self.assertNotIn("updated-private-value", json.dumps(current))
                with patch.dict(os.environ, {"FIXTURE_TARGET_VALUE": "updated-private-value", "FIXTURE_AMBIENT": "changed"}):
                    blocked = dispatch("restart-target", session=session, wait_ms=15000)
                self.assertEqual(blocked["error"]["code"], "dependency_environment_changed", blocked)
                self.assertEqual(blocked["nextAction"]["tool"], "sandbox_restart")
                self.assertEqual(runtime._session(directory), current)
                data["nodes"][1]["variants"]["local"]["env"] = {"PROBE_VALUE": {"fromEnv": "FIXTURE_TARGET_VALUE"}}
                write_registry(root, data)
                with patch.dict(os.environ, {"FIXTURE_TARGET_VALUE": "updated-private-value", "FIXTURE_AMBIENT": "stable"}):
                    restarted = dispatch("restart", session=session, wait_ms=15000)
                self.assertEqual(restarted["status"], "ready", restarted)
                with patch.dict(os.environ, {"FIXTURE_TARGET_VALUE": "changed-dependency-value", "FIXTURE_AMBIENT": "stable"}):
                    blocked = dispatch("restart-target", session=session, wait_ms=15000)
                self.assertEqual(blocked["error"]["code"], "dependency_settings_changed", blocked)
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_scratch_snapshot_restores_exact_data_and_recovers_after_reset(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            fixture(root)
            started = dispatch("start", registry=str(root / "registry.json"), target="main", wait_ms=15000)
            session = started["sessionId"]
            scratch = Session(session).directory / "data" / "main"
            try:
                self.assertEqual(started["status"], "ready", started)
                self.assertEqual(dispatch("snapshot", session=session)["error"]["code"], "snapshot_requires_stop")
                self.assertEqual(dispatch("stop", session=session)["status"], "stopped")
                (scratch / "record").write_bytes(b"baseline")
                captured = dispatch("snapshot", session=session, name="seed")
                self.assertEqual(captured["status"], "captured", captured)
                saved = captured["snapshotId"]
                (scratch / "record").write_bytes(b"changed")
                (scratch / "new").write_bytes(b"extra")
                self.assertEqual(dispatch("restore", session=session, snapshot=saved)["status"], "preview")
                self.assertEqual((scratch / "record").read_bytes(), b"changed")
                restored = dispatch("restore", session=session, snapshot=saved, confirm=True)
                self.assertEqual(restored["status"], "restored", restored)
                self.assertEqual((scratch / "record").read_bytes(), b"baseline")
                self.assertFalse((scratch / "new").exists())
                backup = restored["backupSnapshot"]
                self.assertEqual(dispatch("restore", session=session, snapshot=backup, confirm=True)["status"], "restored")
                self.assertEqual((scratch / "record").read_bytes(), b"changed")
                self.assertEqual((scratch / "new").read_bytes(), b"extra")
                self.assertEqual(dispatch("reset", session=session, confirm=True)["status"], "reset")
                self.assertFalse(scratch.exists())
                stage = Session(session).directory / "restore-work"
                stage.mkdir()
                (stage / "interrupted").write_text("temporary copy", encoding="utf-8")
                self.assertEqual(dispatch("reset", session=session)["restoreStaging"], str(stage))
                self.assertEqual(dispatch("reset", session=session, confirm=True)["status"], "reset")
                self.assertFalse(stage.exists())
                self.assertEqual(dispatch("restore", session=session, snapshot=saved, confirm=True)["status"], "restored")
                self.assertEqual((scratch / "record").read_bytes(), b"baseline")
                self.assertEqual(dispatch("restart", session=session, wait_ms=15000)["status"], "ready")
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_snapshot_integrity_and_interrupted_restore_block_launch(self):
        from injector_core import sandbox_snapshots
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            fixture(root)
            started = dispatch("start", registry=str(root / "registry.json"), target="main", wait_ms=15000)
            session = started["sessionId"]
            directory = Session(session).directory
            scratch = directory / "data" / "main"
            try:
                self.assertEqual(started["status"], "ready", started)
                dispatch("stop", session=session)
                (scratch / "record").write_bytes(b"before")
                saved = dispatch("snapshot", session=session)["snapshotId"]
                snapshot_file = directory / "snapshots" / saved / "scratch" / "main" / "record"
                snapshot_file.write_bytes(b"tampered")
                rejected = dispatch("restore", session=session, snapshot=saved, confirm=True)
                self.assertEqual(rejected["error"]["code"], "snapshot_integrity", rejected)
                self.assertEqual((scratch / "record").read_bytes(), b"before")
                snapshot_file.write_bytes(b"before")
                (scratch / "record").write_bytes(b"later")
                copytree = sandbox_snapshots.shutil.copytree
                def fail_restore(source, destination, *args, **kwargs):
                    if destination.name == "staged":
                        raise OSError("simulated disk failure")
                    return copytree(source, destination, *args, **kwargs)
                with patch.object(sandbox_snapshots.shutil, "copytree", side_effect=fail_restore):
                    blocked = dispatch("restore", session=session, snapshot=saved, confirm=True)
                self.assertEqual(blocked["error"]["code"], "snapshot_staging_failed", blocked)
                self.assertEqual((scratch / "record").read_bytes(), b"later")
                self.assertIsNone(dispatch("snapshots", session=session)["pendingRestore"])
                rename = Path.rename
                def fail_install(source, target):
                    if source.name == "staged" and target == directory / "data":
                        raise OSError("simulated installation failure")
                    return rename(source, target)
                with patch.object(Path, "rename", fail_install):
                    failed = dispatch("restore", session=session, snapshot=saved, confirm=True)
                self.assertEqual(failed["status"], "restore_failed", failed)
                self.assertEqual((scratch / "record").read_bytes(), b"later")
                recovery = failed["pendingRestore"]["backupSnapshot"]
                self.assertEqual(dispatch("restart", session=session)["error"]["code"], "restore_pending")
                self.assertEqual(dispatch("snapshot-delete", session=session, snapshot=recovery, confirm=True)["error"]["code"],
                                 "restore_pending")
                self.assertEqual(dispatch("snapshots", session=session)["pendingRestore"], failed["pendingRestore"])
                self.assertEqual(dispatch("restore", session=session, snapshot=recovery, confirm=True)["status"], "restored")
                self.assertEqual((scratch / "record").read_bytes(), b"later")
                self.assertFalse((directory / "restore-work").exists())
                with patch.object(Path, "rename", fail_install):
                    failed = dispatch("restore", session=session, snapshot=saved, confirm=True)
                recovery = failed["pendingRestore"]["backupSnapshot"]
                (directory / "snapshots" / recovery / "snapshot.json").unlink()
                self.assertEqual(dispatch("restore", session=session, snapshot=saved, confirm=True)["status"], "restored")
                self.assertEqual((scratch / "record").read_bytes(), b"before")
                self.assertFalse((directory / "restore-work").exists())
                self.assertEqual(dispatch("snapshot-delete", session=session, snapshot=saved)["status"], "preview")
                self.assertTrue(snapshot_file.exists())
                self.assertEqual(dispatch("snapshot-delete", session=session, snapshot=saved, confirm=True)["status"], "deleted")
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_data_jobs_resume_by_id_and_preserve_request_idempotency(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            fixture(root)
            started = dispatch("start", registry=str(root / "registry.json"), target="main", wait_ms=15000)
            session = started["sessionId"]
            scratch = Session(session).directory / "data" / "main"
            try:
                self.assertEqual(started["status"], "ready", started)
                self.assertEqual(dispatch("stop", session=session)["status"], "stopped")
                (scratch / "record").write_bytes(b"first")
                request = {"session": session, "name": "seed", "wait_ms": 0, "request_id": "capture"}
                submitted = dispatch("snapshot", **request)
                job = submitted["jobId"]
                repeated = dispatch("snapshot", **request)
                self.assertEqual(repeated["jobId"], job)
                conflict = dispatch("snapshot", **{**request, "name": "other"})
                self.assertEqual(conflict["error"]["code"], "request_conflict")
                saved = dispatch("data-status", session=session, job=job, wait_ms=10000)
                self.assertEqual((saved["status"], saved["jobStatus"]), ("captured", "complete"), saved)
                self.assertEqual(saved["progress"], {"phase": "capture-scratch"})
                self.assertGreaterEqual(saved["elapsedMs"], 0)
                self.assertEqual(dispatch("snapshot", **request)["snapshotId"], saved["snapshotId"])
                (scratch / "record").write_bytes(b"changed")
                restoring = dispatch("restore", session=session, snapshot=saved["snapshotId"], confirm=True,
                                     wait_ms=0, request_id="restore")
                applied = dispatch("data-status", session=session, job=restoring["jobId"], wait_ms=10000)
                self.assertEqual((applied["status"], applied["jobStatus"]), ("restored", "complete"), applied)
                self.assertEqual((scratch / "record").read_bytes(), b"first")
                self.assertEqual(dispatch("status", session=session, compact=True)["dataJobStatus"], "complete")
                self.assertEqual(dispatch("restart", session=session, wait_ms=15000)["status"], "ready")
                stale = dispatch("restore", session=session, snapshot=saved["snapshotId"], confirm=True,
                                 wait_ms=0, request_id="restore")
                self.assertEqual(stale["status"], "error", stale)
                self.assertEqual(stale["error"]["code"], "data_request_stale")
                historical = dispatch("data-status", session=session, job=restoring["jobId"])
                self.assertEqual((historical["attempt"], historical["currentAttempt"]), (1, 2))
                self.assertNotIn("nextAction", historical)
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_cleanup_jobs_resume_and_deduplicate_after_submission(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            fixture(root)
            started = dispatch("start", registry=str(root / "registry.json"), target="main", wait_ms=15000)
            session = started["sessionId"]
            scratch = Session(session).directory / "data" / "main"
            try:
                self.assertEqual(started["status"], "ready", started)
                (scratch / "record").write_bytes(b"seed")
                request = {"session": session, "wait_ms": 0, "request_id": "stop-one"}
                stopped = dispatch("stop", **request)
                job = stopped["jobId"]
                self.assertEqual(dispatch("stop", **request)["jobId"], job)
                stopped = dispatch("data-status", session=session, job=job, wait_ms=10000)
                self.assertEqual((stopped["status"], stopped["jobStatus"]), ("stopped", "complete"), stopped)
                self.assertEqual((scratch / "record").read_bytes(), b"seed")
                restarted = dispatch("restart", session=session, wait_ms=15000)
                self.assertEqual(restarted["status"], "ready", restarted)
                stale = dispatch("stop", **request)
                self.assertEqual(stale["status"], "error", stale)
                self.assertEqual(stale["error"]["code"], "data_request_stale")
                self.assertEqual(stale["error"]["jobId"], job)
                self.assertEqual(stale["nextAction"]["tool"], "sandbox_status")
                self.assertEqual(dispatch("status", session=session)["status"], "ready")
                self.assertEqual(dispatch("stop", session=session)["status"], "stopped")
                preview = dispatch("reset", session=session, wait_ms=0)
                self.assertEqual(preview["status"], "preview", preview)
                self.assertNotIn("jobId", preview)
                conflict = dispatch("reset", confirm=True, **request)
                self.assertEqual(conflict["error"]["code"], "request_conflict")
                reset = dispatch("reset", session=session, confirm=True, wait_ms=0, request_id="reset-one")
                reset = dispatch("data-status", session=session, job=reset["jobId"], wait_ms=10000)
                self.assertEqual((reset["status"], reset["jobStatus"]), ("reset", "complete"), reset)
                self.assertFalse(scratch.exists())
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_abandon_archives_the_session_and_retains_ownership_for_cleanup(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            fixture(root)
            scope = {"project": str(root), "registry": str(root / "registry.json")}
            started = dispatch("start", scope=scope, target="main", wait_ms=15000)
            session = started["sessionId"]
            directory = Session(session).directory
            try:
                self.assertEqual(started["status"], "ready", started)
                self.assertIn("targetEndpoints", started)
                self.assertNotIn("nodes", started)
                manifest = runtime._session(directory)
                archived = dispatch("stop", scope=scope, session=session, abandon=True)
                self.assertEqual(archived["status"], "archived", archived)
                self.assertEqual(dispatch("stop", session=session, abandon=True)["archivedAt"], archived["archivedAt"])
                self.assertEqual(runtime._session(directory), manifest)
                self.assertTrue(all(runtime._live_owned_process(item) for item in manifest["resources"]))
                self.assertFalse(dispatch("list", scope=scope)["sessions"])
                self.assertEqual(dispatch("list", scope=scope, include_archived=True)["sessions"][0]["sessionId"], session)
                self.assertEqual(dispatch("status", session=session)["recordedStatus"], "ready")
                self.assertEqual(dispatch("restart", session=session)["error"]["code"], "session_archived")
                self.assertEqual(dispatch("stop", session=session)["status"], "stopped")
                self.assertIsNone(runtime._session(directory))
                self.assertEqual(dispatch("status", session=session)["status"], "archived")
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_spring_value_scan_is_available_before_an_external_launch_blocker(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            data["nodes"][0]["variants"]["local"]["execution"] = {"type": "external"}
            write_registry(root, data)
            source = root / "src/main"
            source.mkdir(parents=True)
            (source / "Config.java").write_text('''// @Value("${comment.ignored}")
/* @Value("${block.ignored}") */
@Value(
    value = "${client.jwks-uri}")
@Value("${secret.key:test-default-should-not-be-printed}")
''', encoding="utf-8")
            (source / "Config.kt").write_text(r'@field:Value("\${service.url}") val uri: String', encoding="utf-8")
            test = root / "src/test"
            test.mkdir()
            (test / "ConfigTest.java").write_text('@Value("${test.ignored}")', encoding="utf-8")
            scoped = dispatch("spring-values", project=str(root), spring_source=["src"])
            self.assertEqual(scoped["status"], "ok", scoped)
            hits = scoped["springValues"]
            self.assertEqual(hits["references"], [
                {"path": "src/main/Config.java", "line": 4, "key": "client.jwks-uri", "hasDefault": False},
                {"path": "src/main/Config.java", "line": 5, "key": "secret.key", "hasDefault": True},
                {"path": "src/main/Config.kt", "line": 1, "key": "service.url", "hasDefault": False},
            ])
            self.assertNotIn("test-default", json.dumps(hits))
            blocked = dispatch("check", project=str(root), registry=str(root / "registry.json"), target="main",
                               spring_source=["src"])
            self.assertEqual(blocked["springValues"], hits)
            self.assertEqual(blocked["error"]["code"], "unmanaged_external", blocked)
            outside = dispatch("spring-values", project=str(root), spring_source=[".."])
            self.assertEqual(outside["status"], "error", outside)

    def test_restart_after_removing_a_running_dependency_and_preview_all_spring_attempts(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            session = dispatch("start", registry=str(root / "registry.json"), target="main")["sessionId"]
            directory = Session(session).directory
            try:
                self.assertEqual(self.wait_for_start(session)["status"], "ready")
                # Retain process identities before restart. Windows can reuse their PIDs immediately.
                previous = [runtime._live_owned_process(item) for item in runtime._session(directory)["resources"]]
                self.assertTrue(all(previous))
                removed_port = data["nodes"][1]["variants"]["local"]["endpoints"]["http"]["addresses"]["host"]["port"]
                data["nodes"].pop()
                data["nodes"][0]["variants"]["local"]["dependencies"] = []
                data["profiles"]["dummy"]["selections"].pop("dependency")
                write_registry(root, data)
                dispatch("restart", session=session)
                status = self.wait_for_start(session)
                self.assertEqual(status["status"], "ready", status)
                self.assertEqual(status["order"], ["main"])
                self.assertTrue(all(not process.is_running() for process in previous))
                with socket.socket() as client:
                    client.settimeout(1)
                    self.assertNotEqual(client.connect_ex(("127.0.0.1", removed_port)), 0)
                spring = [directory / "spring", directory / "attempt-2/spring"]
                for path in spring:
                    path.mkdir()
                    (path / "main.yml").write_text("flag: true")
                preview = dispatch("reset", session=session)
                self.assertEqual(preview["springDirectories"], [str(path) for path in spring])
                self.assertTrue(all((path / "main.yml").exists() for path in spring))
                self.assertEqual(dispatch("reset", session=session, confirm=True)["status"], "reset")
                self.assertFalse(any(path.exists() for path in spring))
            finally:
                runtime._stop(directory, lambda event: None)
                dispatch("reset", session=session, confirm=True)

    def test_inventory_isolates_broken_records_and_respects_scope(self):
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            scope = {"registry": str(sandbox.ROOT / "registry.json"), "project": str(sandbox.ROOT)}
            good, broken, invalid = [Session(uuid4().hex) for _ in range(3)]
            for session in (good, broken, invalid):
                session.directory.mkdir(parents=True)
                session.state = {"sessionId": session.id, "input": scope, "status": "stopped", "nodes": {}}
                session.update()
            broken.state_path.write_text('{"private-value":', encoding="utf-8")
            manifest = invalid.directory / "session.json"
            original = json.dumps({"id": invalid.id, "resources": [{"type": "process", "node": "main"}]})
            manifest.write_text(original, encoding="utf-8")
            result = dispatch("list")
            self.assertEqual([item["sessionId"] for item in result["sessions"]], [good.id])
            self.assertEqual({issue["code"] for issue in result["issues"]}, {"invalid_session_record", "invalid_manifest"})
            self.assertNotIn("private-value", json.dumps(result))
            scoped = dispatch("list", scope=scope)
            self.assertNotIn(broken.id, json.dumps(scoped))
            self.assertEqual(scoped["issues"][0]["sessionId"], invalid.id)
            self.assertEqual(dispatch("status", session=broken.id)["error"]["code"], "invalid_session_record")
            self.assertEqual(dispatch("reset", session=invalid.id, confirm=True)["error"]["code"], "invalid_manifest")
            self.assertEqual(manifest.read_text(encoding="utf-8"), original)

    def wait_for_start(self, session):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            result = dispatch("status", session=session)
            if result["status"] not in ("starting", "queued", "cancelling"):
                return result
            time.sleep(0.1)
        self.fail(f"startup did not complete for {session}")

    def test_session_reconnects_masks_logs_and_resets_scratch(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            registry = root / "registry.json"
            data = fixture(root)
            data["schemaVersion"] = "1.1"
            variant = data["nodes"][0]["variants"]["local"]
            variant["env"]["PROBE_TOKEN"] = "fixture-do-not-log\nfixture-second-line"
            variant["env"].update(OPAQUE_SETTING="explicit-mask-fixture", APIKEY="heuristic-mask-fixture")
            variant["secretKeys"] = {"env": ["OPAQUE_SETTING"]}
            variant["logSecrets"] = [{"fromFile": "local-secrets.yml", "pointer": "/credentials/value"}]
            (root / "local-secrets.yml").write_text("credentials:\n  value: file-mask-fixture\n", encoding="utf-8")
            variant["readiness"]["timeoutSeconds"] = 8
            command = variant["execution"]["command"]
            command[-1] = (
                "import os,time; from pathlib import Path; from yaml import safe_load; "
                "Path(os.environ['INJECTOR_SANDBOX_DATA'], 'test-state').write_text('state'); "
                "print('startup: ' + os.environ['PROBE_TOKEN'], flush=True); "
                "print('declared: ' + os.environ['OPAQUE_SETTING'] + ' ' + os.environ['APIKEY'] + ' ' + "
                "safe_load(Path('local-secrets.yml').read_text())['credentials']['value'], flush=True); "
                "time.sleep(2.5); " + command[-1]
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
                archived = Path(page["artifacts"]["main"])
                self.assertIn("startup: <redacted>", archived.read_text(encoding="utf-8"))
                self.assertEqual(dispatch("status", session=session)["status"], "starting")
                status = self.wait_for_start(session)
                self.assertEqual(status["status"], "ready", status)
                evidence = json.loads(Path(status["environmentEvidence"]).read_bytes())
                self.assertEqual((evidence["policy"], evidence["source"]), ("inherit", "cli"))
                self.assertIn("PATH", {name.upper() for name in evidence["processes"]["main"]["inheritedVariables"]})
                self.assertEqual(evidence["processes"]["main"]["env"]["OPAQUE_SETTING"],
                                 {"source": "nodes/main/variants/local/env/OPAQUE_SETTING", "sensitive": True})
                self.assertNotIn("explicit-mask-fixture", json.dumps(evidence))
                self.assertEqual(dispatch("start", **inputs)["sessionId"], session)
                self.assertEqual(dispatch("start", **{**inputs, "target": "other"})["error"]["code"], "request_conflict")
                self.assertEqual(dispatch("status", session=session, scope={"project": "another"})["error"]["code"],
                                 "unknown_session")
                self.assertNotIn("fixture-do-not-log", json.dumps(page))
                after = dispatch("logs", session=session, node="main", cursor=page["cursor"])
                self.assertNotIn("startup:", json.dumps(after["events"]))
                self.assertNotIn("fixture-second-line", json.dumps(after["events"]))
                self.assertIn("declared: <redacted> <redacted> <redacted>", [event["text"] for event in after["events"]])
                self.assertIn("declared: <redacted> <redacted> <redacted>", archived.read_text(encoding="utf-8"))
                reset = [sys.executable, str(sandbox.ROOT / "injector.py"), "sandbox", "reset", "--session", session]
                preview = json.loads(subprocess.check_output(reset))
                self.assertEqual(preview["status"], "preview")
                scratch = Path(preview["scratch"])
                self.assertTrue((scratch / "main/test-state").is_file())
                unconfirmed = dispatch("reset", session=session, preview=False)
                self.assertEqual(unconfirmed["error"]["code"], "confirmation_required")
                self.assertTrue(scratch.is_dir())
                self.assertEqual(dispatch("stop", session=session)["status"], "stopped")
                self.assertTrue(scratch.is_dir())
                (scratch / "keep-on-restart").touch()
                restarted = dispatch("restart", session=session)
                self.assertEqual(restarted["attempt"], 2, restarted)
                status = self.wait_for_start(session)
                self.assertEqual(status["status"], "ready", status)
                self.assertTrue((scratch / "keep-on-restart").is_file())
                self.assertEqual(json.loads(subprocess.check_output([*reset, "--confirm"]))["status"], "reset")
                self.assertEqual(dispatch("reset", session=session, confirm=True)["status"], "reset")
                self.assertFalse(scratch.exists())
                self.assertTrue(dispatch("logs", session=session, node="main")["events"])
                self.assertTrue(archived.is_file())
                self.assertTrue(registry.is_file())
            finally:
                dispatch("reset", session=session, confirm=True)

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
                self.assertEqual(status["nextAction"]["code"], "launch_intellij_configuration")
                self.assertEqual(status["nextAction"]["runConfiguration"], str(artifact))
                self.assertIn("Run or Debug", status["nextAction"]["message"])
                self.assertTrue(artifact.is_relative_to(Session(session).directory) and artifact.is_file())
                self.assertFalse((root / ".run").exists())
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_failed_sandbox_keeps_startup_log_after_rollback(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            command = data["nodes"][0]["variants"]["local"]["execution"]["command"]
            original = command[-1]
            command[-1] = "print('startup blocked by test fixture', flush=True); raise SystemExit(2)"
            write_registry(root, data)
            inputs = {"registry": str(root / "registry.json"), "target": "main", "profile": "dummy",
                      "request_id": uuid4().hex}
            result = dispatch("start", **inputs)
            session = result["sessionId"]
            try:
                status = self.wait_for_start(session)
                self.assertEqual(status["status"], "failed", status)
                self.assertEqual((status["error"]["code"], status["error"]["node"]), ("readiness_failed", "main"))
                concise = dispatch("status", session=session, compact=True)
                self.assertEqual(concise["nextAction"]["arguments"], {"session": session, "node": "main", "tail": True, "limit": 30})
                self.assertFalse((Session(session).directory / "session.json").exists())
                page = dispatch("logs", session=session, node="main")
                self.assertEqual([event["text"] for event in page["events"]], ["startup blocked by test fixture"])
                command[-1] = original
                write_registry(root, data)
                self.assertEqual(dispatch("start", **inputs)["status"], "failed")
                retried = dispatch("start", **inputs, retry=True)
                self.assertEqual((retried["sessionId"], retried["attempt"]), (session, 2), retried)
                self.assertEqual(self.wait_for_start(session)["status"], "ready")
                archived = json.loads((Session(session).directory / "outcome.json").read_bytes())
                self.assertEqual(archived["status"], "failed")
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_clean_profile_rejects_foreign_or_writable_storage(self):
        session = Session(uuid4().hex)
        for config, service in (({"volumes": {"data": {"external": True}}}, {}),
                                ({}, {"volumes": ["./checkout:/data"]}),
                                ({}, {"volumes": ["./checkout:/data:ro,U"]}),
                                ({}, {"container_name": "shared"})):
            with self.subTest(config=config, service=service), self.assertRaisesRegex(ValueError, "sandbox"):
                session.check_compose(config, service)
        session.check_compose({"volumes": {"data": {}}}, {"volumes": ["data:/data", "./seed:/seed:ro"]})
        with TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "bind source is missing"):
                session.check_compose({}, {"volumes": ["./absent:/seed:ro"]}, Path(folder))

    def test_federated_alias_and_group_share_readiness_without_cleanup_ownership(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            provider = process_variant(free_port())
            write_import_registry(root / "backend.json", root, "service", [node("service", provider)])
            facade = {"execution": {"type": "alias", "targets": {"api": {"node": "backend", "endpoint": "http"}}},
                      "dependencies": ["backend"], "endpoints": {"api": deepcopy(provider["endpoints"]["http"])},
                      "readiness": {"type": "http", "endpoint": "api", "path": "/", "timeoutSeconds": 3}}
            group = {"execution": {"type": "group"}, "endpoints": {}, "dependencies": ["facade"],
                     "readiness": {"type": "dependencies"}}
            data = {"schemaVersion": "1.1", "nodes": [node("main", group), node("facade", facade)],
                    "imports": {"backend": {"registry": "backend.json", "target": "service"}},
                    "profiles": {"daily": {"targets": ["main"], "selections": {"main": "local", "facade": "local"}}}}
            write_registry(root, data)
            inputs = {"registry": str(root / "registry.json"), "target": "main"}
            check = dispatch("check", **inputs)
            self.assertEqual(check["status"], "ready", check)
            self.assertEqual(check["plan"]["order"], ["backend", "facade", "main"])
            self.assertFalse((root / ".local").exists())
            start = dispatch("start", **inputs)
            session = start["sessionId"]
            try:
                status = self.wait_for_start(session)
                self.assertEqual(status["status"], "ready", status)
                self.assertEqual({name: entry["phase"] for name, entry in status["nodes"].items()},
                                 {name: "ready" for name in ("backend", "facade", "main")})
                self.assertEqual(dispatch("reset", session=session, preview=True)["resources"], ["backend"])
            finally:
                self.assertEqual(dispatch("reset", session=session, confirm=True)["status"], "reset")

            facade["endpoints"]["api"]["addresses"]["host"]["port"] = free_port()
            write_registry(root, data)
            error = dispatch("check", **inputs)["error"]
            self.assertIn("must use its provider's bind and addresses", error["message"])

    def test_preflight_reports_unmanaged_runner_missing_executable_and_occupied_port(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            main = data["nodes"][0]["variants"]["local"]
            original = main["execution"]
            inputs = {"registry": str(root / "registry.json"), "target": "main", "profile": "dummy"}
            check = dispatch("check", **inputs, project=str(root / "absent-project"))
            self.assertEqual(check["error"]["code"], "project_path")
            main["execution"] = {"type": "external"}
            write_registry(root, data)
            self.assertEqual(check_requirements(root, "main", "dummy")["order"], ["dependency", "main"])
            error = dispatch("check", **inputs)["error"]
            self.assertEqual((error["code"], error["node"]), ("unmanaged_external", "main"))
            session = dispatch("start", **inputs)["sessionId"]
            try:
                self.assertEqual(self.wait_for_start(session)["error"], error)
            finally:
                dispatch("reset", session=session, confirm=True)

            main["execution"] = {**original, "command": ["./missing-executable"]}
            write_registry(root, data)
            self.assertEqual(dispatch("check", **inputs)["error"]["code"], "executable_unavailable")
            main["execution"] = original
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                port = listener.getsockname()[1]
                main["endpoints"]["http"]["addresses"]["host"]["port"] = port
                write_registry(root, data)
                error = dispatch("check", **inputs)["error"]
                self.assertEqual((error["code"], error["node"], error["port"]), ("port_in_use", "main", port))
                self.assertEqual((error["transport"], error["portOwnership"]["kind"]), ("tcp", "unattributed"))
                self.assertEqual(error["portOwnership"]["owners"], [])
            with socket.socket(type=socket.SOCK_DGRAM) as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
                endpoint = main["endpoints"]["http"]
                main["endpoints"]["udp"] = {"protocol": "udp", "bind": {**endpoint["bind"], "port": port},
                                             "addresses": {"host": {"host": "127.0.0.1", "port": port}}}
                write_registry(root, data)
                error = dispatch("check", **inputs)["error"]
                self.assertEqual((error["code"], error["node"], error["port"]), ("port_in_use", "main", port))
                self.assertEqual((error["transport"], error["portOwnership"]["kind"]), ("udp", "unattributed"))

    def test_check_attributes_an_active_process_and_respects_mcp_scope(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            fixture(root)
            registry = str(root / "registry.json")
            inputs = {"registry": registry, "target": "main"}
            session = dispatch("start", **inputs)["sessionId"]
            try:
                self.assertEqual(self.wait_for_start(session)["status"], "ready")
                manifest = runtime._session(Session(session).directory)
                expected = {"kind": "injector_sandbox", "hasOutOfScopeOwner": False,
                            "owners": [{"sessionId": session, "node": "dependency", "runner": "process"}],
                            "nextAction": "inspect_existing_session"}
                for scope in (None, {"registry": registry, "project": str(root)}):
                    with self.subTest(scope=scope):
                        blocked = dispatch("check", **inputs, scope=scope)
                        self.assertEqual(blocked["status"], "error", blocked)
                        self.assertEqual(blocked["error"]["code"], "port_in_use")
                        self.assertEqual(blocked["error"]["portOwnership"], expected)
                old = Mock(state={"nodes": {"old": {"phase": "stopped"}}})
                with patch.object(sandbox, "_inventory_sessions", return_value=(old, Session(session))):
                    blocked = dispatch("check", **inputs)
                self.assertEqual(blocked["error"]["portOwnership"], expected)
                other = root / "other"
                other.mkdir()
                blocked = dispatch("check", target="main", scope={"registry": registry, "project": str(other)})
                self.assertEqual(blocked["error"]["portOwnership"],
                                 {"kind": "injector_sandbox", "owners": [], "hasOutOfScopeOwner": True,
                                  "nextAction": "choose_another_port"})
                self.assertNotIn(session, json.dumps(blocked))
                self.assertEqual(runtime._session(Session(session).directory), manifest)
                self.assertEqual(dispatch("status", session=session)["status"], "ready")
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_restart_target_repairs_exited_app_and_preserves_dependency_identity(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            dependency = data["nodes"][1]["variants"]["local"]
            with socket.socket(type=socket.SOCK_DGRAM) as udp:
                udp.bind(("127.0.0.1", 0))
                port = udp.getsockname()[1]
            address = {"host": "127.0.0.1", "port": port}
            dependency["endpoints"]["udp"] = {"protocol": "udp", "bind": address, "addresses": {"host": address}}
            command = dependency["execution"]["command"]
            command[-1] = f"import socket; udp = socket.socket(type=socket.SOCK_DGRAM); udp.bind(('127.0.0.1',{port})); " + command[-1]
            write_registry(root, data)
            path = str(root / "registry.json")
            session = dispatch("start", registry=path, target="main")["sessionId"]
            directory = Session(session).directory
            try:
                started = self.wait_for_start(session)
                self.assertEqual(started["status"], "ready", started)
                original = {item["node"]: item for item in runtime._session(directory)["resources"]}
                runtime._stop_process(original["main"])
                status = dispatch("status", session=session)
                self.assertEqual((status["status"], status["affectedNodes"]), ("degraded", ["main"]))
                doctor = dispatch("doctor", session=session)
                self.assertIn({"code": "process_missing", "node": "main"}, doctor["sessions"][0]["issues"])
                listing = dispatch("list", registry=path)
                self.assertEqual([item["sessionId"] for item in listing["sessions"]], [session])
                restarted = dispatch("restart-target", session=session, wait_ms=15000)
                self.assertEqual((restarted["sessionId"], restarted["attempt"]), (session, 2), restarted)
                self.assertEqual(restarted["status"], "ready", restarted)
                self.assertEqual([entry["node"] for entry in restarted["slowestNodes"]], ["main"])
                current = {item["node"]: item for item in runtime._session(directory)["resources"]}
                self.assertEqual(original["dependency"], current["dependency"])
                self.assertNotEqual(original["main"]["created"], current["main"]["created"])
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_restart_target_recovers_original_graph_after_failed_full_restart(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            path = str(root / "registry.json")
            session = dispatch("start", registry=path, target="main")["sessionId"]
            directory = Session(session).directory
            try:
                self.assertEqual(self.wait_for_start(session)["status"], "ready")
                original = {item["node"]: item for item in runtime._session(directory)["resources"]}
                with patch("injector_core.sandbox._worker_alive", return_value=False):
                    degraded = dispatch("status", session=session, compact=True)
                    self.assertEqual(degraded["status"], "degraded", degraded)
                    self.assertIn({"code": "observation_worker_exited"}, degraded["issues"])
                broken = json.loads(json.dumps(data))
                variant = broken["nodes"][0]["variants"]["local"]
                variant["dependencies"] = []
                variant["execution"]["command"] = ["injector-test-missing-command"]
                write_registry(root, broken)
                dispatch("restart", session=session)
                failed = self.wait_for_start(session)
                self.assertEqual((failed["status"], failed["runtimeAttempt"]), ("failed", 1), failed)
                self.assertEqual(failed["runtimeGraph"]["order"], ["dependency", "main"])
                self.assertEqual(set(failed["nodes"]), {"main"})
                write_registry(root, data)
                dispatch("restart-target", session=session)
                repaired = self.wait_for_start(session)
                self.assertEqual((repaired["status"], repaired["attempt"]), ("ready", 3), repaired)
                current = {item["node"]: item for item in runtime._session(directory)["resources"]}
                self.assertEqual(original["dependency"], current["dependency"])
                self.assertNotEqual(original["main"]["created"], current["main"]["created"])
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_reuse_switch_requires_one_live_candidate_with_matching_peer_overrides(self):
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            spec = sandbox._inputs(None, "main", None, folder, None, [])

            def candidate(name, variants):
                return Mock(id=name, directory=name, state={"status": "ready", "input": {**spec, "variants": variants}})

            first = candidate("first", {"main": "global"})
            second = candidate("second", {"main": "other"})
            peer = candidate("peer", {"dependency": "global"})
            exact = candidate("exact", {})
            sessions = [peer, first, second]
            with patch.object(sandbox, "_inventory_sessions", return_value=sessions), \
                    patch.object(runtime, "_session", return_value={"resources": [{}]}), \
                    patch.object(sandbox, "restart", return_value={}) as restart:
                result = sandbox.reuse(None, "main", project=folder)
                self.assertEqual(result["reuseCandidates"], ["first", "second"])
                restart.assert_not_called()
                sessions.append(exact)
                self.assertEqual(sandbox.reuse(None, "main", project=folder)["reuseDecision"], "target-restart")
                self.assertIs(restart.call_args.args[0], exact)

    def test_switch_variant_and_restart_group_member_preserves_peer_processes(self):
        from urllib.request import urlopen

        for grouped in (False, True):
            with self.subTest(grouped=grouped), TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                data = fixture(root)
                data["schemaVersion"] = "1.1"
                target = "main"
                application = data["nodes"][0]
                local = application["variants"]["local"]
                local["env"] = {"PROBE_VALUE": "VDC_KR"}
                application["variants"]["global"] = {**local, "env": {"PROBE_VALUE": "GVDC"}}
                if grouped:
                    data["nodes"].extend([node("admin", process_variant(free_port(), ["main"])),
                                          node("both", {"execution": {"type": "group"}, "endpoints": {},
                                                        "dependencies": ["main", "admin"],
                                                        "readiness": {"type": "dependencies"}})])
                    target = "both"
                    data["profiles"]["dummy"]["targets"] = [target]
                    data["profiles"]["dummy"]["selections"].update(admin="local", both="local")
                write_registry(root, data)
                request = {"registry": str(root / "registry.json"), "target": target, "request_id": uuid4().hex}
                session = dispatch("start", **request)["sessionId"]
                directory = Session(session).directory
                arguments = {"node": "main"} if grouped else {}
                try:
                    started = self.wait_for_start(session)
                    self.assertEqual(started["status"], "ready", started)
                    before = {item["node"]: item for item in runtime._session(directory)["resources"]}
                    if grouped:
                        warm = dispatch("reuse", registry=request["registry"], target=target, node="main", wait_ms=15000)
                        self.assertEqual((warm["status"], warm["sessionId"]), ("ready", session), warm)
                        updated = {item["node"]: item for item in runtime._session(directory)["resources"]}
                        self.assertEqual(before["admin"], updated["admin"])
                        self.assertNotEqual(before["main"], updated["main"])
                        before = updated
                    invalid = dispatch("restart-target", session=session, variant=["dependency=local"], **arguments)
                    self.assertEqual(invalid["error"]["code"], "invalid_restart_variant")
                    switched = dispatch("restart-target", session=session, variant=["main=global"], wait_ms=15000,
                                        **arguments)
                    self.assertEqual(switched["status"], "ready", switched)
                    self.assertEqual(switched["restartNode"], "main")
                    self.assertEqual(switched["variants"], {"main": "global"})
                    after = {item["node"]: item for item in runtime._session(directory)["resources"]}
                    self.assertNotEqual(before.pop("main"), after.pop("main"))
                    self.assertEqual(before, after)
                    port = local["endpoints"]["http"]["addresses"]["host"]["port"]
                    with urlopen(f"http://127.0.0.1:{port}/", timeout=3) as reply:
                        self.assertEqual(reply.read(), b"GVDC")
                    self.assertEqual(dispatch("start", **request)["sessionId"], session)
                    self.assertEqual(dispatch("status", session=session)["nodes"]["main"]["variant"], "global")
                    if grouped:
                        scenario = root / "trace.json"
                        scenario.write_text(json.dumps({
                            "schemaVersion": 2, "name": "group", "requestNode": "main", "targetEndpoint": "http",
                            "request": {"method": "GET", "path": "/"}, "expect": {"status": 200},
                            "trace": {"node": "admin", "endpoint": "http", "app": "probe", "timeoutSeconds": 2,
                                      "requiredEvents": [{"service": "main", "event": "http_request"}]},
                        }), encoding="utf-8")
                        verified = dispatch("verify", session=session, scenario=scenario, wait_ms=10000)
                        self.assertEqual(verified["status"], "complete", verified)
                        self.assertEqual(json.loads(Path(verified["observation"]).read_bytes())["targetNode"], "main")
                    for variants, expected in (([], b"VDC_KR"), (["main=global"], b"GVDC")):
                        previous = runtime._session(directory)["resources"]
                        refreshed = dispatch("reuse", registry=request["registry"], target=target,
                                             variant=variants, wait_ms=15000, **arguments)
                        self.assertEqual((refreshed["status"], refreshed.get("sessionId"), refreshed.get("reuseDecision")),
                                         ("ready", session, "variant-switch"), refreshed)
                        current = runtime._session(directory)["resources"]
                        self.assertEqual([r for r in previous if r["node"] != "main"],
                                         [r for r in current if r["node"] != "main"])
                        with urlopen(f"http://127.0.0.1:{port}/", timeout=3) as reply:
                            self.assertEqual(reply.read(), expected)
                finally:
                    dispatch("reset", session=session, confirm=True)

    def test_live_dual_stack_target_and_full_restart(self):
        try:
            with socket.socket(socket.AF_INET6) as listener:
                listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                listener.bind(("::", 0))
                port = listener.getsockname()[1]
        except OSError as error:
            self.skipTest(f"dual-stack socket unavailable: {error}")
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            main = process_variant(port, ["dependency"])
            command = main["execution"]["command"]
            command[-1] = command[-1].replace(
                f"http.server.HTTPServer(('127.0.0.1',{port}),handler).serve_forever()",
                "\nclass DualStackServer(http.server.HTTPServer):\n"
                "    address_family = socket.AF_INET6\n"
                "    def server_bind(self):\n"
                "        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)\n"
                "        super().server_bind()\n"
                f"DualStackServer(('::', {port}), handler).serve_forever()\n")
            data["nodes"][0]["variants"]["local"] = main
            write_registry(root, data)
            session = dispatch("start", registry=str(root / "registry.json"), target="main")["sessionId"]
            directory = Session(session).directory
            try:
                status = self.wait_for_start(session)
                self.assertEqual(status["status"], "ready", status)
                manifest = runtime._session(directory)
                resources = {item["node"]: item for item in manifest["resources"]}
                self.assertIn(("::", port), runtime._owned_listeners(manifest))
                for operation, attempt in (("restart-target", 2), ("restart", 3)):
                    with self.subTest(operation=operation):
                        reply = dispatch(operation, session=session)
                        self.assertEqual((reply["sessionId"], reply["attempt"]), (session, attempt), reply)
                        status = self.wait_for_start(session)
                        self.assertEqual(status["status"], "ready", status)
                        current = {item["node"]: item for item in runtime._session(directory)["resources"]}
                        self.assertNotEqual(current["main"], resources["main"])
                        if operation == "restart-target":
                            self.assertEqual(current["dependency"], resources["dependency"])
                        else:
                            self.assertNotEqual(current["dependency"], resources["dependency"])
                        resources = current
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_ipv6_only_listener_does_not_hide_foreign_ipv4_port_on_restart(self):
        try:
            with socket.socket(socket.AF_INET6) as listener:
                listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                listener.bind(("::", 0))
                port = listener.getsockname()[1]
        except OSError as error:
            self.skipTest(f"IPv6 socket unavailable: {error}")
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            main = data["nodes"][0]["variants"]["local"]
            address = {"host": "127.0.0.1", "port": port}
            main["endpoints"]["extra"] = {"protocol": "tcp", "bind": address, "addresses": {"host": address}}
            command = main["execution"]["command"]
            command[-1] = ("import socket; extra = socket.socket(socket.AF_INET6); "
                           "extra.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1); "
                           f"extra.bind(('::',{port})); extra.listen(); " + command[-1])
            write_registry(root, data)
            session = dispatch("start", registry=str(root / "registry.json"), target="main")["sessionId"]
            directory = Session(session).directory
            try:
                status = self.wait_for_start(session)
                self.assertEqual(status["status"], "ready", status)
                manifest = runtime._session(directory)
                self.assertIn(("::", port), runtime._owned_listeners(manifest))
                with socket.socket() as foreign:
                    foreign.bind(("127.0.0.1", port))
                    foreign.listen()
                    dispatch("restart-target", session=session)
                    failed = self.wait_for_start(session)
                    self.assertEqual(failed["status"], "failed", failed)
                    self.assertEqual((failed["error"]["code"], failed["error"]["port"]), ("port_in_use", port))
                    self.assertEqual(failed["runtimeAttempt"], 1)
                    self.assertEqual(runtime._session(directory), manifest)
                    foreign.settimeout(2)
                    connection, _ = foreign.accept()
                    with connection:
                        connection.settimeout(2)
                        self.assertEqual(connection.recv(1), b"")
                dispatch("restart", session=session)
                status = self.wait_for_start(session)
                self.assertEqual((status["attempt"], status["status"]), (3, "ready"), status)
                self.assertNotIn("runtimeAttempt", status)
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_status_probes_a_live_process_and_recovers_after_http_error(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            main = data["nodes"][0]["variants"]["local"]
            command = main["execution"]["command"]
            command[-1] = "from pathlib import Path; " + command[-1].replace(
                's.send_response(200)', "s.send_response(503 if Path('unhealthy').exists() else 200)")
            write_registry(root, data)
            result = dispatch("start", registry=str(root / "registry.json"), target="main")
            session = result["sessionId"]
            try:
                self.assertEqual(self.wait_for_start(session)["status"], "ready")
                (root / "unhealthy").touch()
                status = dispatch("status", session=session)
                self.assertEqual((status["status"], status["affectedNodes"]), ("degraded", ["main"]))
                self.assertEqual(status["health"]["main"]["httpStatus"], 503)
                self.assertEqual(status["health"]["main"]["endpoint"], "http")
                compact = dispatch("status", session=session, compact=True)
                self.assertEqual(compact["dependencyPath"], ["main"])
                self.assertEqual(compact["focusHealth"]["httpStatus"], 503)
                self.assertIn("Worker start", Path(status["diagnostics"]["workerLog"]).read_text(encoding="utf-8"))
                (root / "unhealthy").unlink()
                status = dispatch("status", session=session)
                self.assertEqual((status["status"], status["health"]["main"]["httpStatus"]), ("ready", 200))
            finally:
                dispatch("reset", session=session, confirm=True)

    def test_full_log_archive_keeps_masked_rotated_events_and_long_lines(self):
        with TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "log.sqlite"
            long_line = b"x" * 5000
            capture(BytesIO(b"initial secret-value\n" + b"later\n" * 1010 + long_line + b" secret-value\n"),
                    path, ["secret-value"])
            rows, expired, high = read(path, 1, 1000)
            self.assertEqual((len(rows), high), (1000, 1012))
            self.assertTrue(expired)
            self.assertEqual(rows[-1][-1], "[long log line in archive]")
            archive = path.with_suffix(".txt").read_bytes()
            self.assertTrue(archive.startswith(b"initial <redacted>\n"))
            self.assertTrue(archive.endswith(long_line + b" <redacted>\n"))
            self.assertNotIn(b"secret-value", archive)
            corrupt = path.with_name("corrupt.sqlite")
            corrupt.write_text("invalid SQLite database", encoding="utf-8")
            with redirect_stderr(StringIO()) as diagnostics:
                capture(BytesIO(b"saved without cursor\n"), corrupt, [])
            self.assertIn("Live log cursor unavailable", diagnostics.getvalue())
            self.assertEqual(corrupt.with_suffix(".txt").read_bytes(), b"saved without cursor\n")

    def test_capture_preserves_split_utf8_masks_blank_lines_and_unterminated_eof(self):
        class Fragmented(BytesIO):
            def read1(self, size):
                return super().read1(2)

        with TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "log.sqlite"
            capture(Fragmented("한글\r\n\nsecret-value\nlast".encode()), path, ["secret-value"])
            rows, expired, high = read(path, 0, 10)
            self.assertEqual((expired, high), (False, 4))
            self.assertEqual([row[2] for row in rows], ["한글", "", "<redacted>", "last"])
            self.assertEqual(path.with_suffix(".txt").read_bytes(), "한글\n\n<redacted>\nlast\n".encode())

    def test_filtered_log_cursor_pages_masked_matches_and_tracks_quiet_nodes(self):
        from injector_core import sandbox
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.state = {"nodes": {"first": {}, "second": {}}}
            session.directory.mkdir(parents=True)
            capture(BytesIO(b"Error_% secret-value\nnoise\nERROR_% two\n"), session.log_path("first"), ["secret-value"])
            capture(BytesIO(b"ERRORx unrelated\n"), session.log_path("second"), [])
            first = sandbox.logs(session, contains="error_%", limit=1)
            self.assertTrue(first["hasMore"])
            self.assertEqual(first["events"][0]["text"], "Error_% <redacted>")
            self.assertEqual(json.loads(first["cursor"])["offsets"], {"first": 1, "second": 1})
            second = sandbox.logs(session, cursor=first["cursor"], contains="ERROR_%", limit=1)
            self.assertFalse(second["hasMore"])
            self.assertEqual(second["events"][0]["text"], "ERROR_% two")
            with self.assertRaisesRegex(sandbox.SandboxError, "cursor"):
                sandbox.logs(session, cursor=first["cursor"], contains="noise")
            with self.assertRaisesRegex(sandbox.SandboxError, "literal"):
                sandbox.logs(session, contains="")
            self.assertFalse(sandbox.logs(session, contains="secret-value")["events"])
            tail = sandbox.logs(session, contains="error_%", tail=True, limit=1)
            self.assertTrue(tail["tailTruncated"])
            self.assertEqual(tail["events"], second["events"])
            capture(BytesIO(b"error_% three\n"), session.log_path("second"), [])
            after = sandbox.logs(session, cursor=tail["cursor"], contains="error_%")
            self.assertEqual([row["text"] for row in after["events"]], ["error_% three"])

    def test_log_tail_returns_newest_bounded_events_and_resumes_from_high_water(self):
        from injector_core import sandbox
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.state = {"nodes": {"first": {}, "second": {}}}
            session.directory.mkdir(parents=True)
            capture(BytesIO(b"old\n" * 80), session.log_path("first"), [])
            capture(BytesIO(b"recent secret-value\n" * 3), session.log_path("second"), ["secret-value"])
            page = sandbox.logs(session, tail=True, limit=2)
            self.assertEqual([event["text"] for event in page["events"]], ["recent <redacted>"] * 2)
            capture(BytesIO(b"new message\n"), session.log_path("first"), [])
            after = sandbox.logs(session, cursor=page["cursor"])
            self.assertEqual([event["text"] for event in after["events"]], ["new message"])
            with self.assertRaisesRegex(sandbox.SandboxError, "cursor"):
                sandbox.logs(session, tail=True, cursor=page["cursor"])

    def test_unexpected_worker_exception_is_recorded_with_traceback(self):
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = Session(uuid4().hex)
            session.directory.mkdir(parents=True)
            session.state = {"sessionId": session.id, "status": "queued", "attempt": 1, "launchMode": "full",
                             "nodes": {}, "input": {"target": "main", "scenario": None, "project": folder,
                                                    "registry": str(Path(folder) / "registry.json")}}
            session.update()
            with patch.object(sandbox.sys, "stdin", TextIOWrapper(BytesIO(b"1"))), \
                    patch.object(sandbox, "_launch_plan", side_effect=RuntimeError("test worker crash")), \
                    redirect_stderr(StringIO()) as diagnostics:
                sandbox._worker(session.id)
            self.assertIn("Traceback", diagnostics.getvalue())
            self.assertIn("RuntimeError: test worker crash", diagnostics.getvalue())
            self.assertEqual(Session(session.id).state["error"]["code"], "worker_exception")

    @unittest.skipUnless(os.name == "nt", "Windows can return EACCES without a Win32 sharing code")
    def test_windows_state_read_retries_plain_permission_error(self):
        operation = Mock(side_effect=[PermissionError(errno.EACCES, "status file is being replaced"), {"status": "ready"}])
        self.assertEqual(runtime._state_io(operation), {"status": "ready"})
        self.assertEqual(operation.call_count, 2)

    def test_nonoverlapping_start_proceeds_while_other_attempts_wait_and_cancel(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            slow_port, other_port = free_port(), free_port()
            slow = process_variant(slow_port)
            slow["execution"]["command"][-1] = "import time; time.sleep(60)"
            slow["readiness"]["timeoutSeconds"] = 60
            apps = [node("slow", slow), node("other", process_variant(other_port))]
            data = {"schemaVersion": "1.1", "nodes": apps,
                    "profiles": {"local": {"targets": ["slow", "other"], "selections": {"slow": "local", "other": "local"}}}}
            write_registry(root, data)
            registry = str(root / "registry.json")
            first = dispatch("start", registry=registry, target="slow")["sessionId"]
            sessions = [first]
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    status = dispatch("status", session=first)
                    if status.get("nodes", {}).get("slow", {}).get("phase") == "waiting":
                        break
                    time.sleep(.05)
                self.assertEqual(status["nodes"]["slow"]["phase"], "waiting")
                overlap = dispatch("start", registry=registry, target="slow")["sessionId"]
                other = dispatch("start", registry=registry, target="other")["sessionId"]
                sessions.extend([overlap, other])
                status = self.wait_for_start(other)
                self.assertEqual(status["status"], "ready", status)
                queued = dispatch("status", session=overlap)
                self.assertEqual((queued["status"], queued["waitingForPort"]["port"]), ("queued", slow_port))
                self.assertEqual(dispatch("cancel", session=overlap)["status"], "cancelling")
                self.assertEqual(self.wait_for_start(overlap)["status"], "cancelled")
                self.assertIsNone(runtime._session(Session(overlap).directory))
                self.assertEqual(dispatch("cancel", session=first)["status"], "cancelling")
                status = self.wait_for_start(first)
                self.assertEqual(status["status"], "cancelled", status)
                self.assertIsNone(runtime._session(Session(first).directory))
                self.assertEqual(dispatch("status", session=other)["status"], "ready")
            finally:
                for session in sessions:
                    if dispatch("status", session=session)["status"] in ("starting", "queued", "cancelling"):
                        dispatch("cancel", session=session)
                        self.wait_for_start(session)
                    dispatch("reset", session=session, confirm=True)
