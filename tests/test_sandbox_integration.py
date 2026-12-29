"""Opt-in checks with real Podman and MCP subprocesses."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from uuid import uuid4

from test_runtime import free_port, process_variant, write_registry


ROOT = Path(__file__).resolve().parents[1]
ACTIVE_START = {"queued", "starting", "cancelling"}


class SandboxFixture:
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.checkout = root / "injector"
        self.checkout.mkdir()
        self.project = root / "project"
        self.project.mkdir()
        self.registry = self.project / "registry.json"
        self.entry = self.checkout / "injector.py"
        shutil.copyfile(ROOT / "injector.py", self.entry)
        for directory in ("injector_core", "schemas", "verifier"):
            shutil.copytree(ROOT / directory, self.checkout / directory,
                            ignore=shutil.ignore_patterns("__pycache__", ".gradle", "build"))
        plugin = Path("plugins/injector-sandbox/plugin.json")
        (self.checkout / plugin).parent.mkdir(parents=True)
        shutil.copyfile(ROOT / plugin, self.checkout / plugin)

    def cli(self, *args):
        result = subprocess.run([sys.executable, str(self.entry), "sandbox", *args],
                                cwd=self.checkout, capture_output=True, text=True, timeout=30)
        self.assertTrue(result.stdout, result.stderr)
        return json.loads(result.stdout)

    def wait(self, session, predicate, description, timeout=50):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = self.cli("status", "--session", session)
            if predicate(result):
                return result
            time.sleep(0.25)
        self.fail(f"{description}: {result}")

    def finished(self, session):
        return self.wait(session, lambda result: result["status"] not in ACTIVE_START, "startup did not finish")

    def reset(self, session):
        state = self.cli("status", "--session", session)["status"]
        if state in ACTIVE_START:
            self.cli("cancel", "--session", session)
            self.finished(session)
        result = self.cli("reset", "--session", session, "--confirm", "--wait-ms", "0")
        deadline = time.monotonic() + 180
        while result.get("jobStatus") in ("queued", "running") and time.monotonic() < deadline:
            result = self.cli("data-status", "--session", session, "--job", result["jobId"], "--wait-ms", "20000")
        self.assertEqual(result["status"], "reset", result)
        # The sandbox and job record are finalized just before their workers exit.
        # Wait for the identified processes before deleting their temporary checkout.
        import psutil
        from injector_core.process_identity import is_same_process

        directory = self.checkout / ".local" / "sandboxes" / session
        state = json.loads((directory / "status.json").read_bytes())
        job = json.loads((directory / "data-jobs" / result["jobId"] / "job.json").read_bytes())
        for identity in (state.get("worker"), job.get("worker")):
            if identity:
                try:
                    process = psutil.Process(identity["pid"])
                    deadline = time.monotonic() + 10
                    while is_same_process(process, identity, "createdAt") and process.status() != psutil.STATUS_ZOMBIE:
                        self.assertLess(time.monotonic(), deadline, "cleanup worker did not exit")
                        time.sleep(0.05)
                except psutil.NoSuchProcess:
                    pass

    def write_nodes(self, **variants):
        write_registry(self.project, {"schemaVersion": "1.1",
                                      "nodes": [{"id": key, "kind": "application" if key == "main" else "infrastructure",
                                                 "variants": {"local": variant}} for key, variant in variants.items()],
                                      "profiles": {"local": {"targets": ["main"],
                                                             "selections": dict.fromkeys(variants, "local")}}})


class BrokerLifecycleTest(SandboxFixture, unittest.TestCase):
    def test_broker_refresh_updates_source_digest_after_a_worktree_edit(self):
        self.addCleanup(self.cli, "broker", "stop")
        started = self.cli("broker", "start")
        self.assertEqual(started["status"], "running", started)
        self.assertFalse(self.cli("broker", "status")["stale"])
        with (self.checkout / "injector_core/sandbox.py").open("ab") as stream:
            stream.write(b"\n# local checkout edit\n")
        status = self.cli("broker", "status")
        doctor = self.cli("doctor")["broker"]
        for report in (status, doctor):
            self.assertTrue(report["stale"], report)
            self.assertNotEqual(report["checkoutSourceDigest"], report["runtime"]["sourceDigest"])
            self.assertEqual(report["refreshCommand"][-3:], ["sandbox", "broker", "refresh"])
        self.cli("broker", "refresh")
        refreshed = self.cli("broker", "status")
        self.assertFalse(refreshed["stale"], refreshed)
        self.assertEqual(refreshed["runtime"]["sourceDigest"], status["checkoutSourceDigest"])
        self.assertNotIn("refreshCommand", refreshed)

    def test_concurrent_broker_starts_share_one_owner_and_ignore_stale_public_record(self):
        directory = self.checkout / ".local/sandbox-broker"
        directory.mkdir(parents=True)
        public = directory / "broker.json"
        public.write_text(json.dumps({"pid": os.getpid(), "createdAt": 0, "port": 1, "token": "stale"}),
                          encoding="utf-8")
        self.addCleanup(self.cli, "broker", "stop")
        with ThreadPoolExecutor(max_workers=4) as pool:
            starts = list(pool.map(lambda _: self.cli("broker", "start"), range(4)))
        self.assertTrue(all(item["status"] == "running" for item in starts), starts)
        pid = starts[0]["pid"]
        self.assertEqual({item["pid"] for item in starts}, {pid})

        duplicate = subprocess.run([sys.executable, str(self.entry), "sandbox", "broker", "_serve"],
                                   cwd=self.checkout, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(duplicate.returncode, 0)
        self.assertIn("lifetime lock", duplicate.stderr)

        public.write_text("{broken", encoding="utf-8")
        status = self.cli("broker", "status")
        self.assertEqual((status["status"], status["pid"]), ("running", pid))
        self.assertEqual(self.cli("broker", "stop")["status"], "stopped")
        recovered = self.cli("broker", "start")
        self.assertEqual(recovered["status"], "running", recovered)
        self.assertNotEqual((recovered["pid"], recovered["startedAt"]), (pid, starts[0]["startedAt"]))


@unittest.skipUnless(os.getenv("INJECTOR_TEST_PODMAN") == "1", "set INJECTOR_TEST_PODMAN=1 to run Podman")
class PodmanSandboxTest(SandboxFixture, unittest.TestCase):
    def podman(self, *args):
        result = subprocess.run(["podman", *args], cwd=self.checkout, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def write_compose(self, port, *, healthy=True):
        script = "echo state > /data/probe; "
        if healthy:
            script += "touch /tmp/alive; "
        script += "exec httpd -f -p 8080"
        compose = {"services": {"probe": {"image": "docker.io/library/busybox:1.37.0",
                                          "command": ["sh", "-c", script],
                                          "ports": [f"127.0.0.1:{port}:8080"],
                                          "volumes": ["data:/data"], "networks": ["probe"],
                                          "healthcheck": {"test": ["CMD-SHELL", "test -f /tmp/alive"],
                                                          "interval": "1s", "timeout": "1s", "retries": 1}}},
                   "volumes": {"data": {}}, "networks": {"probe": {}}}
        (self.project / "compose.json").write_text(json.dumps(compose), encoding="utf-8")
        endpoint = {"protocol": "http", "bind": {"host": "0.0.0.0", "port": 8080},
                    "addresses": {"host": {"scheme": "http", "host": "127.0.0.1", "port": port}}}
        self.write_nodes(
            probe={"execution": {"type": "compose", "file": "compose.json", "service": "probe",
                                 "projectName": "acceptance"},
                   "dependencies": [], "endpoints": {"http": endpoint},
                   "readiness": {"type": "compose", "timeoutSeconds": 75}},
            main={"execution": {"type": "alias", "targets": {"api": {"node": "probe", "endpoint": "http"}}},
                  "dependencies": ["probe"], "endpoints": {"api": endpoint},
                  "readiness": {"type": "dependencies"}},
        )

    def start(self, target="main"):
        result = self.cli("start", "--registry", str(self.registry), "--target", target, "--request-id", uuid4().hex)
        self.assertIn("sessionId", result, result)
        session = result["sessionId"]
        self.addCleanup(self.reset, session)
        return session

    def containers(self, session):
        return self.podman("ps", "-aq", "--filter", f"label=io.injector.session={session}")

    def owned_project(self, session):
        containers = self.containers(session)
        self.assertEqual(len(containers), 1, containers)
        container, = containers
        labels = json.loads("\n".join(self.podman("inspect", container)))[0]["Config"]["Labels"]
        self.assertEqual(labels["io.injector.node"], "probe")
        project = labels["com.docker.compose.project"]
        self.assertTrue(project.startswith(f"injector-sbx-{session}-"), project)
        return container, project

    def objects(self, kind, project):
        return sorted(name for name in self.podman(kind, "ls", "--format", "{{.Name}}")
                      if name.startswith(project + "_"))

    def test_independent_compose_projects_overlap_readiness_before_app_start(self):
        compose = {"services": {"probe": {
            "image": "docker.io/library/busybox:1.37.0",
            "command": ["sh", "-c", "sleep 20; touch /tmp/ready; exec sleep 600"],
            "healthcheck": {"test": ["CMD-SHELL", "test -f /tmp/ready"], "interval": "1s",
                            "timeout": "1s", "retries": 1, "start_period": "25s"}
        }}}
        (self.project / "compose.json").write_text(json.dumps(compose), encoding="utf-8")
        choices = {
            node: {"execution": {"type": "compose", "file": "compose.json", "service": "probe",
                                 "projectName": node},
                   "dependencies": [], "endpoints": {}, "readiness": {"type": "compose", "timeoutSeconds": 75}}
            for node in ("first", "second")
        }
        self.write_nodes(main=process_variant(free_port(), ["first", "second"]), **choices)
        session = self.start()

        def overlapping(result):
            nodes = result.get("nodes", {})
            return all(nodes.get(node, {}).get("phase") == "waiting" for node in choices)

        overlap = self.wait(session, overlapping, "Compose readiness waits never overlapped")
        self.assertEqual(overlap["nodes"]["main"]["phase"], "pending")
        ready = self.finished(session)
        self.assertEqual(ready["status"], "ready", ready)
        containers = self.containers(session)
        self.assertEqual(len(containers), 2)
        projects = {json.loads("\n".join(self.podman("inspect", container)))[0]["Config"]["Labels"]["com.docker.compose.project"]
                    for container in containers}
        self.assertEqual(len(projects), 2)

    def data_result(self, session, job):
        for _ in range(12):
            result = self.cli("data-status", "--session", session, "--job", job, "--wait-ms", "20000")
            if result["jobStatus"] not in ("queued", "running"):
                return result
        self.fail(f"data operation did not finish: {result}")

    def test_local_auth_verifies_approved_routes_and_sessions_with_upstream(self):
        import yaml

        shutil.copytree(ROOT / "examples/local-auth", self.project, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".injector-local", ".local", "__pycache__"))
        registry = json.loads(self.registry.read_bytes())
        compose = self.project / "infra/compose.yaml"
        config = yaml.safe_load(compose.read_bytes())
        for node in registry["nodes"]:
            port = free_port()
            for variant in node["variants"].values():
                endpoint, = variant["endpoints"].values()
                endpoint["addresses"]["host"]["port"] = port
                if node["id"] == "redis":
                    config["services"]["redis"]["ports"] = [f"127.0.0.1:{port}:6379"]
                else:
                    endpoint["bind"]["port"] = port
                    variant["env"]["APP_PORT"] = str(port)
        compose.write_text(yaml.safe_dump(config), encoding="utf-8")
        self.registry.write_text(json.dumps(registry), encoding="utf-8")
        result = self.cli("start", "--registry", self.registry, "--target", "gateway", "--profile", "upstream")
        session = result["sessionId"]
        self.addCleanup(self.reset, session)
        ready = self.wait(session, lambda item: item["status"] not in ACTIVE_START, "gateway did not start", timeout=150)
        self.assertEqual(ready["status"], "ready", ready)
        self.assertEqual(set(ready["nodes"]), {"platform", "gateway", "redis"})
        for case in json.loads((self.project / "matrix.json").read_bytes())["cases"]:
            with self.subTest(case=case["name"]):
                report = self.cli("verify", "--session", session, "--scenario", self.project / case["scenario"],
                                  "--wait-ms", "20000")
                self.assertEqual(report.get("evidenceStatus"), "intact", report)
                evidence = Path(report["observation"]).read_text(encoding="utf-8")
                self.assertEqual(report["verdict"], "PASS", evidence)
                self.assertNotIn("demo:", evidence)

    def test_local_state_recovers_service_data_in_session_volumes(self):
        import yaml

        demo = ROOT / "examples/demo/monorepo"
        config = yaml.safe_load((demo / "infra/compose.yaml").read_bytes())
        manifest = json.loads((demo / "local-state.json").read_bytes())
        for path in manifest.pop("nodeFiles"):
            manifest["nodes"].append(json.loads((demo / path).read_bytes()))
        # Exercise the example on a private network without reserving shared host ports.
        services = {}
        for node in manifest["nodes"]:
            variant = node["variants"]["local"]
            if variant["execution"]["type"] == "compose":
                service = services[node["id"]] = config["services"][node["id"]]
                service.pop("ports")
                variant["endpoints"] = {}
        self.registry.write_text(json.dumps(manifest), encoding="utf-8")
        (self.project / "infra").mkdir()
        (self.project / "infra/compose.yaml").write_text(
            yaml.safe_dump({"services": services, "volumes": config["volumes"]}), encoding="utf-8")

        def ready():
            state = self.wait(session, lambda report: report["status"] not in ACTIVE_START,
                              "local-state did not start", timeout=180)
            self.assertEqual(state["status"], "ready", state)
            rows = json.loads("\n".join(self.podman("inspect", *self.containers(session))))
            return {row["Config"]["Labels"]["io.injector.node"]: row["Id"] for row in rows}

        session = self.start("local-state")
        containers = ready()
        self.assertEqual(set(containers), set(services))
        topics = ("/opt/kafka/bin/kafka-topics.sh", "--bootstrap-server", "localhost:9092")
        self.podman("exec", containers["etcd"], "etcdctl", "put", "probe", "seed")
        self.podman("exec", containers["redis"], "redis-cli", "set", "probe", "seed")
        self.podman("exec", containers["kafka"], *topics, "--create", "--topic", "seed")
        self.podman("exec", containers["zookeeper"], "zkCli.sh", "create", "/probe", "seed")
        self.assertEqual(self.cli("stop", "--session", session)["status"], "stopped")
        job = self.cli("snapshot", "--session", session, "--name", "seed", "--wait-ms", "0")
        snapshot = self.data_result(session, job["jobId"])
        self.assertEqual(snapshot["status"], "captured", snapshot)
        self.assertEqual(len(snapshot["volumes"]), len(config["volumes"]))
        self.assertTrue(all(name.startswith(f"injector-sbx-{session}-") for name in snapshot["volumes"]))
        self.reset(session)
        self.assertFalse(self.objects("volume", "injector-sbx-" + session))
        job = self.cli("restore", "--session", session, "--snapshot", snapshot["snapshotId"], "--confirm", "--wait-ms", "0")
        restored = self.data_result(session, job["jobId"])
        self.assertEqual(restored["status"], "restored", restored)
        self.cli("restart", "--session", session)
        containers = ready()
        self.assertIn("seed", self.podman("exec", containers["etcd"], "etcdctl", "get", "probe"))
        self.assertEqual(self.podman("exec", containers["redis"], "redis-cli", "get", "probe"), ["seed"])
        self.assertIn("seed", self.podman("exec", containers["kafka"], *topics, "--list"))
        self.assertIn("seed", self.podman("exec", containers["zookeeper"], "zkCli.sh", "get", "/probe"))

    def test_named_volume_snapshot_replaces_data_and_survives_reset(self):
        def assert_ready(session):
            result = self.finished(session)
            self.assertEqual(result["status"], "ready", result)

        self.write_compose(free_port())
        session = self.start()
        assert_ready(session)
        container, project = self.owned_project(session)
        self.podman("exec", container, "sh", "-c",
                    "echo baseline > /data/marker; chown 123:456 /data/marker /data; chmod 640 /data/marker; chmod 750 /data")
        self.assertEqual(self.cli("stop", "--session", session)["status"], "stopped")
        submitted = self.cli("snapshot", "--session", session, "--name", "seed", "--wait-ms", "0")
        captured = self.data_result(session, submitted["jobId"])
        self.assertEqual(captured["status"], "captured", captured)
        self.assertTrue(captured["rootMetadataComplete"], captured)
        self.assertEqual(captured["volumes"], [project + "_data"])
        snapshot = captured["snapshotId"]
        self.cli("restart", "--session", session)
        assert_ready(session)
        container, _ = self.owned_project(session)
        self.podman("exec", container, "sh", "-c", "echo changed > /data/marker; touch /data/extra")
        self.assertEqual(self.cli("stop", "--session", session)["status"], "stopped")
        preview = self.cli("restore", "--session", session, "--snapshot", snapshot)
        self.assertEqual(preview["status"], "preview", preview)
        submitted = self.cli("restore", "--session", session, "--snapshot", snapshot, "--confirm", "--wait-ms", "0")
        restored = self.data_result(session, submitted["jobId"])
        self.assertEqual(restored["status"], "restored", restored)
        self.cli("restart", "--session", session)
        assert_ready(session)
        container, _ = self.owned_project(session)
        self.assertEqual(self.podman("exec", container, "cat", "/data/marker"), ["baseline"])
        self.assertEqual(self.podman("exec", container, "stat", "-c", "%u:%g:%a", "/data/marker"), ["123:456:640"])
        self.assertEqual(self.podman("exec", container, "stat", "-c", "%u:%g:%a", "/data"), ["123:456:750"])
        self.podman("exec", container, "test", "!", "-f", "/data/extra")
        self.reset(session)
        self.assertFalse(self.objects("volume", project))
        self.assertEqual(self.cli("restore", "--session", session, "--snapshot", snapshot, "--confirm")["status"], "restored")
        self.cli("restart", "--session", session)
        assert_ready(session)
        container, _ = self.owned_project(session)
        self.assertEqual(self.podman("exec", container, "cat", "/data/marker"), ["baseline"])
        self.assertEqual(self.podman("exec", container, "stat", "-c", "%u:%g:%a", "/data"), ["123:456:750"])

    def test_stop_and_reset_owned_compose_with_alias_and_live_health(self):
        self.write_compose(free_port())
        session = self.start()
        status = self.finished(session)
        self.assertEqual(status["status"], "ready", status)
        self.assertEqual(status["order"], ["probe", "main"])
        blocked = self.cli("check", "--registry", str(self.registry), "--target", "main")
        self.assertEqual(blocked["error"]["code"], "port_in_use", blocked)
        self.assertEqual(blocked["error"]["portOwnership"]["owners"],
                         [{"sessionId": session, "node": "probe", "runner": "compose"}], blocked)
        container, project = self.owned_project(session)
        volumes, networks = self.objects("volume", project), self.objects("network", project)
        self.assertIn(project + "_data", volumes)
        self.assertIn(project + "_probe", networks)
        self.assertEqual(self.podman("exec", container, "cat", "/data/probe"), ["state"])

        self.podman("exec", container, "rm", "/tmp/alive")
        status = self.wait(session, lambda result: result["status"] == "degraded", "health never degraded")
        self.assertEqual(status["health"]["probe"]["composeHealth"], "unhealthy", status)
        self.assertEqual(status["health"]["main"]["code"], "dependency_unready", status)
        summary = self.cli("status", "--session", session, "--compact")
        self.assertEqual(summary["dependencyPath"], ["main", "probe"], summary)
        self.assertEqual(summary["nextAction"]["arguments"]["node"], "probe")
        listed, = self.cli("list", "--registry", str(self.registry))["sessions"]
        self.assertEqual(listed["status"], "degraded", listed)
        self.assertIn({"node": "probe", "code": "compose_health", "composeHealth": "unhealthy"}, listed["issues"])
        self.podman("exec", container, "touch", "/tmp/alive")
        self.wait(session, lambda result: result["status"] == "ready", "health did not recover")

        preview = self.cli("reset", "--session", session)
        self.assertEqual(preview["resources"], ["probe"], preview)
        stopped = self.cli("stop", "--session", session)
        self.assertEqual(stopped["status"], "stopped", stopped)
        self.assertEqual(self.containers(session), [])
        self.assertEqual(self.objects("volume", project), volumes)
        self.assertEqual(self.objects("network", project), networks)
        self.reset(session)
        self.assertEqual(self.objects("volume", project), [])
        self.assertEqual(self.objects("network", project), [])

    def test_snapshot_preflight_explains_image_volume_and_runtime_owner(self):
        dockerfile = self.project / "Dockerfile"
        dockerfile.write_text("FROM docker.io/library/busybox:1.37.0\nVOLUME /data /implicit /other\n", encoding="utf-8")
        image = f"localhost/injector-snapshot-{uuid4().hex}:test"
        self.addCleanup(self.podman, "rmi", "--ignore", image)
        self.podman("build", "-t", image, str(self.project))
        self.write_compose(free_port())
        path = self.project / "compose.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        config["services"]["probe"]["image"] = image
        path.write_text(json.dumps(config), encoding="utf-8")
        checked = self.cli("check", "--registry", str(self.registry), "--target", "main")
        self.assertEqual(checked["status"], "ready", checked)
        self.assertEqual(checked["snapshotCapability"]["probe"], {
            "status": "unsupported", "service": "probe",
            "issues": [{"code": "image_anonymous_volume", "destination": "/implicit"},
                       {"code": "image_anonymous_volume", "destination": "/other"}],
        })
        session = self.start()
        ready = self.finished(session)
        self.assertEqual(ready["status"], "ready", ready)
        self.assertEqual(self.cli("stop", "--session", session)["status"], "stopped")
        report = self.cli("snapshot", "--session", session, "--wait-ms", "20000")
        self.assertEqual(report["error"]["code"], "snapshot_volume_ownership", report)
        volumes = report["error"]["volumes"]
        self.assertEqual(len({volume["name"] for volume in volumes}), 2, volumes)
        self.assertCountEqual([mount for volume in volumes for mount in volume["mounts"]],
                              [{"node": "probe", "service": "probe", "destination": destination}
                               for destination in ("/implicit", "/other")])

    def test_variant_switch_keeps_compose_container_and_data(self):
        self.write_compose(free_port())
        data = json.loads(self.registry.read_bytes())
        application = next(node for node in data["nodes"] if node["id"] == "main")
        local = process_variant(free_port(), ["probe"])
        application["variants"] = {"local": local, "global": {**local, "env": {"PROBE_VALUE": "GVDC"}}}
        self.registry.write_text(json.dumps(data), encoding="utf-8")
        session = self.start()
        ready = self.finished(session)
        self.assertEqual(ready["status"], "ready", ready)
        container, project = self.owned_project(session)
        self.podman("exec", container, "sh", "-c", "echo seed > /data/migration-marker")
        switched = self.cli("restart-target", "--session", session, "--variant", "main=global", "--wait-ms", "20000")
        self.assertEqual((switched["status"], switched["variants"]), ("ready", {"main": "global"}), switched)
        self.assertEqual(self.owned_project(session), (container, project))
        restored = self.cli("reuse", "--registry", str(self.registry), "--target", "main", "--wait-ms", "20000")
        self.assertEqual((restored["status"], restored["sessionId"], restored["reuseDecision"]),
                         ("ready", session, "variant-switch"), restored)
        self.assertEqual(self.owned_project(session), (container, project))
        self.assertEqual(self.podman("exec", container, "cat", "/data/migration-marker"), ["seed"])

    def test_kafka_offsets_observe_uninstrumented_publication(self):
        import yaml

        source = ROOT / "examples/demo/monorepo/infra/compose.yaml"
        config = yaml.safe_load(source.read_bytes())
        service = config["services"]["kafka"]
        service.pop("ports")
        service["environment"]["KAFKA_LISTENERS"] = "INTERNAL://:9092,CONTROLLER://:9093"
        service["environment"]["KAFKA_ADVERTISED_LISTENERS"] = "INTERNAL://127.0.0.1:9092"
        service["environment"]["KAFKA_LISTENER_SECURITY_PROTOCOL_MAP"] = "INTERNAL:PLAINTEXT,CONTROLLER:PLAINTEXT"
        config["services"] = {"kafka": service}
        config["volumes"] = {"kafka-data": config["volumes"]["kafka-data"]}
        (self.project / "compose.json").write_text(json.dumps(config), encoding="utf-8")
        self.write_nodes(main=process_variant(free_port(), ["broker"]), broker={
            "execution": {"type": "compose", "file": "compose.json", "service": "kafka", "projectName": "offset-test"},
            "dependencies": [], "endpoints": {}, "readiness": {"type": "compose", "timeoutSeconds": 90},
        })
        session = self.start()
        ready = self.wait(session, lambda result: result["status"] not in ACTIVE_START,
                          "Kafka did not start", timeout=110)
        self.assertEqual(ready["status"], "ready", ready)
        container, = self.containers(session)
        topic = "p3.offset-test"
        self.podman("exec", container, "/opt/kafka/bin/kafka-topics.sh", "--bootstrap-server", "127.0.0.1:9092",
                    "--create", "--topic", topic, "--partitions", "2", "--replication-factor", "1")
        options = ("--session", session, "--node", "broker", "--topic", topic)
        before = self.cli("kafka-offsets", *options)
        self.assertEqual((before["status"], before["offsets"]), ("captured", [0, 0]), before)
        producer = subprocess.run(["podman", "exec", "-i", container, "/opt/kafka/bin/kafka-console-producer.sh",
                                   "--bootstrap-server", "127.0.0.1:9092", "--topic", topic],
                                  input="isolated-test-record\n", capture_output=True, text=True, timeout=30)
        self.assertEqual(producer.returncode, 0, producer.stderr)
        after = self.cli("kafka-offsets", *options, "--since", before["checkpointId"])
        self.assertEqual(after["comparison"]["totalAdvance"], 1, after)
        partition = after["comparison"]["partitionAdvances"].index(1)
        sampled = self.cli("kafka-offsets", *options, "--since", before["checkpointId"], "--record-partition", str(partition))
        self.assertEqual(sampled["recordSample"]["offsets"], [0], sampled)
        self.assertEqual(sampled["recordSample"]["status"], "complete", sampled)
        self.assertNotIn("isolated-test-record", json.dumps(sampled))

    @unittest.skipUnless(os.getenv("INJECTOR_TEST_JAVA"), "set INJECTOR_TEST_JAVA for the Gradle build")
    def test_compose_boot_jar_rebuilds_image_after_source_change(self):
        build = self.project / "java build"
        wrapper = build / "gradle/wrapper"
        wrapper.mkdir(parents=True)
        for name in ("gradle-wrapper.jar", "gradle-wrapper.properties"):
            shutil.copyfile(ROOT / "verifier" / name, wrapper / name)
        (build / "settings.gradle").write_text(
            "rootProject.name = 'probe'\ninclude 'platform:app', 'unused'\n", encoding="utf-8")
        (build / "gradle.properties").write_text("org.gradle.configureondemand=true\n", encoding="utf-8")
        app = build / "platform/app"
        app.mkdir(parents=True)
        unused = build / "unused"
        unused.mkdir()
        (unused / "build.gradle").write_text("throw new GradleException('unrelated project configured')\n", encoding="utf-8")
        script = app / "build.gradle"
        script.write_text("""
tasks.register('bootJar', Jar) {
    archiveFileName = 'probe-1.0.jar'
    destinationDirectory = layout.buildDirectory.dir('libs')
    from('revision.txt')
}
""", encoding="utf-8")
        revision = app / "revision.txt"
        revision.write_text("before", encoding="utf-8")
        jar = app / "build/libs/probe-1.0.jar"
        (build / "Dockerfile").write_text(
            "FROM docker.io/library/busybox:1.37.0\nADD platform/app/build/libs/probe-*.jar /app.jar\n"
            'CMD ["sleep", "600"]\n', encoding="utf-8")
        image = f"localhost/injector-boot-{uuid4().hex}:test"
        self.addCleanup(self.podman, "rmi", "--ignore", image)
        (self.project / "compose.json").write_text(json.dumps({"services": {"app": {
            "build": {"context": build.name}, "image": image,
            "healthcheck": {"test": ["CMD-SHELL", "test -s /app.jar"], "interval": "1s", "timeout": "1s", "retries": 1},
        }}}), encoding="utf-8")
        java_home = str(Path(os.environ["INJECTOR_TEST_JAVA"]).resolve().parent.parent)
        self.write_nodes(main={
            "execution": {"type": "compose", "file": "compose.json", "service": "app", "projectName": "acceptance",
                          "gradleBootJar": {"buildRoot": build.name, "task": ":platform:app:bootJar"}},
            "env": {"JAVA_HOME": java_home}, "dependencies": [], "endpoints": {},
            "readiness": {"type": "compose", "timeoutSeconds": 75},
        })
        args = ("--registry", str(self.registry), "--target", "main")
        resources = app / "src/main/resources"
        source = app / "src/main/java/Probe.java"
        source.parent.mkdir(parents=True)
        source.write_text('@Value("${region.service}")', encoding="utf-8")
        fallback = resources / "infra/VDC_KR/service.yml"
        fallback.parent.mkdir(parents=True)
        fallback.write_text("region.service: test", encoding="utf-8")
        (resources / "application.yml").write_text(
            "spring.config.import: classpath:infra/${_COUPANG_VDC:VDC_KR}/service.yml\n", encoding="utf-8")
        blocked = self.cli("check", *args, "--spring-vdc", "VDC_GLOBAL")
        self.assertEqual(blocked["status"], "blocked", blocked)
        self.assertEqual(blocked["springVdcChecks"]["VDC_GLOBAL"]["main"]["imports"][0]["status"], "missing")
        self.assertEqual(blocked["snapshotCapability"]["main"]["status"], "unknown")
        self.assertFalse(jar.exists())
        self.assertFalse((build / ".gradle").exists())
        destination = resources / "infra/VDC_GLOBAL/service.yml"
        destination.parent.mkdir(parents=True)
        destination.write_text("region.service: test", encoding="utf-8")
        fixed = self.cli("check", *args, "--spring-vdc", "VDC_KR", "--spring-vdc", "VDC_GLOBAL")
        self.assertEqual(fixed["status"], "ready", fixed)
        self.assertFalse((build / ".gradle").exists())
        checked = self.cli("check", *args)
        self.assertEqual(checked["status"], "ready", checked)
        self.assertFalse(jar.exists())
        session = self.start()

        def ready():
            status = self.wait(session, lambda item: item["status"] not in ACTIVE_START,
                               "Gradle Compose build did not finish", timeout=150)
            self.assertEqual(status["status"], "ready", status)
            container, = self.containers(session)
            digest = sha256(jar.read_bytes()).hexdigest()
            self.assertEqual(self.podman("exec", container, "sha256sum", "/app.jar")[0].split()[0], digest)
            return digest

        before = ready()
        revision.write_text("after", encoding="utf-8")
        self.cli("restart-target", "--session", session)
        self.assertNotEqual(ready(), before)
        with script.open("a", encoding="utf-8") as output:
            output.write("\ntasks.named('bootJar') { enabled = false }\n")
        self.cli("restart-target", "--session", session)
        status = self.wait(session, lambda item: item["status"] not in ACTIVE_START,
                           "failed Gradle Compose build did not finish", timeout=150)
        self.assertEqual(status["status"], "failed", status)
        self.assertEqual(status["error"]["code"], "gradle_build_failed", status)
        self.assertTrue(jar.is_file())
        self.assertEqual(self.containers(session), [])

    def test_port_conflict_then_cancel_live_compose_startup(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            self.write_compose(port, healthy=False)
            blocked = self.start()
            failure = self.finished(blocked)
            self.assertEqual(failure["status"], "failed", failure)
            self.assertEqual((failure["error"]["code"], failure["error"]["port"]), ("port_in_use", port))
            self.assertEqual(self.containers(blocked), [])
            listener.settimeout(2)
            connection, _ = listener.accept()
            with connection:
                connection.settimeout(2)
                self.assertEqual(connection.recv(1), b"")

        session = self.start()
        self.wait(session, lambda result: result["status"] not in ACTIVE_START
                  or result.get("nodes", {}).get("probe", {}).get("phase") == "waiting",
                  "Compose did not reach the active readiness wait")
        _, project = self.owned_project(session)
        result = self.cli("cancel", "--session", session)
        self.assertIn(result["status"], ("cancelling", "cancelled"), result)
        result = self.finished(session)
        self.assertEqual(result["status"], "cancelled", result)
        self.assertEqual(self.containers(session), [])
        self.reset(session)
        self.assertEqual(self.objects("volume", project), [])
        self.assertEqual(self.objects("network", project), [])


@unittest.skipUnless(os.getenv("INJECTOR_TEST_MCP") == "1", "set INJECTOR_TEST_MCP=1 to run stdio MCP")
class McpSandboxTest(SandboxFixture, unittest.IsolatedAsyncioTestCase):
    def stop_broker(self):
        result = self.cli("broker", "stop")
        self.assertEqual(result["status"], "stopped", result)

    async def test_broker_session_survives_stdio_disconnect_during_start(self):
        from mcp.client.session import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        port = free_port()
        target = process_variant(port)
        target["readiness"]["timeoutSeconds"] = 30
        command = target["execution"]["command"]
        command[-1] = (
            "from pathlib import Path\n"
            "import time\n"
            "while not Path('allow-ready').exists():\n"
            "    time.sleep(0.05)\n"
            "print('probe starting after release', flush=True)\n"
            + command[-1]
        )
        target["springConfig"] = {"resourceRoots": ["."], "sources": ["Probe.java"], "requireValueKeys": True}
        self.write_nodes(main=target)
        registry = json.loads(self.registry.read_bytes())
        registry["nodes"][0]["variants"]["global"] = {**target, "env": {"PROBE_VALUE": "GVDC"}}
        self.registry.write_text(json.dumps(registry), encoding="utf-8")
        (self.project / "Probe.java").write_text('@Value("${probe.url}")', encoding="utf-8")
        (self.project / "application.yml").write_text(
            "spring.config.import: classpath:${INJECTOR_TEST_PROFILE_FILE:probe.yml}\n", encoding="utf-8")
        scenario = self.project / "trace.json"
        scenario.write_text(json.dumps({"schemaVersion": 2, "name": "trace-probe", "targetEndpoint": "http",
                                        "request": {"method": "GET", "path": "/"},
                                        "trace": {"node": "main", "endpoint": "http", "app": "main",
                                                  "timeoutSeconds": 2,
                                                  "requiredEvents": [{"service": "main", "event": "http_request"}]},
                                        "stateChecks": [{"id": "initial", "when": "before", "node": "main",
                                                         "endpoint": "http", "path": "/", "expect": {"status": 404}}]}),
                            encoding="utf-8")
        self.assertEqual((await asyncio.to_thread(self.cli, "broker", "status"))["status"], "stopped")
        self.addCleanup(self.stop_broker)
        if os.name == "nt":
            # The Windows SDK can close the server's Job Object with the connection.
            broker = await asyncio.to_thread(self.cli, "broker", "start")
            self.assertEqual(broker["status"], "running", broker)
        params = StdioServerParameters(command=sys.executable, cwd=self.checkout, env=dict(os.environ),
                                       args=[str(self.entry), "sandbox", "mcp", "--registry", str(self.registry),
                                             "--scenario", str(scenario), "--default-scenario", str(scenario)])

        async def call(client, tool, **arguments):
            result = await asyncio.wait_for(client.call_tool("sandbox_" + tool, arguments), timeout=25)
            self.assertFalse(result.is_error, result)
            self.assertIsNotNone(result.structured_content, result)
            return result.structured_content

        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            initialized = await asyncio.wait_for(client.initialize(), timeout=15)
            self.assertIn("sandbox_capabilities(compact=true)", initialized.instructions)
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            self.assertTrue(tools["sandbox_status"].annotations.read_only_hint)
            self.assertTrue(tools["sandbox_storage"].annotations.read_only_hint)
            self.assertIsNone(tools["sandbox_reset"].annotations)
            catalog = await call(client, "capabilities", compact=True)
            self.assertEqual(catalog["profiles"], {"local": {"targets": ["main"]}})
            self.assertNotIn("nodes", catalog)
            scan = await call(client, "spring_values", sources=["Probe.java"])
            self.assertEqual(scan["springValues"]["references"][0]["key"], "probe.url")
            checked = await call(client, "check", target="main")
            self.assertEqual(checked["status"], "blocked", checked)
            self.assertEqual(checked["springConfig"]["main"]["imports"][0]["status"], "missing")
            (self.project / "probe.yml").write_text("probe.url: local\n", encoding="utf-8")
            matrix = await call(client, "check", target="main", spring_vdcs=["VDC_KR", "VDC_GLOBAL"])
            self.assertEqual(matrix["status"], "ready", matrix)
            self.assertEqual(set(matrix["springVdcChecks"]), {"VDC_KR", "VDC_GLOBAL"})
            checked = await call(client, "check", target="main")
            self.assertEqual(checked["status"], "ready", checked)
            started = await call(client, "start", target="main", request_id=uuid4().hex, wait_ms=50)
            self.assertIn(started["status"], ACTIVE_START, started)
            session = started["sessionId"]
            self.addCleanup(self.reset, session)
            self.assertEqual(started["nextAction"]["tool"], "sandbox_status")
            initial_broker = await asyncio.to_thread(self.cli, "broker", "status")
            self.assertEqual(initial_broker["status"], "running", initial_broker)

        broker = await asyncio.to_thread(self.cli, "broker", "status")
        self.assertEqual(broker["status"], "running", (broker, initial_broker))
        self.assertEqual(broker["pid"], initial_broker["pid"], broker)
        self.assertEqual(broker["runtime"]["launchSource"], "cli" if os.name == "nt" else "mcp", broker)
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await asyncio.wait_for(client.initialize(), timeout=15)
            pending = await call(client, "status", session=session, wait_ms=50, compact=True)
            self.assertIn(pending["status"], ACTIVE_START, pending)
            self.assertEqual(pending["nextAction"]["tool"], "sandbox_status")
            waiting = asyncio.create_task(call(client, "status", session=session, wait_ms=15000, compact=True))
            try:
                await asyncio.sleep(0.1)
                catalog = await asyncio.wait_for(call(client, "capabilities", compact=True), timeout=5)
                self.assertEqual(catalog["status"], "ready", catalog)
                self.assertFalse(waiting.done())
            finally:
                (self.project / "allow-ready").touch()
                status = await waiting
            self.assertEqual((status["sessionId"], status["attempt"], status["status"]),
                             (session, started["attempt"], "ready"), status)
            self.assertEqual(status["targetEndpoints"]["http"]["port"], port)
            self.assertNotIn("nodes", status)
            identity = status["sessionIdentity"]
            self.assertEqual(identity["processes"][0]["state"], "running")
            self.assertTrue(identity["processes"][0]["createdAt"])
            self.assertEqual(status["controlPlane"]["broker"]["pid"], broker["pid"])
            self.assertTrue(status["controlPlane"]["consistent"], status["controlPlane"])
            self.assertEqual(self.cli("status", "--session", session)["sessionIdentity"], identity)
            # Keep the stdio connection open while changing the source on disk.
            source = self.checkout / "injector_core" / "sandbox.py"
            original = source.read_bytes()
            try:
                source.write_bytes(original + b"\n# adapter drift\n")
                current = await call(client, "status", session=session)
                self.assertEqual(current["sessionIdentity"], identity)
                self.assertIn("stale_adapter", current["controlPlane"]["warnings"])
                self.assertIn("stale_broker", current["controlPlane"]["warnings"])
                for tool in ("list", "doctor"):
                    report = await call(client, tool)
                    row = next(item for item in report["sessions"] if item["sessionId"] == session)
                    self.assertEqual(row["sessionIdentity"], identity)
                    self.assertTrue(report["controlPlane"]["adapter"]["stale"])
            finally:
                source.write_bytes(original)
            opened = await call(client, "record_start", session=session, seconds=30)
            self.assertEqual(opened["status"], "recording", opened)
            active = await call(client, "record_status", session=session)
            self.assertEqual(active["recordingId"], opened["recordingId"])
            closed = await call(client, "record_stop", session=session, recording=opened["recordingId"])
            self.assertEqual((closed["status"], closed["recorded"]), ("complete", 0), closed)
            self.assertNotIn("suite", closed)
            page = await call(client, "logs", session=session, node="main", tail=True, limit=10, contains="PROBE", wait_ms=5000)
            self.assertIn("probe starting after release", [event["text"] for event in page["events"]])
            self.assertTrue(all("probe" in event["text"].lower() for event in page["events"]))
            continued = await call(client, "logs", session=session, node="main", cursor=page["cursor"], contains="PROBE")
            self.assertIn("cursor", continued, continued)
            self.assertEqual(continued["events"], [])
            status = await call(client, "status", session=session)
            self.assertEqual(status["health"]["main"]["status"], "ready", status)
            blocked = await call(client, "check", target="main", spring_sources=["Probe.java"])
            self.assertEqual(blocked["error"]["code"], "port_in_use", blocked)
            self.assertEqual(blocked["springValues"], scan["springValues"])
            self.assertEqual(blocked["error"]["portOwnership"]["owners"],
                             [{"sessionId": session, "node": "main", "runner": "process"}], blocked)
            rejected = await call(client, "verify", session=session, scenario=str(self.project / "unapproved.json"))
            self.assertEqual(rejected["error"]["code"], "scenario_not_approved", rejected)
            verification = await call(client, "verify", session=session, wait_ms=10000)
            self.assertEqual(verification["status"], "complete", verification)
            report = await call(client, "verifications", session=session, run=verification["runId"], wait_ms=10000)
            self.assertEqual(verification["report"], report["report"])
            self.assertEqual(report["status"], "complete", report)
            self.assertTrue(Path(report["report"]).is_file(), report)
            self.assertEqual(json.loads(Path(report["observation"]).read_bytes())["variants"], {"main": "local"})
            no_broker = await call(client, "kafka_offsets", session=session, node="main", topic="orders")
            self.assertEqual(no_broker["error"]["code"], "kafka_broker_unavailable", no_broker)
            incomplete = await call(client, "scenario_draft", session=session, run=verification["runId"])
            self.assertEqual(incomplete["error"]["code"], "scenario_draft_unavailable", incomplete)
            self.assertEqual(report["evidenceStatus"], "intact")
            Path(report["report"]).unlink()
            missing = await call(client, "verifications", session=session, run=verification["runId"])
            self.assertEqual(missing["verdict"], "INCONCLUSIVE", missing)
            self.assertEqual(missing["error"]["code"], "verification_evidence_invalid")
            switched = await call(client, "restart_target", session=session, variants=["main=global"], wait_ms=10000)
            self.assertEqual((switched["status"], switched["variants"]), ("ready", {"main": "global"}), switched)
            reused = await call(client, "reuse", target="main", variants=["main=global"], wait_ms=10000)
            self.assertEqual((reused["status"], reused["sessionId"], reused["reuseDecision"]),
                             ("ready", session, "target-restart"), reused)
            restored = await call(client, "reuse", target="main", wait_ms=10000)
            self.assertEqual((restored["status"], restored["sessionId"], restored["reuseDecision"]),
                             ("ready", session, "variant-switch"), restored)
            stop_request = uuid4().hex
            stopped = await call(client, "stop", session=session, wait_ms=0, request_id=stop_request)
            stopped = await call(client, "data_status", session=session, job=stopped["jobId"], wait_ms=10000)
            self.assertEqual(stopped["status"], "stopped", stopped)
            submitted = await call(client, "snapshot", session=session, name="mcp-seed", wait_ms=0,
                                   request_id=uuid4().hex)
            job = submitted["jobId"]
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await asyncio.wait_for(client.initialize(), timeout=15)
            captured = await call(client, "data_status", session=session, job=job, wait_ms=10000)
            self.assertEqual(captured["status"], "captured", captured)
            saved = captured["snapshotId"]
            self.assertIn(saved, [item["snapshotId"] for item in (await call(client, "snapshots", session=session))["snapshots"]])
            self.assertEqual((await call(client, "restore", session=session, snapshot=saved))["status"], "preview")
            self.assertEqual((await call(client, "restore", session=session, snapshot=saved, confirm=True))["status"], "restored")
            self.assertEqual((await call(client, "restart", session=session, wait_ms=10000))["status"], "ready")
            stale = await call(client, "stop", session=session, request_id=stop_request)
            self.assertEqual(stale["error"]["code"], "data_request_stale", stale)
            self.assertEqual((await call(client, "status", session=session))["status"], "ready")
            self.assertEqual((await call(client, "stop", session=session, abandon=True))["status"], "archived")
            self.assertFalse((await call(client, "list"))["sessions"])
            archived = await call(client, "list", include_archived=True)
            self.assertEqual(archived["sessions"][0]["sessionId"], session)
            self.assertEqual((await call(client, "reset", session=session))["status"], "preview")
            reset = await call(client, "reset", session=session, confirm=True, wait_ms=0, request_id=uuid4().hex)
            cleanup_job = reset["jobId"]
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await asyncio.wait_for(client.initialize(), timeout=15)
            reset = await call(client, "data_status", session=session, job=cleanup_job, wait_ms=10000)
            self.assertEqual((reset["status"], reset["jobStatus"]), ("reset", "complete"), reset)
            usage = await call(client, "storage", session=session)
            self.assertEqual(usage["sessionCount"], 1, usage)
            self.assertGreater(usage["categories"]["nodeLogs"], 0)
            self.assertGreater(usage["categories"]["snapshots"], 0)
            deadline = time.monotonic() + 10
            while True:
                preview = await call(client, "prune_logs", session=session)
                if preview["status"] == "preview" or time.monotonic() >= deadline:
                    break
                self.assertEqual(preview["error"]["code"], "log_prune_requires_stop", preview)
                await asyncio.sleep(0.1)
            self.assertEqual(preview["status"], "preview", preview)
            pruned = await call(client, "prune_logs", session=session, confirm=True, token=preview["previewToken"])
            self.assertEqual(pruned["status"], "pruned", pruned)
            stale = await call(client, "logs", session=session, node="main", cursor=page["cursor"], contains="PROBE")
            self.assertEqual(stale["error"]["code"], "invalid_cursor", stale)
            retained = await call(client, "storage", session=session)
            self.assertEqual(retained["categories"]["nodeLogs"], 0)
            self.assertEqual(retained["categories"]["snapshots"], usage["categories"]["snapshots"])
        self.assertEqual((await asyncio.to_thread(self.cli, "broker", "status"))["pid"], broker["pid"])
