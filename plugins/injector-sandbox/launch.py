"""Launch the explicitly configured local Injector MCP endpoint."""
import os
from pathlib import Path
import subprocess
import sys


def main():
    required = ("INJECTOR_ROOT", "INJECTOR_REGISTRY")
    paths = {name: Path(os.environ.get(name, "")) for name in required}
    if any(not path.is_absolute() or not path.exists() for path in paths.values()):
        sys.exit("Set INJECTOR_ROOT and INJECTOR_REGISTRY to existing absolute paths.")
    root = paths["INJECTOR_ROOT"]
    default_python = root / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    python = os.environ.get("INJECTOR_PYTHON", str(default_python))
    command = [python, str(root / "injector.py"), "sandbox", "mcp", "--registry", str(paths["INJECTOR_REGISTRY"])]
    for name, option in (("INJECTOR_PROJECT", "--project"), ("INJECTOR_SCENARIO", "--scenario"),
                         ("INJECTOR_BASELINE", "--baseline")):
        if setting := os.environ.get(name):
            if not Path(setting).is_absolute():
                sys.exit(f"Set {name} to an absolute path.")
            command.extend([option, setting])
    return subprocess.run(command, cwd=root).returncode


if __name__ == "__main__":
    sys.exit(main())
