from contextlib import redirect_stderr
from io import BytesIO, StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from injector_core import sandbox_logs
from injector_core import sandbox
from test_runtime import fixture, write_registry


class LogCaptureTests(unittest.TestCase):
    def test_live_process_starts_after_oversized_output(self):
        with TemporaryDirectory() as folder:
            project = Path(folder).resolve()
            data = fixture(project)
            variant = data["nodes"][0]["variants"]["local"]
            variant["env"]["PROBE_TOKEN"] = "oversized-private-value"
            variant["readiness"]["timeoutSeconds"] = 10
            script = variant["execution"]["command"]
            script[-1] = ("import os; print(os.environ['PROBE_TOKEN'] + 'x' * (1024 * 1024 * 2), flush=True); "
                          "print('startup ' + os.environ['PROBE_TOKEN'], flush=True); " + script[-1])
            write_registry(project, data)
            started = sandbox.dispatch("start", registry=str(project / "registry.json"), target="main", wait_ms=15000)
            session = started["sessionId"]
            try:
                self.assertEqual(started["status"], "ready", started)
                deadline = time.monotonic() + 5
                while True:
                    page = sandbox.dispatch("logs", session=session, node="main", tail=True)
                    messages = [event["text"] for event in page["events"]]
                    if "startup <redacted>" in messages or time.monotonic() >= deadline:
                        break
                    time.sleep(0.05)
                self.assertIn("startup <redacted>", messages)
                self.assertIn("[oversized log line discarded]", messages)
                self.assertEqual(page["captureIssues"], {"main": ["oversized-lines"]})
                self.assertNotIn(b"oversized-private-value", Path(page["artifacts"]["main"]).read_bytes())
            finally:
                if started["status"] in ("queued", "starting"):
                    sandbox.dispatch("cancel", session=session)
                sandbox.dispatch("reset", session=session, confirm=True)

    def test_oversized_line_is_discarded_once_and_next_line_is_masked(self):
        with TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "probe.sqlite"
            stream = BytesIO(b"private-value" + b"x" * (3 * sandbox_logs._MAX_LINE_BYTES)
                             + b"\nprivate-value\n")
            with redirect_stderr(StringIO()):
                sandbox_logs.capture(stream, path, ["private-value"])
            rows, _, _ = sandbox_logs.read(path, 0, 10)
            self.assertEqual([row[2] for row in rows], ["[oversized log line discarded]", "<redacted>"])
            self.assertEqual(path.with_suffix(".txt").read_bytes(),
                             b"[oversized log line discarded]\n<redacted>\n")
            self.assertTrue(path.with_suffix(".oversized-lines").is_file())

    def test_log_response_exposes_capture_gaps(self):
        with TemporaryDirectory() as folder, patch.object(sandbox, "ROOT", Path(folder).resolve()):
            session = sandbox.Session("a" * 32)
            session.directory.mkdir(parents=True)
            session.state = {"nodes": {"probe": {}}}
            path = session.log_path("probe")
            with patch.object(sandbox_logs, "_MAX_LINE_BYTES", 8), redirect_stderr(StringIO()):
                sandbox_logs.capture(BytesIO(b"123456789\nnext\n"), path, [])
            response = sandbox.logs(session, node="probe")
            self.assertEqual(response["captureIssues"], {"probe": ["oversized-lines"]})
            self.assertEqual([event["text"] for event in response["events"]], ["[oversized log line discarded]", "next"])

    def test_mask_replacements_are_not_processed_as_additional_secrets(self):
        with TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "probe.sqlite"
            sandbox_logs.capture(BytesIO(b"secret\n"), path, ["secret", "redacted"])
            self.assertEqual(path.with_suffix(".txt").read_bytes(), b"<redacted>\n")

    def test_archive_open_failure_preserves_live_cursor(self):
        with TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "probe.sqlite"
            opened = os.open

            def fail_archive(filename, *args, **options):
                if Path(filename) == path.with_suffix(".txt"):
                    raise OSError("archive unavailable")
                return opened(filename, *args, **options)

            with patch.object(sandbox_logs.os, "open", side_effect=fail_archive), redirect_stderr(StringIO()):
                sandbox_logs.capture(BytesIO(b"secret\nlast\n"), path, ["secret"])
            rows, _, _ = sandbox_logs.read(path, 0, 10)
            self.assertEqual([row[2] for row in rows], ["<redacted>", "last"])
            self.assertTrue(path.with_suffix(".archive-incomplete").is_file())

    def test_failed_sinks_do_not_stop_draining(self):
        with TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "probe.sqlite"
            opened = os.open
            data = b"output\n" * 20000
            stream = BytesIO(data)

            def fail_sinks(filename, *args, **options):
                if Path(filename) in (path, path.with_suffix(".txt")):
                    raise OSError("storage unavailable")
                return opened(filename, *args, **options)

            with patch.object(sandbox_logs.os, "open", side_effect=fail_sinks), redirect_stderr(StringIO()):
                sandbox_logs.capture(stream, path, [])
            self.assertEqual(stream.tell(), len(data))
            self.assertTrue(path.with_suffix(".archive-incomplete").is_file())
            self.assertTrue(path.with_suffix(".cursor-incomplete").is_file())

    def test_archive_write_failure_still_persists_cursor(self):
        class FailedArchive:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def write(self, _data):
                raise OSError("disk full")

        with TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "probe.sqlite"
            def open_failed_archive(descriptor, *args, **options):
                os.close(descriptor)
                return FailedArchive()

            with patch.object(sandbox_logs.os, "fdopen", side_effect=open_failed_archive), redirect_stderr(StringIO()):
                sandbox_logs.capture(BytesIO(b"x" * 5000 + b"\nlast\n"), path, [])
            rows, _, _ = sandbox_logs.read(path, 0, 10)
            self.assertEqual([row[2] for row in rows], ["[long log line unavailable]", "last"])
            self.assertTrue(path.with_suffix(".archive-incomplete").is_file())
