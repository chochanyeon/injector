from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from injector_core import sandbox
from injector_core.observation import observe_http
from injector_core.registry import RegistryError, runtime_directory
from injector_core.runtime import _lock, prepare, stop
from injector_core.sandbox import dispatch
from test_runtime import free_port
from verifier.compare_observations import compare_observations
from verifier.worktree_suite import verify_suite


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "demo" / "http-observation"


def artifact(coverage="observed"):
    calls = [{"method": "POST", "path": "/lookup", "status": 200, "requestFields": {"/warehouse": "seoul"},
              "responseFields": {"/available": True}}] if coverage == "observed" else []
    return {"schemaVersion": 1, "scenario": "place-order", "scenarioDigest": "0" * 64,
            "profile": "local", "variants": {"orders": "local", "catalog": "local"},
            "edge": {"caller": "orders", "dependency": "catalog", "endpoint": "http"},
            "coverage": coverage, "calls": calls, "target": {"status": 201, "fields": {"/accepted": True}}}


class HTTPObservationTests(unittest.TestCase):
    def test_redirect_compares_exact_reviewed_location_and_never_exports_unknown_headers(self):
        from injector_core.observation import ResponseObservation
        from injector_core.observation_contract import validate_document

        scenario = {"schemaVersion": 3, "name": "redirect", "targetEndpoint": "http",
                    "request": {"method": "GET", "path": "/protected"},
                    "expect": {"status": 302, "location": "/login"}}
        runner = ResponseObservation(validate_document(scenario, "scenario"))
        runner.target_node, runner.target = "gateway", None
        plan = {"profile": "local", "steps": [{"node": "gateway", "variant": "local"}]}
        for locations, verdict in ((["/login"], "PASS"), ([], "FAIL"), (["/login", "/login"], "FAIL"),
                                   (["https://outside.invalid/login?code=hidden"], "FAIL")):
            headers = [("location", path) for path in locations] + [("Set-Cookie", "hidden")]
            with patch("injector_core.observation._exchange", return_value=(302, headers, b"")) as exchange:
                report = runner.capture(plan)
            self.assertEqual(exchange.call_count, 1)
            self.assertNotIn("hidden", json.dumps(report))
            self.assertEqual(report["checks"][0]["verdict"], verdict)
            self.assertEqual(compare_observations(report, report)["verdict"], verdict)
        for path in ("//untrusted", "/login?code=secret", "https://outside.invalid", "/login#id"):
            with self.assertRaises(RegistryError):
                validate_document({**scenario, "expect": {"status": 302, "location": path}}, "scenario")

    def test_order_flow_uses_live_ids_and_stops_after_a_failed_check(self):
        from injector_core.observation import ResponseObservation
        from injector_core.observation_contract import validate_document

        link = {"step": 1, "field": "/id"}
        creation = {"request": {"method": "POST", "path": "/orders", "json": {"product": "sample"}},
                    "expect": {"status": 201, "fields": {"/accepted": True}}}
        flow = {"schemaVersion": 3, "name": "follow-order", "targetEndpoint": "http", "setup": [creation],
                "request": {"method": "PATCH", "path": "/orders/{value}?mode=test", "json": {"items": ["{value}"]},
                            "headers": {"x-vdc": "global"}, "bindings": {"/path/2": link, "/json/items/0": link}},
                "expect": {"status": 200, "fields": {"/updated": True}}}
        observation = ResponseObservation(validate_document(flow, "scenario"))
        observation.target_node, observation.target = "orders", None
        plan = {"profile": "local", "steps": [{"node": "orders", "variant": "local"}]}
        for identifier in (123, "test-456"):
            created = json.dumps({"id": identifier, "accepted": True}).encode()
            with patch("injector_core.observation._exchange", side_effect=[
                    (201, [], created), (200, [], b'{"updated":true}')]) as exchange:
                captured = observation.capture(plan)
                self.assertEqual(compare_observations(captured, captured)["verdict"], "PASS")
                _, _, path, body, headers = exchange.call_args.args
                self.assertEqual(path, f"/orders/{identifier}?mode=test")
                self.assertEqual(json.loads(body), {"items": [identifier]})
                self.assertIn(("x-vdc", "global"), headers)
                self.assertNotIn(str(identifier), json.dumps(captured["checks"]))
        with patch("injector_core.observation._exchange", return_value=(409, [], b"{}")) as exchange:
            failed = observation.capture(plan)
            self.assertEqual(compare_observations(failed, failed)["verdict"], "FAIL")
            self.assertEqual(exchange.call_count, 1)
        for body in (b'{"accepted":true}', b'{"accepted":true,"id":"../orders"}'):
            with patch("injector_core.observation._exchange", return_value=(201, [], body)) as exchange:
                with self.assertRaises(RegistryError):
                    observation.capture(plan)
                self.assertEqual(exchange.call_count, 1)
        for change in ({"headers": {"authorization": "anything"}}, {"headers": {"x-vdc": "bad\r\n"}},
                       {"bindings": {"/path/2": {"step": 2, "field": "/id"}}}):
            with self.assertRaises(RegistryError):
                validate_document({**flow, "request": {**flow["request"], **change}}, "scenario")

    def test_recorder_filters_decoded_values(self):
        from email.message import Message
        from types import SimpleNamespace
        from injector_core.sandbox_recording import LiveRecorder, _Skip

        session = SimpleNamespace(attempt_directory=self.project, recording_masks={"demo key", 'sample"key'})
        recorder = LiveRecorder(session, {}, {"targets": ["orders"]})
        recorder.options = {"queryKeys": ["ref"], "responseFields": [], "includeJson": True, "endpoint": "http"}
        recorder.cases = []
        recorder.node = "orders"
        headers = Message()
        headers["Content-Type"] = "application/json"
        reply = SimpleNamespace(status=201, headers=headers, getheader=headers.get)
        for path, body in (("/orders?ref=demo+key", {}), ("/orders", {"notes": ['sample"key']})):
            with self.subTest(path=path), self.assertRaisesRegex(_Skip, "sensitive_input"):
                recorder._draft("POST", path, "application/json", json.dumps(body).encode(), reply, b"{}")

    def test_prior_formats_reject_inconsistent_checks(self):
        check = {"id": "response", "when": "response", "verdict": "PASS",
                 "expected": {"status": 200}, "actual": {"status": 500}}
        prior = {**artifact(), "checks": [check]}
        trace = {key: value for key, value in prior.items() if key not in ("calls", "edge")}
        trace.update(schemaVersion=2, targetNode="orders", missingEvents=[],
                     events=[{"service": "orders", "event": "http_request", "method": "GET",
                              "path": "/orders", "status": 500}])
        for evidence in (prior, trace):
            with self.assertRaisesRegex(RegistryError, "inconsistent"):
                compare_observations(evidence, evidence)

    def test_status_only_replay_needs_field_review(self):
        expected = {"status": 200, "fields": {}}
        sample = {"schemaVersion": 3, "scenario": "order", "scenarioDigest": "a" * 64,
                  "profile": "local", "variants": {"orders": "local"}, "targetNode": "orders",
                  "coverage": "observed", "target": expected,
                  "checks": [{"id": "response", "when": "response", "verdict": "PASS",
                              "expected": expected, "actual": expected}]}
        report = compare_observations(sample, sample)
        self.assertEqual(report["verdict"], "INCONCLUSIVE")
        self.assertEqual(report["checked"], ["status"])
        self.assertIn("state changes", report["unchecked"])
        failed = {**sample, "target": {"status": 500, "fields": {}},
                  "checks": [{**sample["checks"][0], "actual": {"status": 500}, "verdict": "FAIL"}]}
        self.assertEqual(compare_observations(failed, sample, prove_fix="response")["verdict"], "INCONCLUSIVE")

    def test_response_verdict_requires_consistent_evidence(self):
        response = {"status": 201, "fields": {"/accepted": True}}
        document = {"schemaVersion": 3, "scenario": "orders", "scenarioDigest": "0" * 64,
                    "profile": "local", "variants": {"orders": "local"}, "targetNode": "orders",
                    "coverage": "observed", "target": response,
                    "checks": [{"id": "response", "when": "response", "verdict": "PASS",
                                "expected": response, "actual": response}]}
        for change in ({"actual": {"status": 500}}, {"expected": {"status": 201, "fields": {"/accepted": 1}}},
                       {"verdict": "FAIL"}, {"actual": None}):
            check = {**document["checks"][0], **change}
            if check["actual"] is None:
                del check["actual"]
            with self.subTest(change=change), self.assertRaises(RegistryError):
                compare_observations({**document, "checks": [check]}, document, prove_fix="response")

    def test_manual_http_recording_from_empty_session_exports_a_replayable_suite(self):
        from urllib.request import ProxyHandler, Request, build_opener
        from urllib.error import HTTPError
        from injector_core.observation_contract import read_document

        registry = self.project / "registry.json"
        data = json.loads(registry.read_bytes())
        variants = data["nodes"][0]["variants"]
        variants["global"] = deepcopy(variants["local"])
        registry.write_text(json.dumps(data), encoding="utf-8")
        with patch.dict(os.environ, INJECTOR_DEMO_WAREHOUSE="seoul"):
            started = dispatch("start", registry=str(registry), target="orders", variant=["orders=global"], wait_ms=15000)
        session = started["sessionId"]
        try:
            self.assertEqual(started["status"], "ready", started)
            opened = self.cli("sandbox", "record-start", "--session", session, "--include-json")
            self.assertEqual(opened.returncode, 0, opened.stdout or opened.stderr)
            recording = json.loads(opened.stdout)
            self.assertEqual(recording["status"], "recording", recording)
            duplicate = dispatch("record-start", session=session)
            self.assertEqual(duplicate["error"]["code"], "recording_active", duplicate)
            url = recording["url"].rstrip("/") + "/orders"
            client = build_opener(ProxyHandler({}))
            denied = dispatch("record-start", session=session, header=["authorization"])
            self.assertEqual(denied["error"]["code"], "invalid_recording")
            with self.assertRaises(HTTPError) as rejected:
                client.open(Request(url, headers={"Origin": "https://unapproved.test"}))
            self.assertEqual(rejected.exception.code, 403)
            rejected.exception.close()
            for body in ({"product": "fixture", "authToken": "keep-out"}, {"product": "fixture"}):
                request = Request(url, data=json.dumps(body).encode(),
                                  headers={"Content-Type": "application/json", "Authorization": "Bearer keep-out"})
                with client.open(request, timeout=8) as response:
                    self.assertEqual((response.status, json.loads(response.read())), (201, {"accepted": True}))
            progress = dispatch("record-status", session=session)
            self.assertEqual(progress["recorded"], 1, progress)
            completed = dispatch("record-stop", session=session, recording=recording["recordingId"])
            self.assertEqual(completed["status"], "complete", completed)
            self.assertEqual(completed["skipped"], {"sensitive_input": 1})
            suite = Path(completed["suite"])
            case, = read_document(suite, "suite")["cases"]
            path = suite.parent / case["scenario"]
            draft = read_document(path, "scenario")
            self.assertEqual(draft["request"], {"method": "POST", "path": "/orders", "json": {"product": "fixture"}})
            self.assertEqual(draft["expect"], {"status": 201, "fields": {"/accepted": True}})
            self.assertNotIn("keep-out", "".join(f.read_text(encoding="utf-8") for f in suite.parent.glob("*.json")))
            draft["request"]["json"]["marker"] = True
            path.write_text(json.dumps(draft), encoding="utf-8")
            passed = dispatch("verify", session=session, scenario=path, request_id="typed-retry", wait_ms=15000)
            self.assertEqual(passed["verdict"], "PASS", passed)
            draft["request"]["json"]["marker"] = 1
            path.write_text(json.dumps(draft), encoding="utf-8")
            conflict = dispatch("verify", session=session, scenario=path, request_id="typed-retry")
            self.assertEqual(conflict["error"]["code"], "request_conflict", conflict)
            incompatible = dispatch("verify", session=session, scenario=path, baseline=passed["observation"],
                                    wait_ms=15000)
            self.assertEqual(incompatible["error"]["code"], "baseline_mismatch", incompatible)
            draft["expect"]["status"] = 202
            path.write_text(json.dumps(draft), encoding="utf-8")
            failed = dispatch("verify", session=session, scenario=path, wait_ms=15000)
            self.assertEqual(failed["verdict"], "FAIL", failed)
            private = dispatch("record-start", session=session)
            self.assertEqual(private["status"], "recording", private)
            orders = private["url"].rstrip("/") + "/orders"
            request = Request(orders, data=b'{"product":"fixture"}', headers={"Content-Type": "application/json"})
            with client.open(request, timeout=8) as response:
                self.assertEqual(response.status, 201)
            # The fixture accepts only the literal /orders path. Preserve its error on a query.
            with self.assertRaises(HTTPError) as missing:
                client.open(Request(orders + "?ref=keep-out", data=b"{}"), timeout=8)
            self.assertEqual(missing.exception.code, 404)
            missing.exception.close()
            empty = dispatch("record-stop", session=session, recording=private["recordingId"])
            self.assertEqual(empty["skipped"], {"request_body_disabled": 1, "query_not_selected": 1})
            self.assertNotIn("suite", empty)
            self.assertFalse(list(Path(empty["directory"]).glob("recorded-*.json")))
            flow = dispatch("record-start", session=session, sequence=True, include_json=True, header=["X-VDC"])
            for product in ("apple", "orange"):
                request = Request(flow["url"].rstrip("/") + "/orders", data=json.dumps({"product": product}).encode(),
                                  headers={"Content-Type": "application/json", "X-VDC": "global"})
                with client.open(request, timeout=8) as response:
                    self.assertEqual(response.status, 201)
            saved = dispatch("record-stop", session=session, recording=flow["recordingId"])
            chain = read_document(Path(saved["flow"]), "scenario")
            self.assertEqual(saved["writeCases"], ["recorded-01.json", "recorded-02.json"])
            self.assertEqual(saved["statusOnlyCases"], [])
            self.assertEqual(chain["setup"][0]["request"]["json"], {"product": "apple"})
            self.assertEqual(chain["request"]["json"], {"product": "orange"})
            self.assertEqual(chain["request"]["headers"], {"x-vdc": "global"})
            replay = dispatch("verify", session=session, scenario=saved["flow"], wait_ms=15000)
            self.assertEqual(replay["verdict"], "PASS", replay)
            checks = read_document(Path(replay["observation"]), "observation")["checks"]
            self.assertEqual([entry["id"] for entry in checks], ["setup-1", "response"])
            blocked_export = dispatch("record-start", session=session, include_json=True)
            (Path(blocked_export["directory"]) / "suite.json").mkdir()
            request = Request(blocked_export["url"].rstrip("/") + "/orders", data=b'{"product":"fixture"}',
                              headers={"Content-Type": "application/json"})
            with client.open(request, timeout=8) as response:
                self.assertEqual(response.status, 201)
            failed_export = dispatch("record-stop", session=session, recording=blocked_export["recordingId"])
            self.assertEqual(failed_export.get("error", {}).get("code"), "recording_export_failed", failed_export)
            self.assertEqual(dispatch("status", session=session)["status"], "ready")
            bounded = dispatch("record-start", session=session, limit=1, response_field=["/accepted"],
                               include_json=True, query_key=["ref"])
            self.assertEqual(bounded["status"], "recording", bounded)
            request = Request(bounded["url"].rstrip("/") + "/orders", data=b'{"product":"second"}',
                              headers={"Content-Type": "application/json"})
            with client.open(request, timeout=8) as response:
                self.assertEqual(response.status, 201)
            automatic = dispatch("record-status", session=session)
            for _ in range(40):
                if automatic["status"] == "complete":
                    break
                time.sleep(0.1)
                automatic = dispatch("record-status", session=session)
            self.assertEqual(automatic["status"], "complete", automatic)
            self.assertNotEqual(automatic["suite"], str(suite))
            self.assertEqual(dispatch("record-status", session=session, recording=recording["recordingId"])["recorded"], 1)
        finally:
            dispatch("reset", session=session, confirm=True)

        with TemporaryDirectory() as folder:
            candidate = Path(folder) / "candidate"
            shutil.copytree(self.project, candidate)
            output = Path(folder) / "verification"
            result = self.cli("verify-suite", automatic["suite"], "--project", self.project,
                              "--candidate-project", candidate, "--output", output)
            self.assertEqual(result.returncode, 0, result.stdout or result.stderr)
            self.assertEqual(json.loads(result.stdout)["verdict"], "PASS")
            for side in ("baseline", "candidate"):
                evidence = read_document(output / "01" / f"{side}.json", "observation")
                self.assertEqual(evidence["variants"]["orders"], "global")
            del variants["global"]
            (candidate / "registry.json").write_text(json.dumps(data), encoding="utf-8")
            blocked = self.cli("check-suite", automatic["suite"], "--project", self.project,
                               "--candidate-project", candidate)
            self.assertEqual(blocked.returncode, 2, blocked.stdout or blocked.stderr)
            diagnostic = json.loads(blocked.stdout)["diagnostics"][0]
            self.assertEqual((diagnostic["code"], diagnostic["side"]), ("invalid_registry", "candidate"))

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name).resolve()
        for name in ("service.py", "scenario.json"):
            shutil.copy2(DEMO / name, self.project / name)
        data = json.loads((DEMO / "registry.json").read_bytes())
        ports = set()
        for node in data["nodes"]:
            port = free_port()
            while port in ports:
                port = free_port()
            ports.add(port)
            variant = node["variants"]["local"]
            variant["execution"]["command"][0] = sys.executable
            variant["env"]["DEMO_PORT"] = str(port)
            endpoint = variant["endpoints"]["http"]
            endpoint["bind"]["port"] = endpoint["addresses"]["host"]["port"] = port
        (self.project / "registry.json").write_text(json.dumps(data), encoding="utf-8")

    def cli(self, *arguments, warehouse="seoul", skip=False):
        return subprocess.run([sys.executable, str(ROOT / "injector.py"), *map(str, arguments)],
                              cwd=ROOT, capture_output=True, text=True, timeout=30,
                              env={**os.environ, "INJECTOR_DEMO_WAREHOUSE": warehouse, "DEMO_SKIP_LOOKUP": str(int(skip))})

    def record(self, name, warehouse="seoul", skip=False):
        path = self.project / name
        result = self.cli("observe-http", "orders", "--project", self.project, "--profile", "local",
                          "--scenario", self.project / "scenario.json", "--output", path,
                          warehouse=warehouse, skip=skip)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((runtime_directory(self.project) / "session.json").exists())
        return path

    def test_sandbox_runs_multiple_scenarios_and_preserves_previous_attempts(self):
        registry = str(self.project / "registry.json")
        scenario = self.project / "scenario.json"
        alternate = self.project / "alternate.json"
        separate = json.loads(scenario.read_bytes())
        separate["name"] = "place-order-alternate"
        separate["requestFields"] = ["/product"]
        separate.pop("targetFields")
        separate["expect"] = {"status": 201, "fields": {"/accepted": True}}
        alternate.write_text(json.dumps(separate), encoding="utf-8")
        trace = self.project / "trace.json"
        trace.write_text(json.dumps({"schemaVersion": 2, "name": "trace-probe", "targetEndpoint": "http",
            "request": {"method": "GET", "path": "/health"}, "trace": {"node": "catalog", "endpoint": "http",
                "app": "orders", "timeoutSeconds": 2, "requiredEvents": [{"service": "orders", "event": "http_request"}]},
            "stateChecks": [{"id": "initial", "when": "before", "node": "orders", "endpoint": "http",
                "path": "/health", "expect": {"status": 404}}]}), encoding="utf-8")

        configuration = json.loads(Path(registry).read_bytes())
        order_settings = configuration["nodes"][0]["variants"]["local"]["env"]
        order_settings.update(DEMO_WAREHOUSE="seoul", DEMO_SKIP_LOOKUP="0")
        Path(registry).write_text(json.dumps(configuration), encoding="utf-8")

        session = dispatch("start", registry=registry, target="orders")["sessionId"]
        try:
            status = dispatch("status", session=session, wait_ms=15000)
            self.assertEqual(status["status"], "ready", status)
            rejected = dispatch("verify", session=session, scenario=scenario)
            self.assertEqual(rejected["error"]["code"], "scenario_rewire_required", rejected)
            queued = dispatch("verify", session=session, scenario=trace)
            self.assertEqual(queued["status"], "queued", queued)
            report = dispatch("verifications", session=session, run=queued["runId"], wait_ms=15000)
            self.assertEqual(report["status"], "complete", report)
            self.assertEqual(json.loads(Path(report["observation"]).read_bytes())["reason"], "initial-check-not-met")

            restarted = dispatch("restart-target", session=session, scenario=scenario)
            self.assertEqual(restarted["attempt"], 2, restarted)
            self.assertEqual(dispatch("status", session=session, wait_ms=15000)["status"], "ready")
            requests = [dispatch("verify", session=session, scenario=path, request_id=label)
                        for label, path in [("first", scenario), ("second", alternate)]]
            outputs = [dispatch("verifications", session=session, run=entry["runId"], wait_ms=15000)
                       for entry in requests]
            self.assertTrue(all(entry["status"] == "complete" for entry in outputs), outputs)
            observations = [json.loads(Path(entry["observation"]).read_bytes()) for entry in outputs]
            self.assertEqual([entry["coverage"] for entry in observations], ["observed", "observed"])
            self.assertEqual([entry["verdict"] for entry in outputs], ["INCONCLUSIVE", "PASS"])
            self.assertEqual(observations[1]["checks"][0]["verdict"], "PASS")
            self.assertEqual(observations[1]["target"]["fields"], {"/accepted": True})
            unobserved = {**observations[1], "coverage": "unobserved", "calls": []}
            self.assertEqual(compare_observations(unobserved, unobserved)["verdict"], "INCONCLUSIVE")
            self.assertEqual([entry["calls"][0]["requestFields"] for entry in observations],
                             [{"/warehouse": "seoul"}, {"/product": "sample"}])
            self.assertEqual(dispatch("verify", session=session, scenario=scenario, request_id="first")["runId"], outputs[0]["runId"])
            current = self.cli("sandbox", "status", "--session", session, "--compact")
            self.assertEqual(current.returncode, 0, current.stderr)
            latest = json.loads(current.stdout)["verification"]
            self.assertEqual((latest["runId"], latest["verdict"], latest["evidenceStatus"]),
                             (outputs[1]["runId"], "PASS", "intact"))
            history = dispatch("verifications", session=session)
            self.assertEqual([entry["attempt"] for entry in history["runs"]], [1, 2, 2])
            self.assertEqual(history["latest"], outputs[1]["runId"])
            self.assertEqual(dispatch("verifications", session=session, run=queued["runId"]), report)

            destination = self.project / "review-draft.json"
            alternate_bytes = alternate.read_bytes()
            alternate.write_text("{}", encoding="utf-8")
            draft = self.cli("sandbox", "scenario-draft", "--session", session, "--run", outputs[1]["runId"],
                             "--name", "recorded-order", "--output", destination)
            self.assertEqual(draft.returncode, 0, draft.stdout or draft.stderr)
            alternate.write_bytes(alternate_bytes)
            candidate = json.loads(destination.read_bytes())
            self.assertTrue(json.loads(draft.stdout)["reviewRequired"])
            self.assertEqual(candidate["expect"], {"status": 201, "fields": {"/accepted": True}})
            self.assertEqual(candidate["request"], json.loads(alternate_bytes)["request"])
            accepted = dispatch("verify", session=session, scenario=destination, wait_ms=15000)
            self.assertEqual(accepted["verdict"], "PASS", accepted)
            refused = self.cli("sandbox", "scenario-draft", "--session", session, "--run", outputs[1]["runId"],
                               "--output", destination)
            self.assertEqual(refused.returncode, 1, refused.stdout or refused.stderr)
            self.assertEqual(json.loads(destination.read_bytes()), candidate)

            baseline = self.project / "reviewed-baseline.json"
            original = Path(outputs[0]["observation"]).read_bytes()
            baseline.write_bytes(original)
            replacement = json.loads(original)
            replacement["calls"][0]["requestFields"]["/warehouse"] = "busan"

            def change_source_before_admission(path, body):
                if path.name == "request.json":
                    baseline.write_text(json.dumps(replacement), encoding="utf-8")
                return save(path, body)

            save = sandbox._write
            parameters = {"session": session, "scenario": scenario, "baseline": baseline, "request_id": "reviewed"}
            with patch.object(sandbox, "_write", side_effect=change_source_before_admission):
                admitted = dispatch("verify", **parameters)
            replay = dispatch("verifications", session=session, run=admitted["runId"], wait_ms=15000)
            self.assertEqual((replay["status"], replay["verdict"]), ("complete", "PASS"), replay)
            self.assertEqual(Path(replay["baselineSnapshot"]).read_bytes(), original)
            self.assertEqual(dispatch("verify", **parameters)["error"]["code"], "request_conflict")
            baseline.write_bytes(original)
            self.assertEqual(dispatch("verify", **parameters)["runId"], admitted["runId"])
            for key in ("observation", "report", "baselineSnapshot"):
                artifact = Path(replay[key])
                saved = artifact.read_bytes()
                if key == "report":
                    artifact.unlink()
                else:
                    artifact.write_bytes(saved[:-1] + b" ")
                for record in (dispatch("status", session=session, compact=True)["verification"],
                               dispatch("verify", **parameters),
                               dispatch("verifications", session=session, run=admitted["runId"]),
                               dispatch("verifications", session=session)["runs"][-1]):
                    self.assertEqual(record["verdict"], "INCONCLUSIVE", (key, record))
                    self.assertEqual(record["recordedVerdict"], "PASS")
                    self.assertEqual(record["evidenceStatus"], "invalid")
                    self.assertEqual(record["error"]["code"], "verification_evidence_invalid")
                invalid_draft = dispatch("scenario-draft", session=session, run=admitted["runId"])
                self.assertEqual(invalid_draft["error"]["code"], "scenario_draft_unavailable")
                artifact.write_bytes(saved)
            intact = dispatch("verify", **parameters)
            self.assertEqual((intact["verdict"], intact["evidenceStatus"]), ("PASS", "intact"))

            def corrupt_snapshot_before_admission(path, body):
                if path.name == "request.json":
                    path.with_name("baseline.json").write_text(json.dumps(replacement), encoding="utf-8")
                return save(path, body)

            with patch.object(sandbox, "_write", side_effect=corrupt_snapshot_before_admission):
                damaged = dispatch("verify", **{**parameters, "request_id": "damaged"})
            failed = dispatch("verifications", session=session, run=damaged["runId"], wait_ms=15000)
            self.assertEqual(failed["error"]["code"], "baseline_snapshot_changed", failed)
            baseline.write_text("{}", encoding="utf-8")
            invalid = dispatch("verify", **{**parameters, "request_id": "invalid"})
            self.assertEqual(invalid["error"]["code"], "invalid_baseline", invalid)

            separate["expect"]["fields"]["/accepted"] = False
            alternate.write_text(json.dumps(separate), encoding="utf-8")
            queued_mismatch = dispatch("verify", session=session, scenario=alternate)
            mismatch = dispatch("verifications", session=session, run=queued_mismatch["runId"], wait_ms=15000)
            self.assertEqual(mismatch["verdict"], "FAIL", mismatch)
            self.assertEqual(json.loads(Path(mismatch["report"]).read_bytes())["candidate"]["checks"][0]["verdict"], "FAIL")
            result_path = Path(mismatch["report"]).with_name("result.json")
            saved = json.loads(result_path.read_bytes())
            result_path.write_text(json.dumps({**saved, "verdict": "PASS"}), encoding="utf-8")
            self.assertEqual(dispatch("status", session=session)["verification"]["verdict"], "INCONCLUSIVE")
            for broken in ("{", "null", None):
                if broken is None:
                    result_path.unlink()
                else:
                    result_path.write_text(broken, encoding="utf-8")
                record = dispatch("verifications", session=session, run=mismatch["runId"])
                self.assertEqual(record["error"]["code"], "verification_evidence_invalid", record)
            result_path.write_text(json.dumps(saved), encoding="utf-8")
            dispatch("stop", session=session)
            Path(replay["report"]).with_name("result.json").write_text('{"status":"running"}', encoding="utf-8")
            baseline.write_bytes(original)
            self.assertEqual(dispatch("verify", **parameters)["status"], "interrupted")
        finally:
            dispatch("reset", session=session, confirm=True)

    def test_same_target_response_can_hide_a_changed_dependency_request(self):
        baseline = self.record("before.json")
        candidate = self.record("after.json", "busan")
        absent = self.record("skip.json", skip=True)
        before = json.loads(baseline.read_bytes())
        after = json.loads(candidate.read_bytes())
        self.assertEqual(before["target"], after["target"])
        self.assertEqual(before["calls"][0]["requestFields"], {"/warehouse": "seoul"})
        self.assertNotIn(b"internalNote", baseline.read_bytes())
        self.assertEqual(self.cli("compare-http", baseline, "--candidate", baseline).returncode, 0)
        changed = self.cli("compare-http", baseline, "--candidate", candidate)
        self.assertEqual(changed.returncode, 1, changed.stderr)
        self.assertEqual(json.loads(changed.stdout)["changes"],
                         [{"path": "/calls/0/requestFields/~1warehouse", "kind": "changed"}])
        missing = self.cli("compare-http", baseline, "--candidate", absent)
        self.assertEqual(missing.returncode, 2, missing.stderr)
        self.assertEqual(json.loads(missing.stdout)["verdict"], "INCONCLUSIVE")

    def test_variant_matrix_combines_independent_expectations_and_cleans_sessions(self):
        from injector_core.sandbox import Session

        registry = self.project / "registry.json"
        data = json.loads(registry.read_bytes())
        orders = data["nodes"][0]["variants"]
        orders["global"] = {**orders["local"], "env": {**orders["local"]["env"], "DEMO_WAREHOUSE": "global"}}
        registry.write_text(json.dumps(data), encoding="utf-8")
        scenario = self.project / "scenario.json"
        document = json.loads(scenario.read_bytes())
        document["expect"] = {"status": 201}
        scenario.write_text(json.dumps(document), encoding="utf-8")
        denied = self.project / "global.json"
        denied.write_text(json.dumps({**document, "expect": {"status": 202}}), encoding="utf-8")
        matrix = self.project / "matrix.json"
        matrix.write_text(json.dumps({
            "schemaVersion": 1, "target": "orders", "profile": "local", "cases": [
                {"name": "KR", "scenario": scenario.name},
                {"name": "GVDC", "scenario": denied.name, "variants": {"orders": "global"}},
            ],
        }), encoding="utf-8")
        output = self.project / "matrix-report"
        result = self.cli("verify-matrix", matrix, "--registry", registry, "--output", output)
        self.assertTrue(result.stdout.strip(), result.stderr)
        self.assertEqual(result.returncode, 1, result.stdout or result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["verdict"], "FAIL", report)
        self.assertEqual([entry["verdict"] for entry in report["cases"]], ["PASS", "FAIL"], report)
        self.assertEqual(json.loads((output / "report.json").read_bytes()), report)
        for entry, warehouse in zip(report["cases"], ("seoul", "global")):
            self.assertEqual(entry["cleanup"]["status"], "reset", entry)
            self.assertEqual(Session(entry["sessionId"]).state["status"], "reset")
            self.assertEqual(entry["verification"]["evidenceStatus"], "intact")
            recording = json.loads(Path(entry["verification"]["observation"]).read_bytes())
            self.assertEqual(recording["calls"][0]["requestFields"], {"/warehouse": warehouse})

    def test_selected_query_values_are_compared_without_recording_other_parameters(self):
        fixture = self.project / "service.py"
        content = fixture.read_text(encoding="utf-8")
        content = content.replace('self.path == "/lookup"', 'self.path.split("?")[0] == "/lookup"')
        content = content.replace('os.environ["DEMO_WAREHOUSE"],', '"fixed",')
        content = content.replace('+ "lookup", data=body',
                                  '+ "lookup?tag=one&tag=&token=private&warehouse=" + os.environ["DEMO_WAREHOUSE"], data=body')
        fixture.write_text(content, encoding="utf-8")
        unconfigured = self.record("unconfigured.json")
        self.assertEqual(json.loads(unconfigured.read_bytes())["coverage"], "incomplete")
        self.assertEqual(self.cli("compare-http", unconfigured, "--candidate", unconfigured).returncode, 2)

        scenario = self.project / "scenario.json"
        configured = json.loads(scenario.read_bytes())
        configured["requestQuery"] = ["warehouse", "tag"]
        scenario.write_text(json.dumps(configured), encoding="utf-8")
        baseline = self.record("query-before.json")
        candidate = self.record("query-after.json", "busan")
        self.assertEqual(json.loads(baseline.read_bytes())["calls"][0]["requestQuery"],
                         {"warehouse": ["seoul"], "tag": ["one", ""]})
        self.assertNotIn(b"private", baseline.read_bytes())
        changed = self.cli("compare-http", baseline, "--candidate", candidate)
        self.assertEqual(changed.returncode, 1, changed.stderr)
        self.assertEqual(json.loads(changed.stdout)["changes"],
                         [{"path": "/calls/0/requestQuery/warehouse/0", "kind": "changed"}])

    def test_observation_never_replaces_an_active_session(self):
        with patch.object(os, "environ", {**os.environ, "INJECTOR_DEMO_WAREHOUSE": "seoul"}):
            prepare(self.project, "orders", "local")
            session = runtime_directory(self.project) / "session.json"
            original = session.read_bytes()
            try:
                output = self.project / "capture.json"
                with self.assertRaisesRegex(RegistryError, "stop the active"):
                    observe_http(self.project, "orders", "local", self.project / "scenario.json", output)
                self.assertEqual(session.read_bytes(), original)
                self.assertFalse(output.exists())
            finally:
                stop(self.project)

    def test_compares_checkouts_sequentially_using_the_same_registry_and_ports(self):
        with TemporaryDirectory() as folder:
            candidate = Path(folder) / "candidate checkout"
            shutil.copytree(self.project, candidate)
            registry = self.project / "registry.json"
            args = ("compare-worktrees", "orders", "--project", self.project, "--candidate-project", candidate,
                    "--registry", registry, "--profile", "local", "--scenario", self.project / "scenario.json")
            matching = self.cli(*args, "--output", self.project / "matching")
            self.assertEqual(matching.returncode, 0, matching.stderr)
            report = json.loads(matching.stdout)
            self.assertEqual(report["verdict"], "PASS")
            self.assertEqual(json.loads(Path(report["report"]).read_bytes()), report)
            self.assertIn({"node": "orders", "phase": "ready"}, report["runs"]["candidate"]["events"])

            service = candidate / "service.py"
            content = service.read_text(encoding="utf-8").replace('os.environ["DEMO_WAREHOUSE"]', '"busan"')
            service.write_text(content, encoding="utf-8")
            changed = self.cli(*args, "--output", self.project / "changed")
            self.assertEqual(changed.returncode, 1, changed.stderr)
            report = json.loads(changed.stdout)
            self.assertEqual(report["changes"], [{"path": "/calls/0/requestFields/~1warehouse", "kind": "changed"}])
            for side, checkout in (("baseline", self.project), ("candidate", candidate)):
                self.assertFalse((runtime_directory(checkout, registry) / "session.json").exists())
                self.assertEqual(Path(report["artifacts"][side]), self.project / "changed" / f"{side}.json")
            before = json.loads(Path(report["artifacts"]["baseline"]).read_bytes())
            after = json.loads(Path(report["artifacts"]["candidate"]).read_bytes())
            self.assertEqual(before["scenarioDigest"], after["scenarioDigest"])
            self.assertEqual(before["target"], after["target"])

            service.write_text("raise SystemExit(3)\n", encoding="utf-8")
            failed = self.cli(*args, "--output", self.project / "startup-failed")
            self.assertEqual(failed.returncode, 2, failed.stderr)
            report = json.loads(failed.stdout)
            self.assertEqual(json.loads(Path(report["report"]).read_bytes()), report)
            self.assertEqual(report["verdict"], "INCONCLUSIVE")
            self.assertEqual(set(report["artifacts"]), {"baseline"})
            self.assertEqual(report["runs"]["candidate"]["status"], "failed")
            self.assertIn("exited before readiness", report["runs"]["candidate"]["reason"])
            self.assertFalse((runtime_directory(candidate, registry) / "session.json").exists())

    @unittest.skipUnless(shutil.which("git"), "Git is required")
    def test_service_compatibility_checks_the_mixed_revisions_and_reverse_dependencies(self):
        from verifier.change_verification import describe, gate_run, prepare_run, run_checks

        service = self.project / "service.py"
        source = service.read_text(encoding="utf-8").replace("                    response.read()", """\
                    result = json.load(response)
                if result.get("available") is not True:
                    self.reply(409, {"accepted": False})
                    return""")
        service.write_text(source, encoding="utf-8")
        shutil.copyfile(DEMO / "catalog.openapi.json", self.project / "catalog.openapi.json")
        registry = self.project / "registry.json"
        data = json.loads(registry.read_bytes())
        for name, deps in (("storefront", ["orders"]), ("unrelated", [])):
            node = deepcopy(data["nodes"][1])
            node["id"] = name
            node["variants"]["local"]["dependencies"] = deps
            data["nodes"].append(node)
            data["profiles"]["local"]["selections"][name] = "local"
        registry.write_text(json.dumps(data), encoding="utf-8")

        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.project), *args], text=True).strip()

        git("init", "-q")
        git("add", ".")
        git("-c", "user.name=Verifier Test", "-c", "user.email=test@local", "commit", "-qm", "Reviewed HTTP edge")
        baseline = git("rev-parse", "HEAD")
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        storage = Path(temporary.name).resolve()
        policy = storage / "policy.json"
        check = {"id": "catalog", "kind": "service-compatibility", "registry": str(registry),
                 "scenario": str(self.project / "scenario.json"), "consumer": "orders", "profile": "local",
                 "openapi": "catalog.openapi.json", "expect": {"status": 201, "fields": {"/accepted": True}}}
        policy.write_text(json.dumps({"schemaVersion": 1, "checks": [check]}), encoding="utf-8")

        def oasdiff(command, _checkout, _step, _run, _timeout, *, output, env):
            self.assertIn("--allow-external-refs=false", command)
            output.write_text("[]", encoding="utf-8")
            return 0

        candidate = source.replace('result.get("available")', 'result.get("inStock", result.get("available"))')
        unavailable = candidate.replace("role = sys.argv[1]", 'role = sys.argv[1]\nif role == "catalog":\n    sys.exit(3)')
        which = shutil.which
        environment = {**os.environ, "INJECTOR_DEMO_WAREHOUSE": "seoul", "DEMO_SKIP_LOOKUP": "0"}
        with patch.object(os, "environ", environment), patch(
                "verifier.service_compatibility.shutil.which", side_effect=lambda name, *args, **kwargs:
                "oasdiff" if name == "oasdiff" else which(name, *args, **kwargs)), patch(
                "verifier.change_verification._execute", side_effect=oasdiff):
            cases = [
                ("compatible", candidate, ["passed"] * 4),
                ("breaking", candidate.replace('{"available": True}', '{"inStock": True}'),
                 ["passed", "failed", "passed", "passed"]),
                ("unavailable", unavailable, ["passed", "inconclusive", "passed", "inconclusive"]),
            ]
            for name, candidate_source, expected in cases:
                with self.subTest(case=name):
                    service.write_text(candidate_source, encoding="utf-8")
                    plan = describe(self.project, policy, base=baseline)
                    self.assertEqual(plan["serviceEdges"]["catalog"]["affectedConsumers"], ["orders", "storefront"])
                    report = run_checks(prepare_run(storage, plan))
                    result = report["results"][0]
                    self.assertEqual([pair["verdict"] for pair in result["pairs"]], expected, result)
                    gate = gate_run(storage, report["runId"], self.project, policy, base=baseline)
                    self.assertEqual(gate["verdict"], "supported" if name == "compatible" else "needs_attention")

    def test_worktree_comparison_protects_existing_output_and_candidate_session(self):
        with TemporaryDirectory() as folder:
            candidate = Path(folder) / "candidate"
            shutil.copytree(self.project, candidate)
            args = ("compare-worktrees", "orders", "--project", self.project, "--candidate-project", candidate,
                    "--profile", "local", "--scenario", self.project / "scenario.json")
            output = self.project / "capture"
            output.mkdir()
            sentinel = output / "baseline.json"
            sentinel.write_bytes(b"existing")
            existing = self.cli(*args, "--output", output)
            self.assertEqual(existing.returncode, 2)
            self.assertIn("output directory already exists", existing.stderr)
            self.assertEqual(sentinel.read_bytes(), b"existing")

            with patch.object(os, "environ", {**os.environ, "INJECTOR_DEMO_WAREHOUSE": "seoul"}):
                prepare(candidate, "orders", "local")
            session = runtime_directory(candidate) / "session.json"
            try:
                original = session.read_bytes()
                blocked = self.cli(*args, "--output", self.project / "blocked")
                self.assertEqual(blocked.returncode, 2)
                self.assertIn("candidate: stop the active Injector session", blocked.stderr)
                self.assertFalse((self.project / "blocked").exists())
                self.assertFalse(runtime_directory(self.project).exists())
                self.assertEqual(session.read_bytes(), original)
            finally:
                stop(candidate)

    def test_unrecorded_fields_and_incompatible_plans_have_distinct_results(self):
        candidate = artifact()
        candidate["calls"][0]["requestFields"]["/optional"] = None
        self.assertEqual(compare_observations(artifact(), candidate)["changes"],
                         [{"path": "/calls/0/requestFields/~1optional", "kind": "added"}])
        candidate["variants"]["catalog"] = "mock"
        self.assertEqual(compare_observations(artifact(), candidate)["verdict"], "INCONCLUSIVE")

    def suite(self, *, second_case=None):
        first = json.loads((DEMO / "scenario.json").read_bytes())
        first["targetFields"].append("/requests")
        (self.project / "scenario.json").write_text(json.dumps(first), encoding="utf-8")
        second = {**first, "name": "order-regression", "request": {**first["request"], "json": {"product": "extra"}}}
        (self.project / "second scenario.json").write_text(json.dumps(second), encoding="utf-8")
        suite = self.project / "suite.json"
        suite.write_text(json.dumps({"schemaVersion": 1, "name": "orders-suite", "target": "orders", "profile": "local",
                                     "cases": [{"scenario": "scenario.json"},
                                               second_case or {"scenario": "second scenario.json"}]}), encoding="utf-8")
        return suite

    def test_suite_continues_after_behavior_difference_and_starts_clean(self):
        suite = self.suite()
        service = self.project / "service.py"
        source = service.read_text(encoding="utf-8").replace("def reply(self, status, value):",
            "requests = 0\n\n    def reply(self, status, value):").replace('self.reply(201, {"accepted": True})',
            'type(self).requests += 1\n            self.reply(201, {"accepted": True, "requests": self.requests})')
        service.write_text(source, encoding="utf-8")
        with TemporaryDirectory() as folder:
            candidate = Path(folder) / "candidate"
            shutil.copytree(self.project, candidate)
            (candidate / "service.py").write_text(source.replace('os.environ["DEMO_WAREHOUSE"]',
                '"busan" if value["product"] == "sample" else os.environ["DEMO_WAREHOUSE"]'), encoding="utf-8")
            output = self.project / "evidence"
            result = self.cli("verify-suite", suite, "--project", self.project, "--candidate-project", candidate,
                              "--output", output)
            self.assertEqual(result.returncode, 1, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(json.loads((output / "report.json").read_bytes()), report)
            summary = (output / "summary.md").read_text(encoding="utf-8")
            self.assertIn("[Case report](02/report.json)", summary)
            self.assertIn("[Baseline](02/baseline.json)", summary)
            self.assertEqual(report["verdict"], "FAIL")
            self.assertEqual(report["counts"], {"PASS": 1, "FAIL": 1, "INCONCLUSIVE": 0, "NOT_RUN": 0})
            for verdict, entry in zip(("FAIL", "PASS"), report["cases"]):
                case_report = json.loads((output / entry["report"]).read_bytes())
                self.assertEqual(case_report["verdict"], verdict)
                for side in ("baseline", "candidate"):
                    self.assertEqual(case_report[side]["target"]["fields"]["/requests"], 1)
            for checkout in (self.project, candidate):
                self.assertFalse((runtime_directory(checkout) / "session.json").exists())

    def test_suite_preflights_later_cases_and_reports_remaining_cases_after_abort(self):
        invalid = self.suite(second_case={"scenario": "second scenario.json", "proveFix": "unknown"})
        with TemporaryDirectory() as folder, \
                patch.object(os, "environ", {**os.environ, "INJECTOR_DEMO_WAREHOUSE": "seoul"}):
            candidate = Path(folder) / "candidate"
            shutil.copytree(self.project, candidate)
            output = self.project / "suite-output"
            with self.assertRaisesRegex(RegistryError, "suite case 2: the fix check"):
                verify_suite(invalid, self.project, candidate, output)
            arguments = (invalid, "--project", self.project, "--candidate-project", candidate)
            preflight = self.cli("check-suite", *arguments)
            attempt = self.cli("verify-suite", *arguments, "--output", output)
            self.assertEqual((preflight.returncode, attempt.returncode), (2, 2))
            diagnostics = json.loads(preflight.stdout)
            self.assertEqual(json.loads(attempt.stdout), diagnostics)
            self.assertEqual(diagnostics["diagnostics"][0]["code"], "invalid_fix_check")
            self.assertEqual(diagnostics["diagnostics"][0]["case"], 2)
            self.assertFalse(output.exists())
            self.assertFalse(runtime_directory(self.project).exists())
            suite = self.suite()
            with patch("injector_core.observation._record_http", side_effect=RegistryError("runner could not start")):
                report = verify_suite(suite, self.project, candidate, output)
            self.assertEqual(report["verdict"], "INCONCLUSIVE")
            self.assertEqual([case["verdict"] for case in report["cases"]], ["INCONCLUSIVE", "NOT_RUN"])
            with patch("injector_core.observation._record_http", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    verify_suite(suite, self.project, candidate, self.project / "interrupted")
            interrupted_root = self.project / "interrupted"
            summary = json.loads((interrupted_root / "report.json").read_bytes())
            run = json.loads((interrupted_root / summary["cases"][0]["report"]).read_bytes())
            self.assertEqual(run["runs"]["baseline"]["status"], "interrupted")
            self.assertEqual(summary["cases"][1]["verdict"], "NOT_RUN")

    def test_suite_check_reports_worktree_blockers_without_writing_runtime_files(self):
        suite = self.suite()
        runtime = runtime_directory(self.project)
        runtime.mkdir(parents=True)
        with TemporaryDirectory() as folder:
            candidate = Path(folder) / "candidate"
            shutil.copytree(self.project, candidate)
            arguments = (suite, "--project", self.project, "--candidate-project", candidate)
            ready = self.cli("check-suite", *arguments, warehouse="value-must-not-appear")
            self.assertEqual(ready.returncode, 0, ready.stderr)
            self.assertNotIn("value-must-not-appear", ready.stdout)
            payload = json.loads(ready.stdout)
            self.assertEqual(payload["status"], "READY")
            self.assertEqual(payload["worktrees"]["candidate"]["order"], ["catalog", "orders"])

            candidate_file = candidate / "registry.json"
            registry = json.loads(candidate_file.read_bytes())
            orders = registry["nodes"][0]["variants"]["local"]
            orders["env"]["DEMO_WAREHOUSE"] = {"fromEnv": "INJECTOR_SUITE_TEST_UNSET"}
            candidate_file.write_text(json.dumps(registry), encoding="utf-8")
            address = registry["nodes"][1]["variants"]["local"]["endpoints"]["http"]["addresses"]["host"]
            with socket.socket() as listener:
                listener.bind((address["host"], address["port"]))
                listener.listen()
                blocked = self.cli("check-suite", *arguments)
            self.assertEqual(blocked.returncode, 2, blocked.stderr)
            payload = json.loads(blocked.stdout)
            self.assertEqual(payload["status"], "BLOCKED")
            port, missing = payload["diagnostics"]
            self.assertEqual((port["side"], port["node"], port["port"], port["code"]),
                             ("baseline", "catalog", address["port"], "port_in_use"))
            self.assertEqual((missing["side"], missing["node"], missing["variable"], missing["code"]),
                             ("candidate", "orders", "INJECTOR_SUITE_TEST_UNSET", "missing_environment"))
            self.assertFalse(list(runtime.iterdir()))
            self.assertFalse(list(runtime_directory(candidate).iterdir()))
            with _lock(runtime):
                locked = self.cli("check-suite", *arguments)
                self.assertEqual(locked.returncode, 2, locked.stderr)
                diagnostics = json.loads(locked.stdout)["diagnostics"]
                self.assertEqual((diagnostics[0]["side"], diagnostics[0]["code"]), ("baseline", "session_blocked"))
