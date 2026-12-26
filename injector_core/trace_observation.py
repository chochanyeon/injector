"""Collect a scenario's correlated HTTP and Kafka evidence from local Loki."""
from collections import Counter
from contextlib import nullcontext
from http.client import HTTPException
import json
import time
from urllib.parse import urlencode
from uuid import uuid4

from .observation import _endpoint_url, _exchange, _project_fields, _response_check, _scenario_inputs
from .observation_contract import validate_document
from .registry import RegistryError, _parse_json
from .resolution import selected_variant


_MAX_EVENTS = 128
_EVENT_FIELDS = {
    "http_request": ("method", "path", "status"),
    "http_dependency": ("dependency", "method", "path", "status"),
    "kafka_publish": ("topic",),
    "kafka_consume": ("topic",),
}


def _selector(event):
    return event["service"], event["event"], event.get("dependency")


def _events(content, request_id, services, sql_services=(), links=()):
    document = _parse_json(content.decode("utf-8"))
    if document["status"] != "success" or document["data"]["resultType"] != "streams":
        raise ValueError("expected Loki stream data")
    events = []
    correlations = {rule["id"]: (Counter(), Counter()) for rule in links}
    seen = 0
    for stream in document["data"]["result"]:
        service = stream["stream"].get("service")
        for _, raw in stream["values"]:
            seen += 1
            if seen > _MAX_EVENTS:
                raise ValueError("too many correlated log lines")
            if service not in services:
                continue
            line = _parse_json(raw)
            if line.get("requestId") != request_id:
                continue
            details = line.get("details", {})
            kind = details.get("traceKind", line.get("event"))
            if kind in _EVENT_FIELDS:
                event = {"service": service, "event": kind, **{field: details.get(field) for field in _EVENT_FIELDS[kind]}}
                events.append(validate_document(event, "traceEvent"))
                if kind in ("kafka_publish", "kafka_consume"):
                    consumer = kind == "kafka_consume"
                    for rule in links:
                        if event["topic"] != rule["topic"] or service != rule["consumer" if consumer else "publisher"]:
                            continue
                        value = details.get(rule["field"])
                        if type(value) not in (int, str) or not 1 <= len(str(value)) <= 256:
                            raise ValueError("Kafka correlation value unavailable")
                        correlations[rule["id"]][consumer][value] += 1
                if kind == "http_request" and service in sql_services:
                    events.append(validate_document({"service": service, "event": "sql_count",
                                                     "count": details.get("sqlCount")}, "traceEvent"))
                if len(events) > _MAX_EVENTS:
                    raise ValueError("too many correlated events")
    events.sort(key=lambda event: json.dumps(event, sort_keys=True))
    if links:
        return events, correlations
    return events


class TraceObservation:
    def __init__(self, scenario):
        self.scenario = scenario
        self.trace = scenario["trace"]
        self.digest, self.body = _scenario_inputs(scenario)
        self.required = list(self.trace["requiredEvents"])
        self.links = self.trace.get("kafkaLinks", [])
        self.link_mismatches = {}
        for rule in self.links:
            for role, kind in (("publisher", "kafka_publish"), ("consumer", "kafka_consume")):
                selector = {"service": rule[role], "event": kind}
                if selector not in self.required:
                    self.required.append(selector)
        for check in self.trace.get("eventCounts", []):
            match = check["match"]
            if match["event"] == "sql_count" and match not in self.required:
                self.required.append(match)
        self.sql_services = {event["service"] for event in self.required if event["event"] == "sql_count"}

    def _route(self, data, plan):
        nodes = {node["id"]: node for node in data["nodes"]}
        profile = data["profiles"][plan["profile"]]
        from .observation import _selected_http_target

        self.target_node, self.target = _selected_http_target(
            data, plan, self.scenario.get("requestNode"), self.scenario["targetEndpoint"])
        if self.trace["node"] not in plan["order"]:
            raise RegistryError("trace collector must be in the target dependency plan")
        _, collector = selected_variant(nodes, profile, self.trace["node"])
        self.collector = _endpoint_url(collector, self.trace["endpoint"])
        steps = {step["node"]: step for step in plan["steps"] if step["kind"] == "application"}
        self.services = set(steps)
        selectors = self.required + [check["match"] for check in self.trace.get("eventCounts", [])]
        for event in selectors:
            service, _, dependency = _selector(event)
            if service not in steps or dependency is not None and dependency not in steps[service]["dependencies"]:
                raise RegistryError("configured trace event is outside the selected application graph")
        self.check_endpoints = {}
        for check in self.scenario.get("stateChecks", []):
            if check["node"] not in plan["order"]:
                raise RegistryError(f"state check {check['id']} is outside the target dependency plan")
            _, variant = selected_variant(nodes, profile, check["node"])
            self.check_endpoints[check["id"]] = _endpoint_url(variant, check["endpoint"])

    def proxy(self, data, plan):
        self._route(data, plan)
        return nullcontext()

    def _missing(self, events):
        captured = {_selector(event) for event in events}
        return [event for event in self.required if _selector(event) not in captured]

    def _collect(self, request_id, started):
        query = '{app="' + self.trace["app"] + '"} | json | requestId="' + request_id + '"'
        parameters = urlencode({"query": query, "start": started - 5_000_000_000, "limit": _MAX_EVENTS + 1})
        route = self.collector.path.rstrip("/") + "/loki/api/v1/query_range?" + parameters
        deadline = time.monotonic() + self.trace["timeoutSeconds"]
        settling = self.trace.get("settleSeconds", 0.75)
        events, stable_since, reason = [], None, "query-unavailable"
        previous = {}
        self.link_mismatches = {}
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                status, _, content = _exchange(self.collector, "GET", route, timeout=min(2, remaining))
            except (OSError, HTTPException, ValueError):
                status = None
            if status != 200:
                stable_since, reason = None, "query-unavailable"
            else:
                try:
                    parsed = _events(content, request_id, self.services, self.sql_services, self.links)
                    current, correlations = parsed if self.links else (parsed, {})
                except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                    stable_since, reason = None, "invalid-events"
                else:
                    now = time.monotonic()
                    if current != events or correlations != previous or stable_since is None:
                        stable_since = now
                    previous = correlations
                    events = current
                    if self._missing(events) or any(not published or not consumed
                                                    for published, consumed in correlations.values()):
                        reason = "missing-events"
                    elif now - stable_since >= settling:
                        for identifier, (published, consumed) in correlations.items():
                            self.link_mismatches[identifier] = sum(
                                published[key] != 1 or consumed[key] != 1
                                for key in published.keys() | consumed.keys())
                        return events, None
                    else:
                        reason = "unstable-events"
            time.sleep(min(0.25, max(0, deadline - time.monotonic())))
        return events, reason

    def _event_checks(self, events, reason):
        for rule in self.links:
            evidence = {"id": rule["id"], "when": "trace", "expected": {"count": 0}}
            differences = self.link_mismatches.get(rule["id"]) if not reason else None
            if differences is None:
                yield {**evidence, "verdict": "INCONCLUSIVE", "reason": "trace-incomplete"}
                continue
            yield {**evidence, "actual": {"count": differences}, "verdict": "FAIL" if differences else "PASS"}
        counts = Counter()
        for event in events:
            counts[_selector(event)] += event.get("count", 1)
        for check in self.trace.get("eventCounts", []):
            evidence = {"id": check["id"], "when": "trace", "expected": {"count": check["count"]}}
            if reason:
                yield {**evidence, "verdict": "INCONCLUSIVE", "reason": "trace-incomplete"}
            else:
                count = counts[_selector(check["match"])]
                yield {**evidence, "actual": {"count": count}, "verdict": "PASS" if count == check["count"] else "FAIL"}

    def _state_checks(self, phase):
        for check in self.scenario.get("stateChecks", []):
            if check["when"] != phase:
                continue
            endpoint = self.check_endpoints[check["id"]]
            timeout = check.get("timeoutSeconds")
            remaining = timeout or 3
            deadline = time.monotonic() + remaining
            while remaining > 0:
                try:
                    status, _, content = _exchange(endpoint, "GET", check["path"], timeout=min(3, remaining))
                except (OSError, HTTPException, ValueError):
                    status, content = None, b""
                evidence = _response_check(check["id"], phase, check["expect"], status, content)
                if not timeout or evidence["verdict"] == "PASS":
                    break
                time.sleep(min(0.25, max(0, deadline - time.monotonic())))
                remaining = deadline - time.monotonic()
            yield evidence

    def _recording(self, plan, target, events, reason, checks):
        result = {"schemaVersion": 2, "scenario": self.scenario["name"], "scenarioDigest": self.digest,
                  "profile": plan["profile"], "targetNode": self.target_node,
                  "variants": {step["node"]: step["variant"] for step in plan["steps"]},
                  "coverage": "incomplete" if reason else "observed", "target": target,
                  "events": events, "missingEvents": self._missing(events)}
        if checks:
            result["checks"] = checks
        if reason:
            result["reason"] = reason
        return validate_document(result, "observation")

    def capture(self, plan):
        checks = list(self._state_checks("before"))
        if any(check["verdict"] != "PASS" for check in checks):
            return self._recording(plan, None, [], "initial-check-not-met", checks)
        request_id = uuid4().hex
        headers = [("X-Request-Id", request_id)]
        if self.body is not None:
            headers.append(("Content-Type", "application/json"))
        request = self.scenario["request"]
        started = time.time_ns()
        try:
            status, returned, content = _exchange(self.target, request["method"], request["path"], self.body, headers)
        except (OSError, HTTPException, ValueError) as error:
            raise RegistryError("could not complete the HTTP scenario against the trace target") from error
        echoed = [value for name, value in returned if name.lower() == "x-request-id"]
        events, reason = (self._collect(request_id, started) if echoed == [request_id]
                          else ([], "request-id-mismatch"))
        checks.extend(self._event_checks(events, reason))
        expected = self.scenario.get("expect")
        pointers = set(self.scenario.get("targetFields", []))
        if expected is not None:
            checks.append(_response_check("response", "response", expected, status, content))
            pointers.update(expected.get("fields", {}))
        try:
            fields = _project_fields(content, sorted(pointers))
        except (ValueError, RecursionError):
            fields, reason = {}, "invalid-target-fields"
        checks.extend(self._state_checks("after"))
        if not reason and any(check["verdict"] == "INCONCLUSIVE" for check in checks):
            reason = "state-check-unavailable"
        return self._recording(plan, {"status": status, "fields": fields}, events, reason, checks)
