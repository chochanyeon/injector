import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from injector_core import runtime, sandbox
from injector_core.registry import RegistryError, load_registry
from injector_core.registry_tools import migrate_ports, scaffold
from injector_core.resolution import resolve_node
from injector_core.spring_values import scan
from test_runtime import fixture, free_port, process_variant, write_registry


class RegistryToolsTests(unittest.TestCase):
    def test_local_auth_matrix_uses_reviewed_cases_and_real_session_owner(self):
        from injector_core.observation_contract import read_document

        example = Path(__file__).resolve().parents[1] / "examples/local-auth"
        matrix = json.loads((example / "matrix.json").read_bytes())
        files = {example / case["scenario"] for case in matrix["cases"]}
        self.assertEqual(files, set((example / "approved").glob("*.json")))
        self.assertEqual(len(files), len(matrix["cases"]))
        for case in matrix["cases"]:
            with self.subTest(case=case["name"]):
                scenario = read_document(example / case["scenario"], "scenario")
                self.assertEqual(scenario["name"], case["name"])
                choices = case.get("variants", {})
                _, plan = runtime.select_plan(example, matrix["target"], matrix["profile"], variants=choices)
                selected = {step["node"]: step for step in plan["steps"]}
                self.assertEqual(set(selected), {"gateway", "redis", "platform"})
                if case["name"].startswith("session-"):
                    self.assertEqual(selected["platform"]["variant"], "upstream")
                    self.assertIn("redis", selected["platform"]["dependencies"])
                else:
                    self.assertEqual(selected["platform"]["variant"], "stub")

    def test_local_contract_checks_resolved_configuration_without_printing_values(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            data["schemaVersion"] = "1.1"
            variant = data["nodes"][0]["variants"]["local"]
            variant["env"] = {"REGION": {"fromEnv": "SELECTED"}, "ENDPOINT": {"fromEnv": "TEST_URL"}}
            variant["localPolicy"] = {"envEquals": {"REGION": "local"}, "loopbackEndpoints": ["ENDPOINT"]}
            write_registry(root, data)
            registry = load_registry(root)
            for address in ("127.0.0.1", "::1", "http://127.0.0.1:18080", "https://[::1]:9000/catalog"):
                settings = resolve_node(registry, "dummy", "main", {"SELECTED": "local", "TEST_URL": address})
                self.assertEqual(settings.env["ENDPOINT"], address)
            for region, address in (("dev", "127.0.0.1"), ("local", "https://example.org/private"),
                                    ("local", "https://127.0.0.1@external.invalid"), ("local", "0.0.0.0"),
                                    ("local", "http://127.0.0.1:99999")):
                with self.subTest(region=region, address=address), self.assertRaises(RegistryError) as error:
                    resolve_node(registry, "dummy", "main", {"SELECTED": region, "TEST_URL": address})
                self.assertIn("localPolicy", str(error.exception))
                self.assertNotIn(address, str(error.exception))

    def test_redis_manifest_restores_missing_pair_and_preserves_user_values(self):
        manifest = Path(__file__).resolve().parents[1] / "examples/local-auth/fixtures.json"
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            sample = root / ".injector-local/redis/session.ips"
            variables = sample.with_suffix(".variables.json")
            self.assertEqual(len(scaffold(manifest, root)["files"]), 2)
            self.assertFalse(sample.exists())
            scaffold(manifest, root, apply=True)
            self.assertEqual(sample.read_text().strip(), "127.0.0.1")
            self.assertEqual(json.loads(variables.read_bytes()), {})
            variables.write_bytes(b'{"demo":"edited"}')
            sample.unlink()
            scaffold(manifest, root, apply=True)
            self.assertTrue(sample.is_file())
            self.assertEqual(variables.read_bytes(), b'{"demo":"edited"}')

    def test_inventory_and_preflight_share_cache_without_leaking_categories(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "Config.java").write_text('@Value("${region:VDC_KR}")', encoding="utf-8")
            cache = {}
            plain = scan(root, ["Config.java"], cache=cache)
            inventory = scan(root, ["Config.java"], cache=cache, inventory=True)
            self.assertEqual(inventory["counts"]["vdc-kr-default"], 1)
            self.assertNotIn("category", plain["references"][0])
            self.assertEqual(scan(root, ["Config.java"], cache=cache), plain)

    def test_inventory_keeps_late_module_keys_and_counts_overlapping_sources_once(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            for module, source in (("first", '@Value("${shared:private}")\n' * 201),
                                   ("second", '@Value("${region:VDC_KR}") @Value("${shared}")')):
                (root / module).mkdir()
                (root / module / "Config.java").write_text(source, encoding="utf-8")
            result = sandbox.dispatch("spring-values", project=root, inventory=True,
                                      spring_source=["first", "second", "second/Config.java"])
            report = result["springValues"]
            self.assertTrue(report["truncated"])
            self.assertEqual(report["referenceCount"], 203)
            self.assertEqual(report["keysByScope"]["first"]["other-default"], {"shared": 201})
            self.assertEqual(report["keysByScope"]["second"]["vdc-kr-default"], {"region": 1})
            self.assertEqual(report["keysByScope"]["second"]["required"], {"shared": 1})
            self.assertNotIn("private", json.dumps(report))

    def test_templates_and_migration_inventory_do_not_publish_values(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            data = fixture(root)
            data["schemaVersion"] = "1.1"
            choice = data["nodes"][0]["variants"]["local"]
            choice["vmProperties"] = {"javax.net.ssl.trustStore": {"envTemplate": "${FIXTURES}/${TEAM}/truststore"}}
            choice["springProperties"] = {"test.url": {"envTemplate": "https://${TEAM}.test"}}
            write_registry(root, data)
            settings = resolve_node(load_registry(root), "dummy", "main", {"FIXTURES": "/private", "TEAM": "testteam"})
            self.assertEqual(settings.vm_properties["javax.net.ssl.trustStore"], "/private/testteam/truststore")
            self.assertEqual(settings.spring_properties["test.url"], "https://testteam.test")
            self.assertNotIn("testteam", json.dumps(settings.describe()))
            self.assertIn("/private/testteam/truststore", settings.secret_values)
            for name, text in (("kr", '@Value("${vdc:VDC_KR}") @Value("${password:sensitive-default}")'),
                               ("other", r'@Value("\${region}") @Value("\${name:\${fallback:VDC_KR}}")')):
                (root / name).mkdir()
                (root / name / "Config.kt").write_text(text, encoding="utf-8")
            result = sandbox.dispatch("spring-values", project=root, spring_source=["kr", "other"], inventory=True)
            self.assertEqual(result["springValues"]["counts"], {"vdc-kr-default": 1, "required": 1, "other-default": 2})
            self.assertNotIn("sensitive-default", json.dumps(result))

    def test_scaffold_previews_and_preserves_edited_fixture(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            sample = root / "sample.txt"
            sample.write_text("sample", encoding="utf-8")
            manifest = root / "fixture.json"
            manifest.write_text(json.dumps({"schemaVersion": 1, "files": [
                {"path": ".injector-local/settings.txt", "template": "sample.txt"}]}), encoding="utf-8")
            preview = scaffold(manifest, root)
            self.assertEqual(preview["files"][0]["status"], "missing")
            self.assertFalse((root / ".injector-local").exists())
            self.assertEqual(scaffold(manifest, root, apply=True)["files"][0]["status"], "created")
            local = root / preview["files"][0]["path"]
            local.write_text("filled", encoding="utf-8")
            self.assertEqual(scaffold(manifest, root, apply=True)["files"][0]["status"], "existing")
            self.assertEqual(local.read_text(encoding="utf-8"), "filled")

    def test_migrate_ports_uses_compose_mapping_and_writes_a_separate_registry(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            port = free_port()
            choice = process_variant(port)
            choice["execution"] = {"type": "compose", "file": "compose.yml", "service": "app", "projectName": "test"}
            choice["endpoints"]["http"]["addresses"]["container"] = {"host": "app", "port": port}
            (root / "compose.yml").touch()
            data = {"schemaVersion": "1.0", "nodes": [
                {"id": "main", "kind": "application", "variants": {"local": choice}}],
                "profiles": {"local": {"targets": ["main"], "selections": {"main": "local"}}}}
            write_registry(root, data)
            registry = root / "registry.json"
            destination = root / "registry-converted.json"
            service = {"services": {"app": {"ports": [f"127.0.0.1:{port}:8080"]}}}
            with patch.object(runtime, "_podman", return_value=json.dumps(service)):
                result = migrate_ports(registry, "main", output=destination)
            self.assertEqual(result["status"], "converted", result)
            self.assertEqual(result["updates"][0]["to"], 8080)
            converted = json.loads(destination.read_bytes())["nodes"][0]["variants"]["local"]["endpoints"]["http"]
            self.assertEqual(converted["addresses"]["host"]["port"], port)
            self.assertEqual(converted["addresses"]["container"]["port"], 8080)
            self.assertEqual(json.loads(registry.read_bytes()), data)
