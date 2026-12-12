"""Apply a temporary Toxiproxy fault to one approved local test fixture."""
from contextlib import contextmanager
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import math
import re

from injector_core.runtime import _lock


def validate_fault(fault):
    if not isinstance(fault, dict):
        raise ValueError("A resilience check requires a fault object")
    port, proxy, delay = fault.get("controlPort"), fault.get("proxy"), fault.get("milliseconds")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("fault.controlPort must be a local TCP port")
    if not isinstance(proxy, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,80}", proxy):
        raise ValueError("fault.proxy must name a configured test proxy")
    if fault.get("type") not in ("latency", "timeout") or type(delay) is not int or not 1 <= delay <= 60000:
        raise ValueError("fault requires latency or timeout between 1 and 60000 milliseconds")
    if fault.get("stream", "downstream") not in ("downstream", "upstream"):
        raise ValueError("fault.stream must be downstream or upstream")


def _request(port, method, endpoint, expected, body=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        payload = json.dumps(body).encode() if body is not None else None
        connection.request(method, endpoint, payload, {"Content-Type": "application/json"})
        reply = connection.getresponse()
        if reply.status not in expected:
            raise ValueError(f"Toxiproxy {method} returned HTTP {reply.status}")
        if method == "GET":
            body = reply.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise ValueError("Toxiproxy metrics response is too large")
            return body.decode("utf-8")
    except (OSError, HTTPException) as error:
        raise ValueError(f"Toxiproxy {method} failed on loopback port {port}: {error}") from error
    finally:
        connection.close()


def _received_bytes(port, proxy, direction):
    metrics = _request(port, "GET", "/metrics", (200,))
    samples = re.findall(r'^toxiproxy_proxy_received_bytes_total\{([^\n]+)\}\s+(\S+)', metrics, re.M)
    received = sum(float(value) for labels, value in samples
                   if f'proxy="{proxy}"' in labels.split(",") and f'direction="{direction}"' in labels.split(","))
    if not math.isfinite(received) or received < 0:
        raise ValueError("Invalid Toxiproxy byte counter")
    return received


@contextmanager
def apply_fault(fault, run, evidence):
    proxy, port, kind = fault["proxy"], fault["controlPort"], fault["type"]
    name = f"injector-{run.name}"
    endpoint = f"/proxies/{proxy}/toxics"
    toxic = {"name": name, "stream": fault.get("stream", "downstream"), "type": kind,
             "toxicity": 1.0, "attributes": {kind: fault["milliseconds"]}}
    identity = hashlib.sha256(f"{port}:{proxy}".encode()).hexdigest()
    lock = run.parent / ".faults" / identity
    lock.mkdir(parents=True, exist_ok=True)
    record = {**fault, "name": name}
    (evidence / "fault.json").write_text(json.dumps(record), encoding="utf-8")
    with _lock(lock):
        try:
            _request(port, "POST", endpoint, (200, 201), toxic)
            direction = toxic["stream"]
            traffic = {"proxy": proxy, "direction": direction, "before": _received_bytes(port, proxy, direction)}
            yield traffic
            traffic["after"] = _received_bytes(port, proxy, direction)
        finally:
            _request(port, "DELETE", f"{endpoint}/{name}", (204, 404))
