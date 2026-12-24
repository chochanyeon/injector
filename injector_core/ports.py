"""Compare declared host claims and Compose port mappings."""
from ipaddress import ip_address
import re
import socket


def _normalize(host):
    host = host.strip("[]").rstrip(".").lower()
    try:
        address = ip_address(host)
    except ValueError:
        return host
    return str(getattr(address, "ipv4_mapped", None) or address)


def host_addresses(host, *, resolve=True):
    host = _normalize(host)
    if host == "*":
        return {host}
    if host == "localhost":
        return {"127.0.0.1", "::1"}
    if resolve:
        try:
            ip_address(host)
        except ValueError:
            try:
                return {_normalize(item[4][0]) for item in socket.getaddrinfo(host, None)}
            except socket.gaierror:
                pass
    return {host}


def overlaps(left, right):
    if left & right or left & {"*", "::"} or right & {"*", "::"}:
        return True
    return ("0.0.0.0" in left and any(":" not in host for host in right)
            or "0.0.0.0" in right and any(":" not in host for host in left))


def duplicate_claim(nodes, *, resolve=True):
    claims = {}
    addresses = {}

    def resolved(hosts):
        result = set()
        for host in hosts:
            if host not in addresses:
                addresses[host] = host_addresses(host, resolve=resolve)
            result.update(addresses[host])
        return result

    for node, variant in nodes:
        kind = variant["execution"]["type"]
        if kind not in ("process", "compose", "intellij"):
            continue
        for endpoint in variant["endpoints"].values():
            address = endpoint["addresses"].get("host")
            if not address:
                continue
            hosts = {address["host"]}
            if kind in ("process", "intellij"):
                hosts.add(endpoint["bind"]["host"])
            key = (address["port"], endpoint["protocol"] == "udp")
            owners = claims.setdefault(key, [])
            for owner, other_hosts in owners:
                if owner != node and overlaps(resolved(hosts), resolved(other_hosts)):
                    return node, owner, address["port"]
            owners.append((node, hosts))
    return None


def _range(value):
    match = re.fullmatch(r"([0-9]{1,5})(?:-([0-9]{1,5}))?", str(value))
    if match:
        first, last = int(match[1]), int(match[2] or match[1])
        if 1 <= first <= last <= 65535:
            return first, last
    return None


def published_targets(service, address, protocol):
    expected = address["port"]
    for port in service.get("ports", []):
        if isinstance(port, dict):
            published, target = port.get("published"), port.get("target")
            transport, host = port.get("protocol", "tcp"), port.get("host_ip")
        else:
            mapping, _, transport = str(port).partition("/")
            pieces = mapping.rsplit(":", 2)
            if len(pieces) < 2:
                continue
            published, target = pieces[-2:]
            host = pieces[0] if len(pieces) == 3 else None
            transport = transport or "tcp"
        if transport != protocol:
            continue
        if host and not overlaps(host_addresses(host), host_addresses(address["host"])):
            continue
        host_range, container_range = _range(published), _range(target)
        if not host_range or not container_range:
            continue
        first, last = host_range
        target_first, target_last = container_range
        if first <= expected <= last and last - first == target_last - target_first:
            yield target_first + expected - first


def publishes_host_port(service, address, bind, protocol):
    return bind["port"] in published_targets(service, address, protocol)
