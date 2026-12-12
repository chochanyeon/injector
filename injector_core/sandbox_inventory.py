"""Read recorded identities and compare them with the host without changing ownership."""
from concurrent.futures import ThreadPoolExecutor
import socket
import subprocess
import sys

import psutil

from . import runtime
from .registry import RegistryError


def inspect(session_id, manifest, engine=None, *, include_children=True):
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
                resource["composeHealth"] = runtime._container_health(found[0]["State"])
        else:
            resource["pid"] = item["pid"]
            try:
                process = runtime._owned_process(item)
                state = "running" if process and process.status() != psutil.STATUS_ZOMBIE else "missing"
                if state == "running":
                    process_ids.add(process.pid)
                    if include_children:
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


def port_owners(candidates, host, port, transport, engine=None):
    """Yield verified bindings. Candidates are only a filter for the live inspection."""
    wildcard = "::" if ":" in host else "0.0.0.0"

    def matches(bindings):
        return any(number == port and runtime._listener_host(address) in (host, wildcard)
                   for address, number in bindings)

    for manifest, nodes in candidates:
        session_id = manifest["id"]
        compose = set()
        for resource in manifest.get("resources", ()):
            node = resource.get("node")
            if node not in nodes:
                continue
            if resource.get("type") == "compose":
                compose.add(node)
                continue
            if resource.get("type") != "process":
                continue
            process_ids = set()
            try:
                bindings = runtime._owned_listeners({"id": session_id, "resources": [resource]}, transport,
                                                    process_ids=process_ids)
                dual_candidate = ":" not in host and any(number == port and runtime._listener_host(address) == "::"
                                                          for address, number in bindings)
                if matches(bindings) or (dual_candidate and
                        runtime._owns_ipv4_probe_on_ipv6_wildcard(host, port, transport, process_ids)):
                    yield session_id, node, "process"
            except (OSError, RegistryError, psutil.Error, KeyError, TypeError):
                continue
        expected_engine = manifest.get("containerIdentity")
        if compose and expected_engine:
            try:
                if engine is None:
                    engine = runtime._podman_identity()
                if engine != expected_engine:
                    continue
                ids = runtime._containers("io.injector.session=" + session_id)
                for container in runtime._podman_inspect(ids):
                    labels = container["Config"]["Labels"]
                    node = labels.get("io.injector.node")
                    if (node not in compose or labels.get("io.injector.session") != session_id
                            or not container["State"]["Running"]):
                        continue
                    ports = container["NetworkSettings"].get("Ports") or {}
                    bindings = [(binding["HostIp"], int(binding["HostPort"]))
                                for key, values in ports.items() if key.endswith("/" + transport)
                                for binding in values or ()]
                    if matches(bindings):
                        yield session_id, node, "compose"
            except (OSError, RegistryError, KeyError, TypeError, ValueError):
                continue


def probe_health(nodes, resources):
    actual = {resource["node"]: resource for resource in resources}

    def check(item):
        node, info = item
        runner = info["runner"]
        resource = actual.get(node, {})
        ready = info.get("readiness")
        if runner == "intellij":
            result = {"status": "manual", "code": "intellij_manual"}
        elif runner in ("process", "compose") and resource.get("state") != "running":
            result = {"status": "unready", "code": "workload_unavailable"}
        elif not ready:
            result = {"status": "unknown", "code": "readiness_snapshot_missing"}
        elif ready["type"] == "compose" or resource.get("composeHealth") == "unhealthy":
            health = resource.get("composeHealth")
            result = {"status": "ready" if health == "healthy" else "unready",
                      "code": "compose_health", "composeHealth": health}
        elif ready["type"] == "dependencies":
            result = {"status": "ready", "code": "dependencies"}
        else:
            result = runtime._probe(ready, info["endpoints"][ready["endpoint"]])
            result["endpoint"] = ready["endpoint"]
        if ready:
            result["probe"] = ready["type"]
        return node, result

    with ThreadPoolExecutor(max_workers=8) as pool:
        health = dict(pool.map(check, nodes.items()))
    # Plans store nodes in dependency order. Group and alias readiness follows that order.
    for node, info in nodes.items():
        if info.get("readiness", {}).get("type") == "dependencies":
            failed = [dependency for dependency in info["dependencies"] if health[dependency]["status"] != "ready"]
            if failed:
                health[node].update(status="unready", code="dependency_unready", affectedDependencies=failed)
    return health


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
