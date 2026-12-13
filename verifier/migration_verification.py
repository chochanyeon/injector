"""Provision and retire a PostgreSQL database for one migration check."""
from contextlib import contextmanager
import json
import os
import re
import time
from uuid import uuid4

from injector_core.registry import RegistryError
from injector_core.runtime import _podman, _podman_identity, _podman_inspect


PHASES = ("baseline", "upgrade", "baseline-client", "candidate-client")
IMAGE = "docker.io/library/postgres:17.6"
LABEL = "io.injector.migration"


def _verify_volume(name, token):
    detail = json.loads(_podman(["volume", "inspect", name], timeout=10))[0]
    if detail["Name"] != name or (detail["Labels"] or {}).get(LABEL) != token:
        raise RegistryError("Migration volume ownership could not be verified")


@contextmanager
def disposable_database(cancel, record):
    engine = _podman_identity()
    token = uuid4().hex
    name = f"injector-migration-{token}"
    password = uuid4().hex
    container = None
    volume = _podman(["volume", "create", "--label", f"{LABEL}={token}", name], timeout=30)
    state = {"owner": token, "volume": name, "cleanup": "pending"}
    try:
        record(state)
        if volume != name:
            raise RegistryError("Podman returned an unexpected migration volume name")
        _verify_volume(name, token)
        cancel()
        identifier = _podman(["create", "--name", name, "--label", f"{LABEL}={token}",
                             "--env", "POSTGRES_DB=verifier", "--env", "POSTGRES_USER=verifier",
                             "--env", "POSTGRES_PASSWORD", "--publish", "127.0.0.1::5432",
                             "--volume", f"{name}:/var/lib/postgresql/data", IMAGE],
                            env={**os.environ, "POSTGRES_PASSWORD": password}, timeout=120)
        if not re.fullmatch(r"[0-9a-f]{64}", identifier):
            raise RegistryError("Podman did not return a migration container ID")
        container = identifier
        state["container"] = container
        record(state)
        cancel()
        _podman(["start", container], timeout=30)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            cancel()
            try:
                _podman(["exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "verifier", "-d", "verifier"],
                        timeout=5)
            except RegistryError:
                time.sleep(0.25)
            else:
                break
        else:
            raise RegistryError("The disposable migration database did not become ready")
        host, _, port = _podman(["port", container, "5432/tcp"], timeout=5).rpartition(":")
        if host != "127.0.0.1" or not port.isdecimal() or not 1 <= int(port) <= 65535:
            raise RegistryError("Expected a loopback PostgreSQL port for the migration database")
        yield {**os.environ, "VERIFIER_DATABASE_URL": f"jdbc:postgresql://{host}:{port}/verifier",
               "VERIFIER_DATABASE_USER": "verifier", "VERIFIER_DATABASE_PASSWORD": password}
    finally:
        if _podman_identity() != engine:
            raise RegistryError("Podman connection changed before migration cleanup")
        try:
            if container:
                inspected = next(_podman_inspect([container]))
                if inspected["Id"] != container or (inspected["Config"]["Labels"] or {}).get(LABEL) != token:
                    raise RegistryError("Migration container ownership could not be verified")
                _podman(["rm", "--force", container], timeout=30)
        finally:
            _verify_volume(name, token)
            _podman(["volume", "rm", name], timeout=30)
        record({**state, "cleanup": "removed"})


def migration_state(document):
    version, rows, checks = (document.get(key) for key in ("version", "rows", "invariants"))
    if (set(document) != {"version", "rows", "invariants"} or not isinstance(version, str) or not version
            or not isinstance(rows, dict) or not rows or not all(type(value) is int and value >= 0 for value in rows.values())
            or not isinstance(checks, dict) or not checks or not all(type(value) is bool for value in checks.values())):
        raise ValueError("Expected schema version, row counts and invariant verdicts")
    return document
