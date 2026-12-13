"""Exercise a reviewed one-unit inventory operation under concurrent load."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from http.client import HTTPException
import json
from threading import Barrier, BrokenBarrierError
import time
from uuid import uuid4

from injector_core.observation import _endpoint_url, _exchange, _MAX_BODY
from injector_core.observation_contract import validate_document
from injector_core.registry import RegistryError
from injector_core.resolution import selected_variant
from injector_core.trace_observation import _check


def validate_workload(workload):
    validate_document(workload, "inventoryWorkload")
    if workload["request"]["method"] != "POST" or workload["parallelism"] > workload["operations"]:
        raise ValueError("Use a POST operation and at most one worker per operation")
    state = workload["state"]
    if len({state[key] for key in ("stock", "events", "uniqueEvents")}) != 3:
        raise ValueError("Use distinct state fields for stock, events and unique events")
    if "json" in workload["request"] and len(json.dumps(workload["request"]["json"]).encode()) > _MAX_BODY:
        raise ValueError("The inventory request is too large")


def expected_state(workload, accepted):
    state = workload["state"]
    return {"status": 200, "fields": {state["stock"]: state["initialStock"] - accepted,
                                     state["events"]: accepted, state["uniqueEvents"]: accepted}}


def outcomes(workload, history):
    accepted = sum(operation["status"] == workload["acceptedStatus"] for operation in history)
    rejected = sum(operation["status"] == workload["rejectedStatus"] for operation in history)
    return {"accepted": accepted, "rejected": rejected, "unknown": len(history) - accepted - rejected}


class InventoryObservation:
    def __init__(self, workload, timeout, cancel):
        self.workload = workload
        self.timeout = timeout
        self.cancel = cancel

    def proxy(self, data, plan):
        target = plan["targets"][0]
        _, variant = selected_variant({node["id"]: node for node in data["nodes"]}, data["profiles"][plan["profile"]], target)
        if variant["execution"]["type"] not in ("process", "compose"):
            raise RegistryError("The inventory target must launch automatically")
        self.endpoint = _endpoint_url(variant, self.workload["endpoint"])
        return nullcontext()

    def _state(self, phase, accepted, timeout):
        expected = expected_state(self.workload, accepted)
        try:
            status, _, body = _exchange(self.endpoint, "GET", self.workload["state"]["path"], timeout=timeout)
        except (OSError, HTTPException, ValueError):
            status, body = None, b""
        return _check("inventory-" + phase, phase, expected, status, body)

    def capture(self, plan):
        origin = time.monotonic_ns()
        deadline = time.monotonic() + self.timeout
        self.cancel()
        initial = self._state("before", 0, min(self.timeout, 8))
        result = {"verdict": "inconclusive", "initial": initial, "history": []}
        if initial["verdict"] != "PASS":
            return {**result, "reason": "Initial inventory and event counts were not established"}

        workload = self.workload
        request = workload["request"]
        body = json.dumps(request["json"]).encode() if "json" in request else None
        start = Barrier(workload["parallelism"], timeout=min(8, self.timeout))

        def order(number):
            self.cancel()
            status = None
            if number < workload["parallelism"]:
                try:
                    start.wait()
                except BrokenBarrierError:
                    return {"operation": number, "status": None, "reason": "start barrier unavailable"}
            started = time.monotonic_ns() - origin
            remaining = deadline - time.monotonic()
            if remaining > 0:
                headers = [("X-Request-Id", uuid4().hex)]
                if body is not None:
                    headers.append(("Content-Type", "application/json"))
                try:
                    status, _, _ = _exchange(self.endpoint, "POST", request["path"], body, headers,
                                              timeout=min(8, remaining))
                except (OSError, HTTPException, ValueError):
                    pass
            return {"operation": number, "startedNs": started, "finishedNs": time.monotonic_ns() - origin, "status": status}

        with ThreadPoolExecutor(workload["parallelism"]) as pool:
            history = list(pool.map(order, range(workload["operations"])))
        totals = outcomes(workload, history)
        result.update(history=history, outcomes=totals)
        if totals["unknown"]:
            return {**result, "reason": "Some order outcomes could not be confirmed"}

        accepted = totals["accepted"]
        expected = min(workload["operations"], workload["state"]["initialStock"])
        settle = min(deadline, time.monotonic() + workload["state"]["settleSeconds"])
        while (remaining := settle - time.monotonic()) > 0:
            self.cancel()
            final = self._state("after", accepted, min(remaining, 2))
            result["final"] = final
            if final["verdict"] == "PASS":
                break
            time.sleep(min(0.1, max(0, settle - time.monotonic())))
        if accepted != expected:
            return {**result, "verdict": "failed", "reason": "Successful orders did not match available inventory"}
        final = result.get("final", {})
        if final.get("verdict") == "PASS":
            return {**result, "verdict": "passed"}
        if "fields" in final.get("actual", {}) and final["actual"]["fields"].keys() == final["expected"]["fields"].keys():
            return {**result, "verdict": "failed", "reason": "Stock or event counts did not match successful orders"}
        return {**result, "reason": "Final inventory or event evidence was unavailable"}
