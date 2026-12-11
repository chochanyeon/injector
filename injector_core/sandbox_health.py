"""Read-only host diagnostics that work without an application registry."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from . import runtime
from .registry import RegistryError, SCHEMA_PATHS
from .sandbox_inventory import port_listeners


def _java_version(tool):
    try:
        result = subprocess.run([tool, "-version"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = re.search(r'\b(?:version\s+"|javac\s+)(?:1\.)?(\d+)', result.stdout + result.stderr)
    return int(version[1]) if result.returncode == 0 and version else None


def host_report(*, java_min=None, ports=(), fixtures=(), project=None):
    if java_min is not None and java_min < 1:
        raise RegistryError("use a positive Java major version")
    checks = []
    for tool in ("java", "javac"):
        home = os.environ.get("JAVA_HOME")
        path = str(Path(home) / "bin" / (tool + (".exe" if os.name == "nt" else ""))) if home else shutil.which(tool)
        major = _java_version(path) if path else None
        ready = major is not None and (java_min is None or major >= java_min)
        checks.append({"code": tool + "_toolchain", "status": "ready" if ready else "blocked" if java_min else "warning",
                       "executable": path, "source": "JAVA_HOME" if home else "PATH", "major": major, "requiredMajor": java_min})

    podman = shutil.which("podman")
    if podman:
        try:
            backend = runtime._podman(["info", "--format", "{{.Host.OS}}"], timeout=8).strip()
            checks.append({"code": "podman_backend", "status": "ready" if backend == "linux" else "warning", "hostOS": backend})
        except RegistryError as error:
            checks.append({"code": "podman_backend", "status": "warning", "message": str(error)})
        try:
            version = runtime._podman(["compose", "version"], timeout=8).strip()
            checks.append({"code": "compose_provider", "status": "ready", "version": version})
        except RegistryError as error:
            checks.append({"code": "compose_provider", "status": "warning", "message": str(error)})
    else:
        checks.append({"code": "podman_backend", "status": "warning", "message": "Podman is unavailable on PATH"})

    root = Path(project).resolve() if project else Path.cwd()
    for fixture in fixtures:
        path = (root / fixture).resolve()
        readable = path.exists() and os.access(path, os.R_OK)
        checks.append({"code": "fixture_path", "status": "ready" if readable else "blocked", "path": str(path)})

    claims = set()
    for entry in ports:
        protocol, separator, number = entry.partition(":")
        if not separator:
            protocol, number = "tcp", protocol
        if protocol not in ("tcp", "udp") or not re.fullmatch(r"[0-9]{1,5}", number) or not 1 <= int(number) <= 65535:
            raise RegistryError("use --port PORT or --port tcp:PORT/udp:PORT")
        claims.add((protocol, int(number)))
    listeners, available = port_listeners(claims, set())
    for protocol, port in sorted(claims):
        matching = [{key: listener[key] for key in ("address", "pid")} for listener in listeners
                    if (listener["protocol"], listener["port"]) == (protocol, port)]
        probe = runtime._sandbox_udp_occupied if protocol == "udp" else runtime._occupied
        occupied = bool(matching) or any(probe({"host": host, "port": port}) for host in ("127.0.0.1", "::1"))
        checks.append({"code": "host_port", "status": "blocked" if occupied else "ready" if available else "warning",
                       "protocol": protocol, "port": port, "listeners": matching, "inspectionAvailable": available})

    return {"status": "blocked" if any(row["status"] == "blocked" for row in checks) else "ready",
            "python": sys.version.split()[0], "supportedRegistryVersions": sorted(SCHEMA_PATHS), "checks": checks}
