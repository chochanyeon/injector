from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from threading import Barrier, Lock
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from injector_core.observation_contract import read_document, validate_document
from injector_core.registry import RegistryError
from injector_core.runtime import select_plan
from injector_core.trace_observation import TraceObservation
from test_http_observation import artifact
from verifier.compare_observations import compare_observations


DEMO = Path(__file__).resolve().parents[1] / "examples" / "demo" / "monorepo"


class TraceObservationTests(unittest.TestCase):
    def test_concurrent_recordings_attribute_each_outbound_call_to_its_request(self):
        scenario = read_document(DEMO / "scenarios" / "checkout-trace.json", "scenario")
        data, plan = select_plan(DEMO, "storefront", "mock")
        scenario["trace"].update(requiredEvents=[{"service": "storefront", "event": "http_request"}],
                                 timeoutSeconds=3, settleSeconds=1, eventCounts=[
            {"id": "query-budget", "match": {"service": "storefront", "event": "sql_count"}, "count": 1},
            {"id": "outbound-budget", "match": {"service": "storefront", "event": "http_dependency",
                                                "dependency": "orders"}, "count": 1},
        ])
        validate_document(scenario, "scenario")
        observations = [TraceObservation(scenario), TraceObservation(scenario)]
        for observation in observations:
            observation._route(data, plan)
        arrived, lock, lines = Barrier(2), Lock(), []
        requests = []

        def exchange(endpoint, method, path, body=None, headers=(), **kwargs):
            if method == "POST":
                request_id = dict(headers)["X-Request-Id"]
                with lock:
                    requests.append(request_id)
                    call_count = len(requests)
                statements = []
                with closing(sqlite3.connect(":memory:")) as database:
                    database.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, value TEXT)")
                    database.executemany("INSERT INTO items VALUES (?, 'private-sql-value')", ((i,) for i in range(100)))
                    database.set_trace_callback(statements.append)
                    if call_count == 1:
                        rows = database.execute("SELECT value FROM items ORDER BY id").fetchall()
                    else:
                        rows = [database.execute("SELECT value FROM items WHERE id = ?", (i,)).fetchone()
                                for i in range(100)]
                    self.assertEqual(rows, [("private-sql-value",)] * 100)
                with lock:
                    lines.extend([{"requestId": request_id, "event": "http_request",
                                   "details": {"method": "POST", "path": "/checkout", "status": 201,
                                               "sqlCount": len(statements), "sql": statements[0]}},
                                  *[{"requestId": request_id, "event": "http_dependency",
                                     "details": {"dependency": "orders", "method": "POST", "path": "/orders",
                                                 "status": 201}}] * call_count])
                arrived.wait(timeout=2)
                return 201, list(headers), b'{"id":"demo","totalCents":1998}'
            # Deliberately return both requests even though the recorder sent a request-ID query.
            return 200, [], json.dumps({"status": "success", "data": {"resultType": "streams", "result": [
                {"stream": {"service": "storefront"}, "values": [["1", json.dumps(line)] for line in lines]}]}}).encode()

        with patch("injector_core.trace_observation._exchange", side_effect=exchange), ThreadPoolExecutor(2) as pool:
            recordings = list(pool.map(lambda observation: observation.capture(plan), observations))
        self.assertEqual([record["coverage"] for record in recordings], ["observed", "observed"])
        self.assertEqual(sorted(sum(event["event"] == "http_dependency" for event in record["events"])
                                for record in recordings), [1, 2])
        baseline, candidate = sorted(recordings, key=lambda record: record["checks"][0]["actual"]["count"])
        self.assertEqual(baseline["target"], candidate["target"])
        self.assertEqual([check["actual"]["count"] for check in candidate["checks"]], [100, 2])
        self.assertEqual(compare_observations(baseline, baseline)["verdict"], "PASS")
        self.assertEqual(compare_observations(baseline, candidate)["verdict"], "FAIL")
        self.assertNotIn("private-sql-value", json.dumps(recordings))
        self.assertTrue(all(request_id not in json.dumps(recordings) for request_id in requests))
        checks = list(observations[0]._event_checks([], "query-unavailable"))
        self.assertEqual([check["verdict"] for check in checks], ["INCONCLUSIVE", "INCONCLUSIVE"])
        self.assertIn({"service": "storefront", "event": "sql_count"}, observations[0]._missing([]))

    def test_independent_request_ids_and_event_order_do_not_change_the_verdict(self):
        scenario = read_document(DEMO / "scenarios" / "checkout-trace.json", "scenario")
        scenario["trace"]["settleSeconds"] = 1
        contract = read_document(DEMO / "scenarios" / "checkout-evidence.json", "scenario")
        scenario["trace"]["kafkaLinks"] = contract["trace"]["kafkaLinks"]
        validate_document(scenario, "scenario")
        data, plan = select_plan(DEMO, "storefront", "mock")

        def capture(*, reverse=False, omit_consumer=False, mismatch=False, duplicate=False, omit_key=False,
                    topic="shop.orders"):
            observation = TraceObservation(scenario)
            observation._route(data, plan)
            request_id = None
            now = 0

            def exchange(endpoint, method, path, body=None, headers=(), **kwargs):
                nonlocal request_id
                if method == "POST":
                    request_id = dict(headers)["X-Request-Id"]
                    return 201, [("X-Request-Id", request_id)], b'{"id":"trace-order","totalCents":1998}'
                query = parse_qs(urlsplit(path).query)["query"][0]
                self.assertIn(f'requestId="{request_id}"', query)
                streams = []
                required = scenario["trace"]["requiredEvents"]
                for expected in reversed(required) if reverse else required:
                    service, event = expected["service"], expected["event"]
                    if omit_consumer and event == "kafka_consume":
                        continue
                    details = ({"method": "GET", "path": "/sample", "status": 200}
                               if event.startswith("http_") else {"topic": topic})
                    if "dependency" in expected:
                        details["dependency"] = expected["dependency"]
                    if event.startswith("kafka_") and not omit_key:
                        details["orderId"] = "wrong-id" if mismatch and event == "kafka_consume" else request_id
                    details["privateField"] = "must stay out of the recording"
                    line = {"event": event, "requestId": request_id, "details": details}
                    streams.append({"stream": {"service": service}, "values": [
                        ["123", json.dumps(line)], ["124", json.dumps({**line, "requestId": "other-request"})]]})
                    if duplicate and event == "kafka_consume":
                        streams[-1]["values"].append(["125", json.dumps(line)])
                return 200, [], json.dumps({"status": "success",
                                            "data": {"resultType": "streams", "result": streams}}).encode()

            def sleep(seconds):
                nonlocal now
                now += seconds

            with patch("injector_core.trace_observation._exchange", side_effect=exchange), \
                    patch("injector_core.trace_observation.time.monotonic", side_effect=lambda: now), \
                    patch("injector_core.trace_observation.time.sleep", side_effect=sleep):
                recording = observation.capture(plan)
            self.assertNotIn(request_id, json.dumps(recording))
            self.assertNotIn("privateField", json.dumps(recording))
            return recording, request_id

        before, before_id = capture()
        after, after_id = capture(reverse=True)
        self.assertNotEqual(before_id, after_id)
        self.assertEqual(len(before["events"]), len(scenario["trace"]["requiredEvents"]))
        self.assertEqual(compare_observations(before, after)["verdict"], "PASS")
        for options, count in (({"mismatch": True}, 2), ({"duplicate": True}, 1)):
            failed, _ = capture(**options)
            self.assertEqual(failed["checks"][0]["actual"], {"count": count})
            self.assertEqual(compare_observations(failed, failed)["verdict"], "FAIL")
            self.assertEqual(compare_observations(failed, before, prove_fix="order-delivery")["verdict"], "PASS")
            self.assertNotIn("wrong-id", json.dumps(failed))
        unlinked, _ = capture(omit_key=True)
        self.assertEqual(compare_observations(unlinked, unlinked)["verdict"], "INCONCLUSIVE")
        unrelated, _ = capture(topic="other.orders")
        self.assertEqual(compare_observations(unrelated, unrelated)["verdict"], "INCONCLUSIVE")
        repeated = json.loads(json.dumps(scenario))
        repeated["trace"]["kafkaLinks"].append(dict(repeated["trace"]["kafkaLinks"][0]))
        with self.assertRaisesRegex(RegistryError, "unique"):
            validate_document(repeated, "scenario")

        after["events"].append(after["events"][0])
        self.assertEqual(compare_observations(before, after)["verdict"], "FAIL")
        missing, _ = capture(omit_consumer=True)
        self.assertEqual(missing["missingEvents"], [{"service": "notifications", "event": "kafka_consume"}])
        self.assertEqual(compare_observations(before, missing)["verdict"], "INCONCLUSIVE")
        self.assertEqual(compare_observations(artifact(), before)["verdict"], "INCONCLUSIVE")

    def test_checkout_checks_initial_state_and_asserts_persisted_effects(self):
        scenario = read_document(DEMO / "scenarios" / "checkout-evidence.json", "scenario")
        data, plan = select_plan(DEMO, "storefront", "mock")
        observation = TraceObservation(scenario)
        observation._route(data, plan)

        def capture(initial_stock=10, final_stock=8, *, delivery_unavailable=False, extra_publish=False, trace_reason=None):
            observation.link_mismatches = {"order-delivery": 0}
            checkout_sent = False
            delivery_reads = 0
            now = 0

            def exchange(endpoint, method, path, body=None, headers=(), **kwargs):
                nonlocal checkout_sent, delivery_reads
                if method == "POST":
                    checkout_sent = True
                    return 201, list(headers), b'{"id":"trace-order","totalCents":1998}'
                if path.startswith("/stock/"):
                    return 200, [], json.dumps({"available": final_stock if checkout_sent else initial_stock}).encode()
                if path.startswith("/orders/"):
                    return ((200, [], b'{"sku":"sample","quantity":2,"totalCents":1998,"extra":"hidden"}')
                            if checkout_sent else (404, [], b""))
                if path.startswith("/deliveries/"):
                    delivery_reads += 1
                    if delivery_unavailable:
                        raise ConnectionError()
                    if delivery_reads == 1:
                        return 404, [], b""
                    return 200, [], b'{"status":"delivered","order":{"id":"trace-order"}}'
                self.fail(f"unexpected request {method} {path}")

            def sleep(seconds):
                nonlocal now
                now += seconds

            events = [dict(event, topic="shop.orders") if event["event"].startswith("kafka_") else
                      dict(event, method="GET", path="/sample", status=200)
                      for event in scenario["trace"]["requiredEvents"]]
            if extra_publish:
                events.append(next(event for event in events if event["event"] == "kafka_publish"))
            with patch("injector_core.trace_observation._exchange", side_effect=exchange), \
                    patch.object(observation, "_collect", return_value=(events, trace_reason)), \
                    patch("injector_core.trace_observation.time.monotonic", side_effect=lambda: now), \
                    patch("injector_core.trace_observation.time.sleep", side_effect=sleep):
                return observation.capture(plan), checkout_sent, delivery_reads

        passing, sent, delivery_reads = capture()
        self.assertTrue(sent)
        self.assertEqual(delivery_reads, 2)
        self.assertEqual(compare_observations(passing, passing)["verdict"], "PASS")
        self.assertNotIn("hidden", json.dumps(passing))
        failed, _, _ = capture(final_stock=6)
        self.assertEqual(compare_observations(failed, failed)["verdict"], "FAIL")
        self.assertEqual(compare_observations(failed, passing, prove_fix="final-stock")["verdict"], "PASS")
        self.assertEqual(compare_observations(failed, failed, prove_fix="final-stock")["verdict"], "FAIL")
        self.assertEqual(compare_observations(passing, passing, prove_fix="final-stock")["verdict"], "FAIL")
        check = next(check for check in failed["checks"] if check["id"] == "final-stock")
        self.assertEqual((check["expected"]["fields"], check["actual"]["fields"]), ({"/available": 8}, {"/available": 6}))
        skipped, sent, delivery_reads = capture(initial_stock=7)
        self.assertFalse(sent)
        self.assertEqual(delivery_reads, 0)
        self.assertIsNone(skipped["target"])
        self.assertEqual(compare_observations(passing, skipped)["verdict"], "INCONCLUSIVE")
        unavailable, _, _ = capture(delivery_unavailable=True)
        self.assertEqual(compare_observations(passing, unavailable)["verdict"], "INCONCLUSIVE")
        self.assertEqual(compare_observations(failed, unavailable, prove_fix="final-stock")["verdict"], "INCONCLUSIVE")
        duplicate, _, _ = capture(extra_publish=True)
        self.assertEqual(compare_observations(duplicate, duplicate)["verdict"], "FAIL")
        self.assertEqual(compare_observations(duplicate, passing, prove_fix="one-publish")["verdict"], "PASS")
        check = next(check for check in duplicate["checks"] if check["id"] == "one-publish")
        self.assertEqual((check["expected"]["count"], check["actual"]["count"]), (1, 2))
        incomplete, _, _ = capture(trace_reason="query-unavailable")
        self.assertEqual(compare_observations(passing, incomplete)["verdict"], "INCONCLUSIVE")
        check = next(check for check in incomplete["checks"] if check["id"] == "one-publish")
        self.assertEqual(check["verdict"], "INCONCLUSIVE")
        self.assertNotIn("actual", check)

        scenario["stateChecks"][0]["node"] = "pricing-db"
        with self.assertRaisesRegex(RegistryError, "outside the target dependency plan"):
            TraceObservation(scenario)._route(data, plan)

    def test_zero_count_requires_a_settled_query_window(self):
        scenario = read_document(DEMO / "scenarios" / "checkout-invalid-quantity.json", "scenario")
        data, plan = select_plan(DEMO, "storefront", "mock")
        observation = TraceObservation(scenario)
        observation._route(data, plan)
        events = [dict(event, method="POST", path="/checkout", status=400)
                  for event in scenario["trace"]["requiredEvents"]]

        def collect(late_publish_at=None):
            now = 0

            def sleep(seconds):
                nonlocal now
                now += seconds

            def observed_events(*args):
                if late_publish_at is not None and now >= late_publish_at:
                    return [*events, {"service": "orders", "event": "kafka_publish", "topic": "shop.orders"}]
                return events

            with patch("injector_core.trace_observation._exchange", return_value=(200, [], b"")), \
                    patch("injector_core.trace_observation._events", side_effect=observed_events), \
                    patch("injector_core.trace_observation.time.monotonic", side_effect=lambda: now), \
                    patch("injector_core.trace_observation.time.sleep", side_effect=sleep):
                observed, reason = observation._collect("local-request", 0)
            self.assertIsNone(reason)
            return now, [check["verdict"] for check in observation._event_checks(observed, reason)]

        self.assertEqual(collect(), (2, ["PASS", "PASS"]))
        self.assertEqual(collect(late_publish_at=1.25), (3.25, ["FAIL", "PASS"]))
        scenario["trace"]["requiredEvents"].append(scenario["trace"]["eventCounts"][0]["match"])
        with self.assertRaisesRegex(RegistryError, "a required trace event cannot have a count of zero"):
            validate_document(scenario, "scenario")
