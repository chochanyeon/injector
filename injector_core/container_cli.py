"""Keep Compose providers on the Podman connection."""

import os
from pathlib import Path
import sys


def compose_environment(env=None):
    environment = dict(os.environ if env is None else env)
    script = "podman-compose.exe" if os.name == "nt" else "podman-compose"
    installed = Path(sys.executable).with_name(script)
    environment["PODMAN_COMPOSE_PROVIDER"] = str(installed) if installed.is_file() else "podman-compose"
    environment["PODMAN_COMPOSE_WARNING_LOGS"] = "false"
    # Podman compose respects an inherited DOCKER_HOST before deriving its own socket.
    for key in ("DOCKER_HOST", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH", "DOCKER_API_VERSION"):
        environment.pop(key, None)
    environment["DOCKER_CONTEXT"] = ""
    return environment
