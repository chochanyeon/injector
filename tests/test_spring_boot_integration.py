"""Set INJECTOR_TEST_SPRING_JAR and INJECTOR_TEST_JAVA for the real Boot probe."""
import copy
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

from injector_core.registry import load_registry
from injector_core.rendering import render_node
from injector_core.sandbox import Session, dispatch
from test_runtime import free_port, process_variant

ROOT = Path(__file__).resolve().parents[1]
JAR = os.environ.get("INJECTOR_TEST_SPRING_JAR")
JAVA = os.environ.get("INJECTOR_TEST_JAVA")


@unittest.skipUnless(JAR and JAVA, "set the Spring probe jar and the real JDK java executable")
class SpringBootIntegrationTest(unittest.TestCase):
    def wait_for_sandbox(self, session, expected="ready", timeout=40):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = dispatch("status", session=session)
            if status["status"] not in ("starting", "queued", "cancelling"):
                self.assertEqual(status["status"], expected, status)
                return status
            time.sleep(0.1)
        self.fail(f"sandbox did not reach {expected}: {status}")

    def test_gradle_headless_builds_the_reviewed_module_and_launches_spring(self):
        with tempfile.TemporaryDirectory(prefix="headless Gradle ") as folder:
            root = Path(folder).resolve()
            build = root / "java build"
            module = build / "services/probe"
            module.mkdir(parents=True)
            (build / "settings.gradle").write_text(
                "rootProject.name = 'probe-root'\ninclude ':probe'\nproject(':probe').projectDir = file('services/probe')\n",
                encoding="utf-8")
            script = module / "build.gradle"
            script.write_text("""
tasks.register('bootJar') {
    def input = file(System.getenv('INJECTOR_TEST_SPRING_JAR'))
    ext.archiveFile = layout.buildDirectory.file('custom dist/boot-app.jar')
    inputs.file(input)
    outputs.file(archiveFile)
    outputs.upToDateWhen { !file('block-build').exists() }
    doLast {
        if (file('block-build').exists()) {
            println('blocking Gradle build')
            Thread.sleep(120_000)
        }
        def archive = archiveFile.get().asFile
        archive.parentFile.mkdirs()
        archive.bytes = input.bytes
    }
}
""", encoding="utf-8")
            data = load_registry(ROOT / "examples/spring-config", "local")
            variants = data["nodes"][0]["variants"]
            headless = variants["headless"] = copy.deepcopy(variants["real"])
            headless["execution"] = {"type": "process", "workingDirectory": "java build/services/probe",
                                     "gradleBootJar": {"buildRoot": "java build", "task": ":probe:bootJar"}}
            port = free_port()
            http = headless["endpoints"]["http"]
            http["bind"]["port"] = http["addresses"]["host"]["port"] = port
            headless["springProperties"]["server.port"] = port
            registry = root / "registry.json"
            registry.write_text(json.dumps(data), encoding="utf-8")
            inputs = {"registry": str(registry), "project": str(root), "target": "spring-probe",
                      "variant": ["spring-probe=headless"]}
            wrapper = build / "gradle/wrapper"
            output = module / "build/custom dist/boot-app.jar"
            with patch.dict(os.environ, {"JAVA_HOME": str(Path(JAVA).resolve().parent.parent),
                                         "INJECTOR_TEST_SPRING_JAR": str(Path(JAR).resolve()), "PROBE_SECRET": "test-only"}):
                missing = dispatch("check", **inputs)
                self.assertEqual(missing["error"]["code"], "gradle_wrapper_missing", missing)
                wrapper.mkdir(parents=True)
                for name in ("gradle-wrapper.jar", "gradle-wrapper.properties"):
                    shutil.copyfile(ROOT / "verifier" / name, wrapper / name)
                self.assertEqual(dispatch("check", **inputs)["status"], "ready")
                self.assertFalse(output.exists())
                session = dispatch("start", **inputs)["sessionId"]
                try:
                    self.wait_for_sandbox(session, timeout=120)
                    staged = Session(session).directory / "boot-spring-probe.jar"
                    self.assertEqual(staged.stat().st_size, output.stat().st_size)
                    with urlopen(f"http://127.0.0.1:{port}/probe", timeout=3) as response:
                        report = json.load(response)
                    self.assertTrue(report["secretMatchesEnvironment"] and report["yamlIsNotSystemProperty"])
                    self.assertEqual(report["vmOnly"], "value-from-vm-property")
                    dispatch("restart-target", session=session)
                    self.wait_for_sandbox(session, timeout=120)
                    self.assertEqual(dispatch("stop", session=session)["status"], "stopped")
                    self.assertFalse(staged.exists())
                finally:
                    dispatch("reset", session=session, confirm=True)
                (module / "block-build").touch()
                session = dispatch("start", **inputs)["sessionId"]
                try:
                    deadline = time.monotonic() + 90
                    while time.monotonic() < deadline:
                        logs = dispatch("logs", session=session, node="spring-probe", limit=50)
                        if "blocking Gradle build" in json.dumps(logs):
                            break
                        time.sleep(0.2)
                    else:
                        self.fail(f"Gradle build did not start for {session}")
                    dispatch("cancel", session=session)
                    self.wait_for_sandbox(session, expected="cancelled")
                    self.assertFalse((Session(session).directory / "boot-spring-probe.jar").exists())
                finally:
                    dispatch("reset", session=session, confirm=True)
                    (module / "block-build").unlink()
                with script.open("a", encoding="utf-8") as source:
                    source.write("\ntasks.named('bootJar') { enabled = false }\n")
                session = dispatch("start", **inputs)["sessionId"]
                try:
                    failed = self.wait_for_sandbox(session, expected="failed", timeout=120)
                    self.assertEqual(failed["error"]["code"], "gradle_build_failed", failed)
                    self.assertTrue(output.is_file())
                    logs = dispatch("logs", session=session, node="spring-probe")
                    self.assertIn("did not produce an archive", json.dumps(logs))
                finally:
                    dispatch("reset", session=session, confirm=True)

    def test_external_yaml_profile_and_vm_only_properties(self):
        data = copy.deepcopy(load_registry(ROOT / "examples/spring-config", "local"))
        with socket.socket() as address:
            address.bind(("127.0.0.1", 0))
            port = address.getsockname()[1]
        variant = data["nodes"][0]["variants"]["real"]
        variant["springProperties"]["server.port"] = port
        with tempfile.TemporaryDirectory(prefix="spring boot probe ") as directory:
            artifact = render_node(data, directory, "local", "spring-probe", environ={})
            self.assertIn("${PROBE_SECRET}", artifact.yaml_path.read_text(encoding="utf-8"))
            with (Path(directory) / "spring.log").open("w", encoding="utf-8") as log:
                process = subprocess.Popen([JAVA, *artifact.settings.jvm_arguments(), "-jar", str(Path(JAR).resolve())],
                                           cwd=directory, env={**os.environ, **artifact.settings.env,
                                                               "PROBE_SECRET": "integration-only-value"},
                                           stdout=log, stderr=subprocess.STDOUT)
                try:
                    deadline = time.monotonic() + 45
                    while True:
                        try:
                            with urlopen(f"http://127.0.0.1:{port}/probe", timeout=1) as response:
                                result = json.load(response)
                            break
                        except (URLError, TimeoutError):
                            if process.poll() is not None or time.monotonic() >= deadline:
                                self.fail("Spring Boot probe failed to become ready; inspect the build/runtime setup")
                            time.sleep(0.1)
                    self.assertEqual(result["message"], "value-from-generated-yaml")
                    self.assertEqual(result["vmOnly"], "value-from-vm-property")
                    self.assertEqual(result["labels"], ["local-a", "local-b"])
                    self.assertTrue(result["yamlIsNotSystemProperty"])
                    self.assertTrue(result["secretMatchesEnvironment"])
                    self.assertNotIn("integration-only-value", json.dumps(result))
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)

    def test_sandbox_java_uses_worktree_verifier_url_and_masks_applied_secret(self):
        with tempfile.TemporaryDirectory(prefix="sandbox Spring ") as directory:
            root = Path(directory).resolve()
            checkout = root / "selected checkout"
            checkout.mkdir()
            (checkout / "banner.txt").write_text("secret-redaction-probe ${probe.secret}\n", encoding="utf-8")
            data = load_registry(ROOT / "examples/spring-config", "local")
            data["projectRoot"] = "missing-default-checkout"
            target = data["nodes"][0]["variants"]["real"]
            target["execution"] = {"type": "process", "workingDirectory": ".", "command": [JAVA, "-jar", "app.jar"]}
            port = free_port()
            target["endpoints"]["http"]["bind"]["port"] = target["endpoints"]["http"]["addresses"]["host"]["port"] = port
            target["springProperties"].pop("probe.message")
            target["springProperties"].update({"server.port": port, "spring.banner.location": "file:banner.txt"})
            target["dependencies"] = ["facade"]
            target["injections"] = [{"channel": "springProperty", "key": "probe.message",
                                     "source": {"node": "facade", "endpoint": "http", "context": "host", "component": "url"}}]
            provider_port = free_port()
            provider = process_variant(provider_port)
            facade = {"execution": {"type": "alias", "targets": {"http": {"node": "backend", "endpoint": "http"}}},
                      "dependencies": ["backend"], "endpoints": provider["endpoints"],
                      "readiness": {"type": "dependencies"}}
            for name, variant in [("backend", provider), ("facade", facade)]:
                data["nodes"].append({"id": name, "kind": "infrastructure", "variants": {"real": variant}})
                data["profiles"]["local"]["selections"][name] = "real"
            data["nodes"][0]["variants"]["real"]["vmOptions"] = data.pop("defaults")["vmOptions"]
            registry = root / "run-settings.json"
            registry.write_text(json.dumps(data), encoding="utf-8")
            scenario = root / "probe.json"
            scenario.write_text(json.dumps({"schemaVersion": 1, "name": "probe", "targetEndpoint": "http",
                                            "dependency": "facade", "dependencyEndpoint": "http",
                                            "request": {"method": "GET", "path": "/probe"}, "requestFields": [],
                                            "responseFields": [], "targetFields": ["/message"]}), encoding="utf-8")
            inputs = {"registry": str(registry), "target": "spring-probe", "project": str(checkout),
                      "scenario": str(scenario)}
            secret = "runtime-only-test-secret"
            with patch.dict(os.environ, {"PROBE_SECRET": secret}):
                check = dispatch("check", **inputs)
                self.assertEqual(check["error"]["code"], "launch_artifact_missing", check)
                shutil.copyfile(JAR, checkout / "app.jar")
                check = dispatch("check", **inputs)
                self.assertEqual(check["status"], "ready", check)
                result = dispatch("start", **inputs)
            session = result["sessionId"]
            directory = Session(session).directory
            try:
                status = self.wait_for_sandbox(session)
                config = Path(status["springConfigs"]["spring-probe"])
                self.assertEqual(config.parent.parent, directory)
                original_yaml = config.read_bytes()
                self.assertEqual(status["result"]["project"], str(checkout))
                with urlopen(f"http://127.0.0.1:{port}/probe", timeout=3) as response:
                    report = json.load(response)
                self.assertTrue(report["secretMatchesEnvironment"] and report["yamlIsNotSystemProperty"])
                self.assertEqual(report["vmOnly"], "value-from-vm-property")
                self.assertNotEqual(urlsplit(report["message"]).port, provider_port)
                with urlopen(report["message"], timeout=3) as response:
                    self.assertEqual(response.read(), b"ready")
                self.assertTrue(config.is_file())
                logs = dispatch("logs", session=session, node="spring-probe")
                self.assertIn("secret-redaction-probe <redacted>", [entry["text"] for entry in logs["events"]])
                self.assertNotIn(secret, json.dumps(logs))

                new_secret = "runtime-only-restart-secret"
                with patch.dict(os.environ, {"PROBE_SECRET": new_secret}):
                    started = dispatch("restart-target", session=session)
                self.assertEqual(started["attempt"], 2, started)
                status = self.wait_for_sandbox(session)
                replacement = Path(status["springConfigs"]["spring-probe"])
                self.assertEqual(replacement.parent.parent, directory / "attempt-2")
                self.assertIn(secret.encode(), original_yaml)
                self.assertIn(new_secret.encode(), replacement.read_bytes())
                self.assertEqual(config.read_bytes(), original_yaml)
                previous = json.loads((directory / "outcome.json").read_bytes())
                self.assertEqual(previous["springConfigs"]["spring-probe"], str(config))
                with urlopen(f"http://127.0.0.1:{port}/probe", timeout=3) as response:
                    self.assertTrue(json.load(response)["secretMatchesEnvironment"])
                self.assertEqual(dispatch("stop", session=session)["status"], "stopped")
                self.assertEqual(config.read_bytes(), original_yaml)
                self.assertTrue(replacement.is_file())
                self.assertEqual(dispatch("reset", session=session)["status"], "preview")
                self.assertTrue(replacement.is_file())
            finally:
                self.assertEqual(dispatch("reset", session=session, confirm=True)["status"], "reset")
            self.assertFalse(config.exists())
            self.assertFalse(replacement.exists())
            self.assertTrue((directory / "outcome.json").is_file())


if __name__ == "__main__":
    unittest.main()
