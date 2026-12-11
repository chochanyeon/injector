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


def prepare_environment(*, check, mcp):
    requirements = "requirements-mcp.txt" if mcp else "requirements.txt"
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

    modules = ["jsonschema", "yaml", "psutil", "podman_compose"]
    if mcp:
        modules.append("mcp")
    minimum = (3, 11) if mcp else (3, 10)
    python_check = f"import sys; sys.exit(sys.version_info < {minimum!r})"
    if subprocess.run([str(PYTHON), "-c", python_check], cwd=ROOT).returncode:
        raise RuntimeError(f"The Injector virtual environment needs Python {minimum[0]}.{minimum[1]} or newer.")
    if not check:
        subprocess.run([str(PYTHON), "-m", "pip", "install", "-r", requirements],
                       cwd=ROOT, stdout=sys.stderr, check=True)

    probe = (
        f"import {', '.join(modules)}\n"
        "import subprocess\n"
        "from injector_core.container_cli import compose_environment\n"
        "subprocess.run(['podman', 'compose', 'version'], env=compose_environment(), check=True)"
    )
    compose = subprocess.run([str(PYTHON), "-c", probe], cwd=ROOT, capture_output=True, text=True, timeout=15)
    if compose.returncode:
        raise RuntimeError(f"The Injector dependencies or Compose provider are unavailable. Check {requirements}.")
    return {"status": "ready", "python": str(PYTHON), "entrypoint": str(ROOT / "injector.py"),
            "mcp": mcp, "composeVersion": compose.stdout.strip()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check prerequisites without installing packages.")
    parser.add_argument("--mcp", action="store_true", help="Include the optional stdio MCP dependencies.")
    args = parser.parse_args()
    result = {"schemaVersion": 1, "operation": "devin-setup"}
    try:
        result.update(prepare_environment(check=args.check, mcp=args.mcp))
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        result.update(status="blocked", reason=str(error))
    print(json.dumps(result))
    return int(result["status"] != "ready")


if __name__ == "__main__":
    sys.exit(main())
