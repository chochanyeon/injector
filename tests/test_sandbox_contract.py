"""Keep documented commands synchronized with the sandbox entry points."""
import argparse
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import socket
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import URLError

from injector_core import runtime, sandbox, sandbox_broker, sandbox_health, sandbox_mcp
from injector_core.registry import RegistryError
from scripts import devin_setup
from test_runtime import fixture, process_variant, write_registry


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("mcp"), "Install requirements-mcp.txt for MCP coverage")
class MCPConfigurationTests(unittest.IsolatedAsyncioTestCase):
    async def test_scenario_defaults_match_across_mcp_launch_preflight_and_doctor(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            registry = root / "registry.json"
            files = [root / name for name in ("first.json", "second.json")]
            for path in (registry, *files):
                path.touch()
            for approved, default in ((files[:1], None), (files, None), (files, str(files[0]))):
                server = sandbox_mcp.create_server(str(registry), project=str(root),
                                                   scenario=list(map(str, approved)), baseline=list(map(str, files)),
                                                   default_scenario=default)
                expected = default
                with (patch.object(sandbox_mcp, "mcp_launch", return_value={"status": "ready"}) as launch,
                      patch.object(sandbox_mcp, "dispatch", return_value={"status": "ready"})):
                    for tool in ("sandbox_check", "sandbox_start", "sandbox_reuse", "sandbox_doctor"):
                        await server.call_tool(tool, {"target": "main"})
                        self.assertEqual(launch.call_args.kwargs["scenario"], expected)
                    discovery = (await server.call_tool("sandbox_capabilities", {})).structured_content
                    self.assertEqual(discovery["defaultScenario"], expected)
                    self.assertIsNone(discovery["defaultBaseline"])
                    with patch.object(sandbox_mcp, "_session", return_value=SimpleNamespace(state={"input": {"project": str(root)}})):
                        result = (await server.call_tool("sandbox_verify", {"session": "a" * 32})).structured_content
                    self.assertEqual(result["error"]["code"], "baseline_required")

    async def test_status_wait_does_not_block_another_session_tool(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            registry = root / "registry.json"
            registry.touch()
            server = sandbox_mcp.create_server(str(registry), project=str(root))
            started, release = Event(), Event()

            def dispatch(operation, **options):
                if operation == "status":
                    started.set()
                    release.wait(3)
                    return {"status": "starting"}
                release.set()
                return {"status": "cancelling"}

            with (patch.object(sandbox_mcp, "_session", return_value=SimpleNamespace(state={"input": {"project": str(root)}})),
                  patch.object(sandbox_mcp, "dispatch", side_effect=dispatch)):
                pending = asyncio.create_task(server.call_tool("sandbox_status", {"session": "a" * 32, "wait_ms": 10000}))
                try:
                    self.assertTrue(await asyncio.to_thread(started.wait, 1))
                    self.assertFalse(pending.done())
                    result = await asyncio.wait_for(server.call_tool("sandbox_cancel", {"session": "a" * 32}), 1)
                    self.assertEqual(result.structured_content["status"], "cancelling")
                finally:
                    release.set()
                    await pending

    async def test_capabilities_and_doctor_explain_change_tool_registration(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            registry = root / "registry.json"
            registry.touch()
            policy = root / "policy.json"
            policy.touch()
            args = argparse.Namespace(registry=str(registry), project=str(root), project_root=[],
                                      scenario=[], baseline=[], change_only=False)
            for selected in (None, str(policy)):
                with self.subTest(change_policy=selected):
                    args.change_policy = selected
                    with patch.object(devin_setup, "PYTHON", root / "python"):
                        (root / "python").touch()
                        config = devin_setup.mcp_config(args)["mcpServers"]["injector-sandbox"]
                    options = sandbox_mcp.argument_parser().parse_args(config["args"][3:])
                    server = sandbox_mcp.create_server(**vars(options))
                    tool_names = {tool.name for tool in await server.list_tools()}
                    self.assertEqual("change_doctor" in tool_names, bool(selected))
                    with (patch.object(sandbox_mcp, "dispatch", return_value={"status": "ready"}),
                          patch.object(sandbox_mcp, "mcp_launch", return_value={"status": "ready"})):
                        for name in ("sandbox_capabilities", "sandbox_doctor"):
                            result = await server.call_tool(name, {})
                            change = result.structured_content["changeVerification"]
                            self.assertIs(change["configured"], bool(selected))
                            if not selected:
                                self.assertEqual(change["reason"], "reviewed_policy_required")
                                self.assertIn("--change-policy", change["nextAction"])


class SandboxContractTests(unittest.TestCase):
    def test_snapshot_metadata_without_image_config_stays_unknown(self):
        from injector_core import sandbox_snapshots

        service = {"image": "localhost/mysql-fixture:test"}
        prepared = [("db", {"execution": {"service": "db"}}, None, None, ROOT, {})]
        for response in ('[{}]', '[{"Config":{"Volumes":["/data"]}}]', '[{"Config":{"Volumes":{"data":{}}}}]'):
            with self.subTest(response=response), patch.object(runtime, "_podman", return_value=response):
                result = sandbox_snapshots.check_compose(prepared, {"db": {"service": service}})
                self.assertEqual(result["db"]["status"], "unknown", result)

    def test_unavailable_snapshot_image_does_not_hide_explicit_anonymous_mount(self):
        from injector_core import sandbox_snapshots

        service = {"image": "localhost/unavailable:test",
                   "volumes": [{"type": "volume", "target": "/data"}]}
        prepared = [("db", {"execution": {"service": "db"}}, None, None, ROOT, {})]
        with patch.object(runtime, "_podman", side_effect=RegistryError("image not found")) as podman:
            result = sandbox_snapshots.check_compose(prepared, {"db": {"service": service}})
        self.assertEqual(result["db"]["status"], "unsupported", result)
        self.assertEqual(result["db"]["issues"], [
            {"code": "compose_anonymous_volume", "destination": "/data"},
            {"code": "snapshot_image_unverified"},
        ])
        self.assertEqual(podman.call_args.args[0], ["image", "inspect", "--", service["image"]])

    def test_snapshot_helper_preflight_blocks_restore_before_mutating_volumes(self):
        from injector_core import sandbox_snapshots
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.state = {"status": "reset", "projects": ["owned"], "engine": "test-engine"}
            snapshot = "b" * 32
            path = sandbox_snapshots._path(session, snapshot)
            path.mkdir(parents=True)
            archive = path / "volume-0.tar"
            archive.write_bytes(b"archive")
            volume = {"name": "owned_data", "labels": {"com.docker.compose.project": "owned"},
                      "root": {"uid": 1, "gid": 2, "mode": 0o750}, **sandbox_snapshots._file_digest(archive)}
            (path / "snapshot.json").write_text(json.dumps({
                "schemaVersion": 2, "sessionId": session.id, "snapshotId": snapshot, "engine": "test-engine",
                "createdAt": 1, "attempt": 1, "volumes": [volume], "scratch": None
            }), encoding="utf-8")
            with (patch.object(sandbox_snapshots, "_storage", return_value=[]),
                  patch.object(runtime, "_podman", return_value="") as podman,
                  patch.object(sandbox_snapshots, "_volume_helper",
                               side_effect=sandbox_snapshots.SnapshotError("snapshot_helper_failed", "unavailable"))):
                with self.assertRaisesRegex(sandbox_snapshots.SnapshotError, "unavailable"):
                    sandbox_snapshots.restore(session, None, snapshot, confirm=True)
                podman.assert_called_once_with(["volume", "ls", "-q"])
            self.assertNotIn("restorePending", session.state)
            self.assertFalse(sandbox_snapshots.restore_workspace(session).exists())

    def test_legacy_snapshot_preview_discloses_missing_root_permissions(self):
        from injector_core import sandbox_snapshots
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.state = {"status": "stopped", "projects": ["owned"], "engine": "test-engine"}
            snapshot = "b" * 32
            path = sandbox_snapshots._path(session, snapshot)
            path.mkdir(parents=True)
            volume = {"name": "owned_data", "labels": {"com.docker.compose.project": "owned"},
                      "sha256": "0" * 64, "bytes": 0}
            (path / "snapshot.json").write_text(json.dumps({
                "schemaVersion": 1, "sessionId": session.id, "snapshotId": snapshot, "engine": "test-engine",
                "createdAt": 1, "attempt": 1, "volumes": [volume], "scratch": None
            }), encoding="utf-8")
            with (patch.object(sandbox_snapshots, "_storage", return_value=[volume]),
                  patch.object(runtime, "_podman", return_value="owned_data") as podman):
                preview = sandbox_snapshots.restore(session, None, snapshot)
                podman.assert_called_once_with(["volume", "ls", "-q"])
            self.assertEqual(preview["legacyRootMetadataMissing"], ["owned_data"])
            self.assertFalse(sandbox_snapshots.snapshots(session)["snapshots"][0]["rootMetadataComplete"])

    def test_active_data_job_blocks_lifecycle_mutations_and_reports_recovery(self):
        from injector_core import sandbox_data_jobs
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.directory.mkdir(parents=True)
            job = "b" * 32
            session.state = {"sessionId": session.id, "status": "stopped", "nodes": {},
                             "dataJob": job, "input": {"project": folder, "registry": str(Path(folder) / "registry.json"),
                                                       "target": "main"}}
            session.update()
            sandbox_data_jobs._directory(session, job).mkdir(parents=True)
            sandbox_data_jobs._write(session, {"sessionId": session.id, "jobId": job, "operation": "snapshot",
                                               "createdAt": 1, "status": "running", "options": {},
                                               "worker": {"pid": 123, "createdAt": 1}})
            with patch.object(sandbox, "_worker_alive", return_value=True):
                for operation, options in (("restart", {}), ("reset", {"confirm": True}), ("snapshot", {})):
                    result = sandbox.dispatch(operation, session=session.id, **options)
                    self.assertEqual((result["error"]["code"], result["error"]["jobId"]),
                                     ("data_operation_busy", job))
                    self.assertEqual(result["nextAction"]["arguments"]["job"], job)
                status = sandbox.dispatch("status", session=session.id, compact=True)
                self.assertEqual(status["nextAction"]["arguments"]["job"], job)
            with patch.object(sandbox, "_worker_alive", return_value=False):
                self.assertEqual(sandbox_data_jobs.status(session, job)["jobStatus"], "interrupted")
                sandbox_data_jobs.require_idle(session)
                incomplete = "c" * 32
                stage = session.directory / "snapshots" / (".creating-" + incomplete)
                stage.mkdir(parents=True)
                (stage / "volume-0.tar").write_bytes(b"incomplete")
                self.assertEqual(sandbox.dispatch("snapshots", session=session.id)["incompleteCaptures"], [incomplete])
                self.assertTrue(sandbox.dispatch("snapshot-delete", session=session.id, snapshot=incomplete)["incomplete"])
                self.assertTrue(stage.exists())
                self.assertEqual(sandbox.dispatch("snapshot-delete", session=session.id, snapshot=incomplete,
                                                 confirm=True)["status"], "deleted")
                self.assertFalse(stage.exists())

    def test_invalid_data_jobs_and_racing_attempt_changes_never_start_cleanup(self):
        from injector_core import sandbox_data_jobs
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.directory.mkdir(parents=True)
            session.state = {"sessionId": session.id, "attempt": 1, "status": "stopped", "nodes": {},
                             "input": {"project": folder, "registry": "registry.json"}}
            newer = sandbox.Session(session.id)
            newer.state = {**session.state, "attempt": 2}
            newer.update()
            with patch.object(sandbox, "_cleanup_locked", side_effect=AssertionError("wrong attempt")):
                with self.assertRaisesRegex(RegistryError, "read sandbox status"):
                    sandbox.cleanup(session, reset=True)
                with self.assertRaisesRegex(RegistryError, "read sandbox status"):
                    sandbox_data_jobs.submit(session, "reset", {})
            job = "b" * 32
            sandbox_data_jobs._directory(newer, job).mkdir(parents=True)
            record = {"sessionId": session.id, "jobId": job, "operation": "stop",
                      "createdAt": 1, "status": "complete", "options": {}}
            for broken in (None, record, {**record, "result": None}, {**record, "attempt": 0}):
                sandbox._write(sandbox_data_jobs._directory(newer, job) / "job.json", broken)
                response = sandbox.dispatch("data-status", session=session.id, job=job)
                self.assertEqual(response["error"]["code"], "unknown_data_job")
                with self.assertRaises(RegistryError):
                    sandbox_data_jobs._read(newer, job, required=False)
            sandbox_data_jobs._write(newer, {**record, "result": {"status": "stopped"}})
            self.assertIsNone(sandbox_data_jobs.status(newer, job)["attempt"])
            newer.update(status="ready", dataJob=job, dataJobOperation="stop")
            (sandbox_data_jobs._directory(newer, job) / "job.json").write_text("{", encoding="utf-8")
            status = sandbox.dispatch("status", session=session.id, compact=True)
            self.assertEqual((status["status"], status["error"]["code"]), ("cleanup_failed", "unknown_data_job"))

    def test_pending_and_interrupted_cleanup_status_are_not_reported_ready(self):
        from injector_core import sandbox_data_jobs
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.directory.mkdir(parents=True)
            job = "b" * 32
            session.state = {"sessionId": session.id, "status": "ready", "nodes": {},
                             "dataJob": job, "dataJobOperation": "reset", "input": {
                                 "project": folder, "registry": str(Path(folder) / "registry.json"), "target": "main"}}
            session.update()
            sandbox_data_jobs._directory(session, job).mkdir(parents=True)
            sandbox_data_jobs._write(session, {"sessionId": session.id, "jobId": job, "operation": "reset",
                                               "createdAt": 1, "status": "running", "options": {},
                                               "worker": {"pid": 123, "createdAt": 1}})
            with patch.object(sandbox, "_worker_alive", return_value=True):
                status = sandbox.dispatch("status", session=session.id, compact=True)
                self.assertEqual(status["status"], "resetting", status)
                self.assertEqual(status["nextAction"]["arguments"]["job"], job)
                blocked = sandbox.dispatch("restart", session=session.id)
                self.assertEqual(blocked["error"]["code"], "data_operation_busy")
            with patch.object(sandbox, "_worker_alive", return_value=False):
                status = sandbox.dispatch("status", session=session.id, compact=True)
                self.assertEqual(status["status"], "cleanup_failed", status)
                self.assertEqual(status["error"]["code"], "data_worker_exited")
                blocked = sandbox.dispatch("restart", session=session.id)
                self.assertEqual(blocked["error"]["code"], "cleanup_pending", blocked)
                blocked = sandbox.dispatch("snapshot", session=session.id, wait_ms=0)
                self.assertEqual(blocked["error"]["code"], "cleanup_pending", blocked)
                recovered = sandbox.dispatch("reset", session=session.id, confirm=True)
                self.assertEqual(recovered["status"], "reset", recovered)
                self.assertEqual(sandbox.dispatch("data-status", session=session.id, job=job)["jobStatus"], "interrupted")
                self.assertEqual(sandbox.dispatch("status", session=session.id, compact=True)["status"], "reset")

    def test_documented_sandbox_commands_parse_in_both_languages(self):
        for name in ("agent-runtime.md", "devin.md", "work-items/T-600.md"):
            english = ROOT / "docs" / name
            korean = english.with_suffix(".ko.md")
            parsed = []
            for page in (english, korean):
                commands = []
                for block in re.findall(r"```(?:text|bash)\n(.*?)```", page.read_text(encoding="utf-8"), re.S):
                    for line in block.splitlines():
                        command = shlex.split(line)
                        if len(command) < 2:
                            continue
                        if Path(command[1]).name == "devin_setup.py":
                            with self.subTest(page=page.name, command=line):
                                commands.append(vars(devin_setup.argument_parser().parse_args(command[2:])))
                        if len(command) < 4 or Path(command[1]).name != "injector.py" or command[2] != "sandbox":
                            continue
                        parsers = {"broker": sandbox_broker.argument_parser, "mcp": sandbox_mcp.argument_parser}
                        factory = parsers.get(command[3])
                        with self.subTest(page=page.name, command=line):
                            options = vars(factory().parse_args(command[4:]) if factory else sandbox.argument_parser().parse_args(command[3:]))
                            if options.get("operation") == "reset":
                                self.assertTrue(options["confirm"] or options["preview"])
                            commands.append(options)
                self.assertTrue(commands, page)
                parsed.append(commands)
            self.assertEqual(*parsed)

    def test_generated_config_uses_explicit_python_and_preserves_paths(self):
        with TemporaryDirectory(prefix="Injector config ") as folder:
            root = Path(folder).resolve()
            python = root / ".venv" / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.touch()
            files = [root / name for name in ("my registry.json", "scenario.json", "baseline.json")]
            for file in files:
                file.touch()
            args = argparse.Namespace(registry=str(files[0]), project=str(root), project_root=[str(root)],
                                      scenario=[str(files[1])], baseline=[str(files[2])],
                                      default_scenario=str(files[1]), default_baseline=str(files[2]))
            with patch.object(os, "environ", {**os.environ, "PATH": str(root)}), patch.object(devin_setup, "PYTHON", python):
                config = devin_setup.mcp_config(args)["mcpServers"]["injector-sandbox"]
            self.assertEqual(config["command"], str(python))
            self.assertEqual(config["args"][:3], [str(ROOT / "injector.py"), "sandbox", "mcp"])
            self.assertEqual(vars(sandbox_mcp.argument_parser().parse_args(config["args"][3:])), vars(args))

    def test_read_only_mcp_diagnostics_leave_stopped_broker_stopped(self):
        with patch.object(sandbox_broker, "_record", return_value=None), patch.object(sandbox_broker, "_manage") as manage, \
                patch.object(sandbox_broker, "dispatch", return_value={"status": "ok"}) as dispatch:
            result = sandbox_broker.mcp_launch("doctor", {"registry": "test", "project": "test"})
            self.assertEqual(result["status"], "ok")
            self.assertEqual(sandbox_broker.broker_health()["status"], "stopped")
        manage.assert_not_called()
        dispatch.assert_called_once()

    def test_control_plane_warns_when_attempt_or_process_changes_without_replaying(self):
        with patch.object(sandbox_broker, "broker_health", return_value={"status": "stopped"}), \
                patch.object(sandbox_mcp, "_session", return_value=SimpleNamespace(attempt=3)):
            session = "b" * 32
            result = {"sessionId": session, "attempt": 2, "sessionIdentity": {
                "processes": [{"node": "app", "state": "identity_changed"}]}}
            report = sandbox_mcp._control_plane({"sourceDigest": sandbox_mcp._ADAPTER_DIGEST},
                                                result, {"registry": "approved"}, session)
            self.assertFalse(report["consistent"])
            self.assertEqual(report["warnings"], ["session_identity_changed", "process_identity_changed"])
            self.assertEqual(report["session"]["attempt"], 3)
            with self.assertRaises(sandbox.SandboxError):
                sandbox_mcp._read_checkout("start", {}, {})

    def test_broker_status_and_doctor_detect_dirty_tree_without_changing_head(self):
        with TemporaryDirectory() as folder, patch.object(sandbox_broker, "ROOT", Path(folder)), \
                patch.object(sandbox_broker, "_checkout_revision", return_value="a" * 40), \
                patch.object(sandbox_broker, "_read", return_value={"version": "1"}):
            root = Path(folder)
            (root / "injector.py").write_bytes(b"")
            module = root / "injector_core" / "runner.py"
            module.parent.mkdir()
            module.write_bytes(b"before")
            (root / "verifier").mkdir()
            runtime = sandbox_broker._runtime_metadata()
            self.assertEqual(len(runtime["sourceDigest"]), 64)
            running = {"status": "running", "runtime": runtime}
            with patch.object(sandbox_broker, "_record", return_value={"pid": 42}), \
                    patch.object(sandbox_broker, "_health", return_value=running), \
                    patch.object(sandbox_broker, "_request", return_value={"broker": running}):
                (root / "notes.md").write_bytes(b"review")
                (module.parent / "__pycache__").mkdir()
                (module.parent / "__pycache__" / "runner.pyc").touch()
                self.assertFalse(sandbox_broker.broker_health()["stale"])
                module.write_bytes(b"edited")
                for report in (sandbox_broker.broker_health(), sandbox_broker.mcp_launch("doctor", {})["broker"]):
                    self.assertTrue(report["stale"])
                    self.assertTrue(report["sourceChanged"])
                    self.assertEqual(report["checkoutRevision"], runtime["commit"])
                    self.assertEqual(report["refreshCommand"][-3:], ["sandbox", "broker", "refresh"])
                module.write_bytes(b"before")
                self.assertFalse(sandbox_broker.broker_health()["stale"])
                extra = root / "verifier" / "new.py"
                extra.touch()
                self.assertTrue(sandbox_broker.broker_health()["stale"])
                extra.unlink()
                with patch.object(sandbox_broker, "_checkout_revision", return_value=None):
                    self.assertFalse(sandbox_broker.broker_health()["stale"])
                    module.unlink()
                    self.assertTrue(sandbox_broker.broker_health()["stale"])

    def test_broker_status_compares_current_and_legacy_startup_revisions(self):
        head = "a" * 40
        for runtime, current, expected in (({"commit": head}, head, False),
                                            ({"revision": "b" * 7}, head, True),
                                            ({"revision": head[:7]}, head, False),
                                            ({"commit": head}, None, None)):
            with (
                self.subTest(runtime=runtime, current=current),
                patch.object(sandbox_broker, "_record", return_value={"pid": 42}),
                patch.object(sandbox_broker, "_health", return_value={"status": "running", "runtime": runtime}),
                patch.object(sandbox_broker, "_checkout_revision", return_value=current),
            ):
                result = sandbox_broker.broker_health()
                self.assertIs(result["stale"], expected)
                self.assertEqual(result["checkoutRevision"], current)
                if expected:
                    self.assertEqual(result["refreshCommand"][-3:], ["sandbox", "broker", "refresh"])
                    self.assertIn("revision", result["warning"])
                else:
                    self.assertNotIn("refreshCommand", result)

    def test_mcp_doctor_flags_stale_broker_running_older_code(self):
        old_result = {"status": "ready", "broker": {"status": "running", "runtime": {"revision": "a" * 7}}}
        with (patch.object(sandbox_broker, "_record", return_value={"pid": 42}),
              patch.object(sandbox_broker, "_request", return_value=old_result),
              patch.object(sandbox_broker, "_checkout_revision", return_value="b" * 40)):
            result = sandbox_broker.mcp_launch("doctor", {})
        self.assertIs(result["broker"]["stale"], True)

    def test_mcp_recovers_dead_broker_once_for_a_refused_request(self):
        old = {"pid": 42, "createdAt": 1}
        replacement = {"pid": 43, "createdAt": 2}
        refused = sandbox_broker._RequestError(URLError(ConnectionRefusedError()))
        with (patch.object(sandbox_broker, "_record", side_effect=[old, replacement]),
              patch.object(sandbox_broker, "_worker_alive", return_value=False),
              patch.object(sandbox_broker, "_manage") as manage,
              patch.object(sandbox_broker, "_request", side_effect=[refused, {"status": "queued"}]) as request):
            result = sandbox_broker.mcp_launch("start", {"project": "test"}, request_id="same-request")
        self.assertEqual(result["status"], "queued")
        manage.assert_called_once_with("start", automatic=True)
        self.assertEqual([call.kwargs["record"] for call in request.call_args_list], [old, replacement])
        self.assertEqual([call.args[1]["request_id"] for call in request.call_args_list], ["same-request"] * 2)

    def test_mcp_leaves_live_brokers_and_uncertain_mutations_for_diagnosis(self):
        record = {"pid": 42, "createdAt": 1, "runtime": {"revision": "a" * 7}}
        for alive, failure in ((True, URLError(ConnectionRefusedError())), (False, TimeoutError())):
            with (
                self.subTest(alive=alive),
                patch.object(sandbox_broker, "_record", return_value=record),
                patch.object(sandbox_broker, "_worker_alive", return_value=alive),
                patch.object(sandbox_broker, "_checkout_revision", return_value="b" * 40),
                patch.object(sandbox_broker, "_manage") as manage,
                patch.object(sandbox_broker, "_request", side_effect=sandbox_broker._RequestError(failure)) as request,
            ):
                result = sandbox_broker.mcp_launch("restart", {}, session="fixture")
            self.assertEqual(result["error"]["code"], "broker_unavailable")
            self.assertIs(result["diagnostics"]["broker"]["stale"], True)
            if not alive:
                self.assertIn("may have been accepted", result["error"]["message"])
            manage.assert_not_called()
            request.assert_called_once()

    def test_broker_start_failure_surfaces_child_stderr_and_exit_code(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            log = root / "broker.log"
            (root / "injector.py").write_text(
                "import sys\nprint('fixture bind failure', file=sys.stderr)\nraise SystemExit(23)\n", encoding="utf-8")
            with (patch.object(sandbox_broker, "ROOT", root), patch.object(sandbox_broker, "DIAGNOSTICS", log),
                  patch.object(sandbox_broker, "_record", return_value=None)):
                with self.assertRaises(sandbox_broker._StartupError) as caught:
                    sandbox_broker._spawn(False)
                with patch.object(sandbox_broker, "_manage", side_effect=caught.exception):
                    result = sandbox_broker.mcp_launch("start", {})
            self.assertEqual(result["diagnostics"]["startupExitCode"], 23)
            self.assertIn("fixture bind failure", result["diagnostics"]["startupLogTail"])
            self.assertIn("fixture bind failure", log.read_text(encoding="utf-8"))

    def test_capabilities_discovers_choices_without_resolving_secret_values(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            data["schemaVersion"] = "1.1"
            main = data["nodes"][0]
            secret = "private-registry-content"
            main["variants"]["local"]["env"]["PROBE_TOKEN"] = secret
            main["variants"]["alternate"] = process_variant(23456)
            main["variants"]["container"] = process_variant(23457)
            main["variants"]["container"]["execution"] = {
                "type": "compose", "file": "compose.yaml", "service": "main", "projectName": "test",
                "gradleBootJar": {"buildRoot": "services/main", "task": ":bootJar"},
            }
            write_registry(root, data)
            result = sandbox.dispatch("capabilities", registry=str(root / "registry.json"), target="main",
                                      variant=["main=alternate"])
            self.assertEqual(result["profiles"]["dummy"]["targets"], ["main"])
            self.assertEqual(result["profiles"]["dummy"]["recommendedVariants"]["main"], "local")
            self.assertEqual(result["variantSyntax"], "NODE=VARIANT")
            self.assertEqual(result["nodes"]["main"]["variants"]["alternate"]["runner"], "process")
            endpoint = result["plan"]["steps"][-1]["endpoints"]["http"]
            self.assertEqual(endpoint["addresses"]["host"]["port"], 23456)
            self.assertNotIn(secret, repr(result))

            with patch.object(sandbox, "load_registry", wraps=sandbox.load_registry) as load, \
                    patch.object(runtime, "load_registry", side_effect=AssertionError("redundant registry load")):
                short = sandbox.dispatch("capabilities", registry=str(root / "registry.json"), target="main",
                                         variant=["main=alternate"], compact=True)
            load.assert_called_once()
            self.assertEqual(short["plan"], result["plan"])
            self.assertEqual(short["profiles"], {"dummy": {"targets": ["main"]}})
            self.assertNotIn("nodes", short)
            self.assertEqual(short["variantChoices"]["main"]["selected"], "alternate")
            self.assertEqual(short["variantChoices"]["main"]["default"], "local")
            self.assertEqual(short["variantChoices"]["main"]["options"],
                             {"local": {"runner": "process", "dependencies": ["dependency"]},
                              "alternate": {"runner": "process", "dependencies": []},
                              "container": {"runner": "compose", "dependencies": [],
                                            "gradleBootJar": {"buildRoot": "services/main", "task": ":bootJar"}}})
            self.assertNotIn(secret, repr(short))

    def test_compact_sandbox_status_suggests_latest_logs_without_returning_full_graph(self):
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.state = {"sessionId": session.id, "status": "failed", "attempt": 2,
                             "input": {"target": "main", "profile": "local", "project": folder},
                             "nodes": {"dependency": {"runner": "compose", "phase": "ready"},
                                       "main": {"runner": "process", "phase": "building"}},
                             "error": {"node": "main", "code": "gradle_build_failed", "message": "build failed"}}
            result = sandbox.status(session, compact=True)
            self.assertNotIn("nodes", result)
            self.assertEqual(result["progress"]["phases"], {"ready": 1, "building": 1})
            self.assertEqual(result["nextAction"]["tool"], "sandbox_logs")
            self.assertEqual(result["nextAction"]["arguments"]["node"], "main")
            self.assertTrue(result["nextAction"]["arguments"]["tail"])
            self.assertIn("bootJar", result["error"]["remediation"])

    def test_compact_status_selects_direct_failure_and_shortest_dependency_path(self):
        nodes = {"app": {"runner": "process", "dependencies": ["long", "alias"]},
                 "long": {"runner": "process", "dependencies": ["alias"]},
                 "alias": {"runner": "alias", "dependencies": ["storage"]},
                 "storage": {"runner": "compose", "dependencies": []}}
        health = {"alias": {"status": "unready", "code": "dependency_unready"},
                  "storage": {"status": "unready", "code": "compose_health"}}
        result = sandbox._compact_status({"sessionId": "a" * 32, "status": "degraded", "input": {"target": "app"},
                                          "affectedNodes": ["alias", "storage"], "nodes": nodes, "health": health,
                                          "order": ["storage", "alias", "long", "app"]})
        self.assertEqual(result["dependencyPath"], ["app", "alias", "storage"])
        self.assertEqual(result["focusHealth"], health["storage"])
        self.assertEqual(result["focusNode"], "storage")
        self.assertEqual(result["nextAction"]["arguments"]["node"], "storage")

    def test_startup_timings_sum_repeated_phases_and_exclude_rollback(self):
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.state = {"sessionId": session.id, "status": "failed", "input": {"target": "main"},
                             "nodes": {"main": {"runner": "process"}}}
            with (patch.object(sandbox, "_write"), patch.object(sandbox.time, "monotonic", side_effect=[1, 2, 5, 6, 8, 12])):
                for phase in ("starting", "building", "starting", "waiting", "rollback", "stopped"):
                    session.emit({"node": "main", "phase": phase} if phase != "rollback" else {"phase": phase})
            summary = sandbox._compact_status(session.state)
            self.assertEqual(summary["slowestNodes"], [{"node": "main", "totalMs": 7000,
                "phasesMs": {"starting": 2000, "building": 3000, "waiting": 2000}}])

    def test_status_reads_only_the_latest_verification_result(self):
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.state = {"sessionId": session.id, "attempt": 1, "status": "stopped", "nodes": {}, "input": {}}
            for number in range(12):
                run = session.attempt_directory / "verifications" / f"{number:032x}"
                run.mkdir(parents=True)
                (run / "request.json").write_text(json.dumps({"attempt": 1, "scenario": "test", "baseline": None,
                                                              "createdAt": number}), encoding="utf-8")
                (run / "result.json").write_text('{"status":"complete","verdict":"PASS"}', encoding="utf-8")
            with patch.object(sandbox, "_read", wraps=sandbox._read) as read:
                result = sandbox.status(session, compact=True)
            self.assertEqual(result["verification"]["runId"], run.name)
            self.assertEqual(result["verification"]["verdict"], "INCONCLUSIVE")
            self.assertEqual(result["verification"]["recordedVerdict"], "PASS")
            self.assertEqual(result["verification"]["evidenceStatus"], "unverified")
            self.assertEqual(sum(call.args[0].name == "result.json" for call in read.call_args_list), 1)

    def test_latest_verification_is_indexed_and_never_substitutes_an_older_result(self):
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.state = {"sessionId": session.id, "attempt": 1, "status": "stopped", "nodes": {}, "input": {}}
            parent = session.attempt_directory / "verifications"
            for number in range(3):
                run = parent / f"{number:032x}"
                run.mkdir(parents=True)
                sandbox._publish_verification(run, {"attempt": 1, "scenario": "test", "baseline": None,
                                                    "createdAt": number})
                (run / "result.json").write_text('{"status":"failed"}', encoding="utf-8")
            with patch.object(sandbox, "_run_directories", side_effect=AssertionError("history scanned")):
                self.assertEqual(sandbox.status(session)["verification"]["runId"], run.name)
                request = run / "request.json"
                for damaged in ("{}", "{", None):
                    if damaged is None:
                        request.unlink()
                    else:
                        request.write_text(damaged, encoding="utf-8")
                    result = sandbox.status(session, compact=True)
                    self.assertEqual(result["status"], "stopped")
                    self.assertEqual(result["verification"]["runId"], run.name)
                    self.assertEqual(result["verification"]["verdict"], "INCONCLUSIVE")
            history = sandbox.verifications(session)
            self.assertEqual(history["latest"], run.name)
            self.assertEqual(history["runs"][-1]["verdict"], "INCONCLUSIVE")
            self.assertEqual(sandbox.verifications(session, run=run.name)["verdict"], "INCONCLUSIVE")
            (parent / "latest.json").write_text('{"runId":"../outside"}', encoding="utf-8")
            self.assertEqual(sandbox.status(session)["verification"]["verdict"], "INCONCLUSIVE")

    def test_failed_index_write_cannot_hide_an_admitted_verification(self):
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.state = {"attempt": 1, "status": "stopped"}
            parent = session.attempt_directory / "verifications"
            save = sandbox._write

            def fail_index(path, data):
                if path.name == "latest.json":
                    raise OSError("index unavailable")
                save(path, data)

            for number in (1, 2):
                run = parent / f"{number:032x}"
                run.mkdir(parents=True)
                with patch.object(sandbox, "_write", side_effect=save if number == 1 else fail_index):
                    sandbox._publish_verification(run, {"attempt": 1, "scenario": "test", "baseline": None,
                                                        "createdAt": number})
                self.assertEqual(sandbox._latest_verification(session)["runId"], run.name)
            self.assertFalse((parent / "latest.json").exists())

    def test_selected_verification_skips_unrelated_history_and_rejects_invalid_ids(self):
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.state = {"attempt": 3, "status": "ready"}
            parent = session.attempt_directory / "verifications"
            for number in range(20):
                run = parent / f"{number:032x}"
                run.mkdir(parents=True)
                (run / "request.json").write_text(json.dumps({"attempt": 3, "scenario": "test", "baseline": None,
                                                              "createdAt": number}), encoding="utf-8")
                (run / "result.json").write_text('{"status":"complete"}', encoding="utf-8")
            previous = session.directory_for_attempt(2)
            previous.mkdir()
            (previous / "outcome.json").write_text('{"verification":{"status":"complete"}}', encoding="utf-8")
            with patch.object(sandbox, "_read", wraps=sandbox._read) as read, \
                    patch.object(sandbox, "_run_directories", side_effect=AssertionError("history scanned")):
                self.assertEqual(sandbox.verifications(session, run=run.name, wait_ms=3)["status"], "complete")
                self.assertEqual(read.call_count, 2)
                self.assertEqual(sandbox.verifications(session, run="legacy-2")["attempt"], 2)
                with self.assertRaisesRegex(RegistryError, "not found"):
                    sandbox.verifications(session, run="../status.json")

    def test_doctor_without_registry_reports_selected_host_inputs(self):
        with TemporaryDirectory() as folder, socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            with patch.object(sandbox_health, "_java_version", return_value=17), \
                    patch.object(sandbox_health.shutil, "which", side_effect=lambda tool: tool if tool != "podman" else None):
                report = sandbox.dispatch("doctor", host=True, java_min=21, port=[str(port)], fixture=["missing"], project=folder)
            self.assertEqual(report["status"], "blocked", report)
            self.assertNotIn("registryCheck", report)
            checks = {entry["code"]: entry for entry in report["checks"]}
            self.assertEqual((checks["java_toolchain"]["major"], checks["java_toolchain"]["status"]), (17, "blocked"))
            self.assertEqual(checks["fixture_path"]["status"], "blocked")
            self.assertEqual(checks["host_port"]["status"], "blocked")

    def test_target_doctor_checks_registry_java_separately_from_host_java(self):
        with TemporaryDirectory() as folder:
            project = Path(folder).resolve()
            app_java = project / ("java.exe" if os.name == "nt" else "java")
            app_java.touch(mode=0o755)
            data = fixture(project)
            data["schemaVersion"] = "1.1"
            execution = data["nodes"][0]["variants"]["local"]["execution"]
            execution.update(command=[str(app_java), "example.App"], javaMajor=21)
            write_registry(project, data)
            inputs = {"registry": str(project / "registry.json"), "target": "main"}
            with (patch.object(sandbox_health, "_java_version", return_value=26),
                  patch.object(sandbox_health.shutil, "which", side_effect=lambda tool: None if tool == "podman" else tool),
                  patch.object(runtime, "_java_version", return_value=17) as selected):
                report = sandbox.dispatch("doctor", **inputs)
                self.assertEqual(report["status"], "blocked", report)
                host = next(row for row in report["checks"] if row["code"] == "java_toolchain")
                self.assertEqual((host["scope"], host["major"]), ("host", 26))
                self.assertEqual(report["registryCheck"]["error"]["code"], "java_version_mismatch", report)
                self.assertEqual(report["registryCheck"]["javaRuntimes"],
                                 [{"node": "main", "executable": str(app_java), "major": 17, "requiredMajor": 21}])
                self.assertEqual(selected.call_args.args, (str(app_java),))
                self.assertEqual(selected.call_args.kwargs["cwd"], project)
                with patch.object(runtime, "_start_process") as launch, self.assertRaisesRegex(RegistryError, "Java 21"):
                    runtime.prepare(project, "main", "dummy")
                launch.assert_not_called()
                selected.return_value = 26
                self.assertEqual(sandbox.dispatch("check", **inputs)["error"]["code"], "java_version_mismatch")
                selected.return_value = 21
                self.assertEqual(sandbox.dispatch("check", **inputs)["status"], "ready")
