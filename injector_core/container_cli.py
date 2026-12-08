"""Select the container CLI and keep Podman Compose on its native connection."""

import os


def selected_engine():
    engine = os.environ.get("INJECTOR_CONTAINER_ENGINE", "docker").strip().lower()
    if engine not in ("docker", "podman"):
        raise ValueError("INJECTOR_CONTAINER_ENGINE must be docker or podman")
    return engine


def compose_environment(engine, env=None):
    if engine == "docker":
        return env
    environment = dict(os.environ if env is None else env)
    # Podman compose respects an inherited DOCKER_HOST before deriving its own socket.
    for key in ("DOCKER_HOST", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH", "DOCKER_API_VERSION"):
        environment.pop(key, None)
    environment["DOCKER_CONTEXT"] = ""
    return environment
