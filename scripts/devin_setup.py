"""Prepare or check the Injector checkout on the machine running Devin."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")


def prepare_environment(*, check, mcp, change_only=False):
    mcp = mcp or change_only
    if change_only and not shutil.which("git"):
        raise RuntimeError("Add Git to PATH on the machine running Verifier.")
    requirements = "requirements-mcp.txt" if mcp else "requirements.txt"
    if not change_only:
        if shutil.which("podman") is None:
            raise RuntimeError("Add Podman to PATH on the machine running Devin.")
        backend = subprocess.run(["podman", "info", "--format", "{{.Host.OS}}"],
                                 cwd=ROOT, capture_output=True, text=True, timeout=15)
        if backend.returncode or backend.stdout.strip() != "linux":
            raise RuntimeError("Devin cannot reach a Linux Podman backend on this machine.")
    if not PYTHON.is_file():
        if check:
            raise RuntimeError("The Injector virtual environment is missing. Run setup before checking it.")
        subprocess.run([sys.executable, "-m", "venv", str(ROOT / ".venv")],
                       cwd=ROOT, stdout=sys.stderr, check=True)

    modules = ["jsonschema", "yaml", "psutil"]
    if not change_only:
        modules.append("podman_compose")
    if mcp:
        modules.append("mcp")
    minimum = (3, 11) if mcp else (3, 10)
    python_check = f"import sys; sys.exit(sys.version_info < {minimum!r})"
    if subprocess.run([str(PYTHON), "-c", python_check], cwd=ROOT).returncode:
        raise RuntimeError(f"The Injector virtual environment needs Python {minimum[0]}.{minimum[1]} or newer.")
    if not check:
        subprocess.run([str(PYTHON), "-m", "pip", "install", "-r", requirements],
                       cwd=ROOT, stdout=sys.stderr, check=True)

    probe = f"import {', '.join(modules)}\n"
    if mcp:
        probe += "from mcp.server import MCPServer\nfrom mcp.types import ToolAnnotations\n"
    if not change_only:
        probe += (
            "import subprocess\n"
            "from injector_core.container_cli import compose_environment\n"
            "subprocess.run(['podman', 'compose', 'version'], env=compose_environment(), check=True)"
        )
    compose = subprocess.run([str(PYTHON), "-c", probe], cwd=ROOT, capture_output=True, text=True, timeout=15)
    if compose.returncode:
        raise RuntimeError(f"Check the dependencies in {requirements} and the enabled runtime prerequisites.")
    return {"status": "ready", "python": str(PYTHON), "entrypoint": str(ROOT / "injector.py"),
            "mcp": mcp, "composeVersion": compose.stdout.strip()}


def mcp_config(args):
    if not PYTHON.is_file():
        raise RuntimeError("Set up Injector's virtual environment with --mcp first.")
    change_policy = getattr(args, "change_policy", None)
    if getattr(args, "change_only", False):
        command = [str(ROOT / "injector.py"), "verify-change", "mcp",
                   "--project", str(Path(args.project).resolve(strict=True)),
                   "--policy", str(Path(change_policy).resolve(strict=True))]
        return {"mcpServers": {"verifier": {"command": str(PYTHON), "args": command}}}
    command = [str(ROOT / "injector.py"), "sandbox", "mcp", "--registry", str(Path(args.registry).resolve(strict=True))]
    for option, paths in (("--project", [args.project] if args.project else []), ("--project-root", args.project_root),
                          ("--scenario", args.scenario), ("--baseline", args.baseline)):
        for path in paths:
            command.extend([option, str(Path(path).resolve(strict=True))])
    for field in ("default_scenario", "default_baseline"):
        if value := getattr(args, field, None):
            command.extend(["--" + field.replace("_", "-"), str(Path(value).resolve(strict=True))])
    if change_policy:
        command.extend(["--change-policy", str(Path(change_policy).resolve(strict=True))])
    return {"mcpServers": {"injector-sandbox": {"command": str(PYTHON), "args": command}}}


def argument_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check prerequisites without installing packages.")
    parser.add_argument("--mcp", action="store_true", help="Include the optional stdio MCP dependencies.")
    parser.add_argument("--mcp-config", action="store_true", help="Print Devin STDIO configuration with an absolute Python path.")
    parser.add_argument("--change-only", action="store_true", help="Set up change verification without a Podman check.")
    parser.add_argument("--change-policy", help="Reviewed verification policy path for MCP.")
    parser.add_argument("--registry")
    parser.add_argument("--project")
    parser.add_argument("--target")
    parser.add_argument("--profile")
    parser.add_argument("--java-min", type=int)
    for option in ("--port", "--fixture", "--variant"):
        parser.add_argument(option, action="append", default=[])
    for option in ("--project-root", "--scenario", "--baseline"):
        parser.add_argument(option, action="append", default=[])
    parser.add_argument("--default-scenario")
    parser.add_argument("--default-baseline")
    return parser


def diagnose(args):
    command = [str(PYTHON), str(ROOT / "injector.py"), "sandbox", "doctor", "--host"]
    for field in ("registry", "project", "target", "profile", "java_min"):
        if (value := getattr(args, field)) is not None:
            command.extend(["--" + field.replace("_", "-"), str(value)])
    for field in ("port", "fixture", "variant"):
        for value in getattr(args, field):
            command.extend(["--" + field, value])
    if args.target and getattr(args, "default_scenario", None):
        command.extend(["--scenario", args.default_scenario])
    result = subprocess.run(command, capture_output=True, timeout=180)
    return json.loads(result.stdout)


def diagnose_change(project, policy):
    if not project:
        raise RuntimeError("Select --project for the change policy check.")
    command = [str(PYTHON), str(ROOT / "injector.py"), "verify-change", "doctor",
               "--project", str(project), "--policy", str(policy)]
    result = subprocess.run(command, capture_output=True, timeout=180)
    if not result.stdout:
        raise RuntimeError("Verifier diagnostics exited without a report. Check the selected Python environment.")
    return json.loads(result.stdout)


def main():
    parser = argument_parser()
    args = parser.parse_args()
    if args.mcp_config:
        if args.change_only and not (args.project and args.change_policy):
            parser.error("--change-only --mcp-config requires --project and --change-policy")
        if not args.change_only and not args.registry:
            parser.error("--mcp-config requires --registry")
        try:
            print(json.dumps(mcp_config(args), indent=2))
        except (OSError, RuntimeError) as error:
            parser.exit(1, f"{error}\n")
        return 0
    result = {"schemaVersion": 1, "operation": "devin-setup"}
    try:
        result.update(prepare_environment(check=args.check, mcp=args.mcp or bool(args.change_policy),
                                          change_only=args.change_only))
        if not args.change_only and (args.check or args.registry or args.target or args.java_min is not None or args.port or args.fixture):
            report = result["diagnostics"] = diagnose(args)
            if report["status"] != "ready":
                result.update(status="blocked", reason="Host or registry diagnostics reported a blocker.")
        if args.change_policy:
            project = args.project or result.get("diagnostics", {}).get("registryCheck", {}).get("project")
            if project or result["status"] == "ready":
                change = result["changeDiagnostics"] = diagnose_change(project, args.change_policy)
                if change["state"] != "ready":
                    result.update(status="blocked", reason="Check the reported diagnostics before starting verification.")
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
        result.update(status="blocked", reason=str(error))
    print(json.dumps(result))
    return int(result["status"] != "ready")


if __name__ == "__main__":
    sys.exit(main())
