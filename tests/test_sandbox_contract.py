"""Keep documented commands synchronized with the sandbox entry points."""
import argparse
import os
from pathlib import Path
import re
import shlex
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from injector_core import sandbox, sandbox_broker, sandbox_mcp
from scripts import devin_setup


ROOT = Path(__file__).resolve().parents[1]


class SandboxContractTests(unittest.TestCase):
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
                                      scenario=[str(files[1])], baseline=[str(files[2])])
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
