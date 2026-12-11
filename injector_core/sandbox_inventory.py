"""Read recorded identities and compare them with the host without changing ownership."""
import socket
import subprocess
import sys

import psutil

from . import runtime
from .registry import RegistryError


def inspect(session_id, manifest, engine=None):
    manifest = manifest or {}
    recorded = manifest.get("resources", [])
    expected = {item["node"] for item in recorded if item["type"] == "compose"}
    containers, resources, issues = {}, [], []
    engine = engine or manifest.get("containerIdentity")
    if engine or expected:
        try:
            if not engine or runtime._podman_identity() != engine:
                issues.append({"code": "engine_changed"})
            else:
                ids = runtime._containers("io.injector.session=" + session_id)
                for container in runtime._podman_inspect(ids):
                    node = container["Config"]["Labels"].get("io.injector.node")
                    containers.setdefault(node, []).append(container)
                    if node not in expected:
                        issues.append({"code": "untracked_container", "node": node, "container": container["Id"]})
        except (OSError, RegistryError) as error:
            issues.append({"code": "engine_unavailable", "message": str(error)})
    process_ids = set()
    for item in recorded:
        node, kind = item["node"], item["type"]
        resource = {"node": node, "type": kind}
        if kind == "compose":
            found = containers.get(node, [])
            resource["containers"] = [container["Id"] for container in found]
            if any(issue["code"] in ("engine_changed", "engine_unavailable") for issue in issues):
                state = "unknown"
            elif len(found) > 1:
                state = "duplicate"
            elif not found:
                state = "missing"
            else:
                state = "running" if found[0]["State"]["Running"] else "exited"
        else:
            resource["pid"] = item["pid"]
            try:
                process = runtime._owned_process(item)
                state = "running" if process and process.status() != psutil.STATUS_ZOMBIE else "missing"
                if state == "running":
                    process_ids.add(process.pid)
                    process_ids.update(child.pid for child in process.children(recursive=True))
            except psutil.Error:
                state = "unknown"
            except RegistryError:
                state = "identity_changed"
        resource["state"] = state
        resources.append(resource)
        if state != "running":
            issues.append({"code": f"{kind}_{state}", "node": node})
    return resources, issues, process_ids


def port_listeners(claims, process_ids):
    """Report host listeners and expose permission limits on process attribution."""
    if not claims:
        return [], True
    if sys.platform == "darwin":
        return _lsof_listeners(claims, process_ids)
    try:
        connections = psutil.net_connections(kind="inet")
    except (psutil.Error, OSError, RuntimeError):
        return [], False
    result = []
    for connection in connections:
        if not connection.laddr:
            continue
        protocol = "udp" if connection.type == socket.SOCK_DGRAM else "tcp"
        if (protocol, connection.laddr.port) not in claims or (protocol == "tcp" and connection.status != psutil.CONN_LISTEN):
            continue
        result.append({"protocol": protocol, "port": connection.laddr.port, "address": connection.laddr.ip,
                       "pid": connection.pid, "ownedProcess": connection.pid in process_ids})
    return result, True


def _lsof_listeners(claims, process_ids):
    listeners = []
    for protocol, port in sorted(claims):
        selector = [f"-i{protocol.upper()}:{port}", "-Fpn"]
        if protocol == "tcp":
            selector.extend(["-sTCP:LISTEN", "-a"])
        try:
            result = subprocess.run(["lsof", "-nP", *selector], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return listeners, False
        if result.returncode not in (0, 1):
            return listeners, False
        pid = None
        for line in result.stdout.splitlines():
            if line.startswith("p") and line[1:].isdigit():
                pid = int(line[1:])
            elif pid is not None and line.startswith("n"):
                listeners.append({"protocol": protocol, "port": port, "address": line[1:],
                                  "pid": pid, "ownedProcess": pid in process_ids})
    return listeners, True
