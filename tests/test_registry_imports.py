import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.request import urlopen

from injector_core.planning import validate_plans
from injector_core.registry import RegistryError, load_registry
from injector_core.runtime import prepare, select_plan, stop
from test_runtime import free_port, process_variant


def write_registry(path, project, target, nodes, imports=None, *, profile_name="daily", version="1.0"):
    path.parent.mkdir(parents=True, exist_ok=True)
    profile = {"targets": [target] if target else [], "selections": {node["id"]: "local" for node in nodes}}
    path.write_text(json.dumps({"schemaVersion": version, "projectRoot": str(project), "nodes": nodes,
                                "profiles": {profile_name: profile}, "imports": imports or {}}), encoding="utf-8")


def node(name, variant):
    return {"id": name, "kind": "application", "variants": {"local": variant}}


def inject(source, key="PROBE_VALUE"):
    return {"channel": "environment", "key": key, "source": {"node": source, "endpoint": "http",
            "context": "host", "component": "url"}}


class RegistryImportsTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.platform = self.base / "platform source"
        self.catalog = self.base / "catalog source"
        self.platform.mkdir()
        self.catalog.mkdir()
        self.root_file = self.base / "settings/platform/registry.json"
        self.catalog_file = self.base / "settings/catalog/settings.json"
        self.platform_port, self.catalog_port, self.cache_port = (free_port() for _ in range(3))

    def test_imported_fixture_uses_declaring_registry_and_own_checkout(self):
        catalog = process_variant(self.catalog_port)
        catalog["execution"]["fixtureManifest"] = "samples/files.json"
        catalog["execution"]["command"][-1] = (
            "from pathlib import Path; assert Path('.injector-local/redis').exists(); "
            + catalog["execution"]["command"][-1])
        write_registry(self.catalog_file, self.catalog, "catalog-app", [node("catalog-app", catalog)], version="1.1")
        samples = self.catalog_file.parent / "samples"
        samples.mkdir()
        (samples / "redis.sample").write_text("local", encoding="utf-8")
        (samples / "files.json").write_text(json.dumps({"schemaVersion": 1, "files": [
            {"path": ".injector-local/redis", "template": "redis.sample"}]}), encoding="utf-8")
        platform = process_variant(self.platform_port, ["catalog"])
        write_registry(self.root_file, self.platform, "platform", [node("platform", platform)],
                       {"catalog": {"registry": "../catalog/settings.json", "target": "catalog-app", "profile": "daily"}})
        destination = self.catalog / ".injector-local/redis"
        try:
            for expected in ("local", "custom"):
                prepare(self.platform, "platform", registry=self.root_file)
                self.assertEqual(destination.read_text(encoding="utf-8"), expected)
                self.assertFalse((self.platform / ".injector-local/redis").exists())
                destination.write_text("custom", encoding="utf-8")
        finally:
            stop(self.platform, registry=self.root_file)

    def test_dfs_starts_shared_import_once_and_keeps_its_checkout_and_settings(self):
        cache = process_variant(self.cache_port)
        catalog = process_variant(self.catalog_port, ["cache"])
        # An imported process reads from its own working directory and its own profile override.
        (self.catalog / "checkout-marker").write_text("catalog source", encoding="utf-8")
        catalog["execution"]["command"][-1] = (
            "from pathlib import Path; assert Path('checkout-marker').is_file(); "
            + catalog["execution"]["command"][-1]
        )
        catalog_node = node("catalog-app", catalog)
        catalog_node["profileOverrides"] = {"serve": {"env": {"PROBE_VALUE": "catalog settings"}}}
        write_registry(self.catalog_file, self.catalog, "catalog-app", [catalog_node, node("cache", cache)],
                       profile_name="serve")
        platform = process_variant(self.platform_port, ["catalog", "backup"])
        platform["injections"] = [inject("backup")]
        platform_node = node("platform", platform)
        platform_node["variants"]["mock"] = process_variant(self.platform_port)
        link = {"registry": "../catalog/settings.json", "target": "catalog-app", "profile": "serve"}
        write_registry(self.root_file, self.platform, "platform", [platform_node],
                       {"catalog": link, "backup": link})

        validate_plans(load_registry(self.platform, registry=self.root_file))
        _, plan = select_plan(self.platform, "platform", registry=self.root_file)
        self.assertEqual(plan["order"], ["catalog.cache", "catalog", "platform"])
        self.assertEqual(plan["steps"][-1]["dependencies"], ["catalog"])
        self.assertEqual(plan["steps"][1]["sourceProject"], str(self.catalog))
        _, mock = select_plan(self.platform, "platform", registry=self.root_file, variants={"platform": "mock"})
        self.assertEqual(mock["order"], ["platform"])
        events = []
        try:
            prepare(self.platform, "platform", registry=self.root_file)
            with urlopen(f"http://127.0.0.1:{self.catalog_port}", timeout=3) as response:
                self.assertEqual(response.read(), b"catalog settings")
            with urlopen(f"http://127.0.0.1:{self.platform_port}", timeout=3) as response:
                self.assertEqual(response.read(), f"http://127.0.0.1:{self.catalog_port}/".encode())
        finally:
            stop(self.platform, events.append, registry=self.root_file)
        self.assertEqual([event["node"] for event in events if event["phase"] == "stopped"],
                         ["platform", "catalog", "catalog.cache"])

    def test_cross_registry_cycle_is_reported_before_start(self):
        write_registry(self.catalog_file, self.catalog, "catalog-app",
                       [node("catalog-app", process_variant(self.catalog_port, ["platform-link"]))],
                       {"platform-link": {"registry": "../platform/registry.json", "target": "platform"}})
        write_registry(self.root_file, self.platform, "platform",
                       [node("platform", process_variant(self.platform_port, ["catalog"]))],
                       {"catalog": {"registry": "../catalog/settings.json", "target": "catalog-app"}})
        with self.assertRaisesRegex(RegistryError, "dependency cycle: platform -> catalog -> platform"):
            prepare(self.platform, "platform", registry=self.root_file)
        self.assertFalse((self.root_file.parent / ".local").exists())

    def test_discovery_can_import_infrastructure_without_an_application_target(self):
        cache = {**node("cache", process_variant(self.cache_port)), "kind": "infrastructure"}
        write_registry(self.catalog_file, self.catalog, None, [cache])
        platform = process_variant(self.platform_port)
        platform["discoveryDependencies"] = [{"node": "cache-link", "endpoint": "http", "mechanism": "SDK discovery"}]
        aliases = {"cache-link": {"registry": "../catalog/settings.json", "target": "cache"}}
        write_registry(self.root_file, self.platform, "platform", [node("platform", platform)], aliases)

        _, plan = select_plan(self.platform, "platform", registry=self.root_file)
        self.assertEqual(plan["order"], ["cache-link", "platform"])
        self.assertEqual(plan["steps"][-1]["discoveryDependencies"], platform["discoveryDependencies"])
        platform["discoveryDependencies"][0]["endpoint"] = "missing"
        write_registry(self.root_file, self.platform, "platform", [node("platform", platform)], aliases)
        with self.assertRaisesRegex(RegistryError, "unknown discovery endpoint on cache-link"):
            select_plan(self.platform, "platform", registry=self.root_file)
