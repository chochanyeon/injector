import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from injector_core.registration import inspect_draft, run_registration
from injector_core.registry import RegistryError
from injector_core.runtime import select_plan


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "launch.txt").write_text("orders\ncatalog\norders uses catalog\n", encoding="utf-8")
        self.draft = {"draftVersion": "0.1", "status": "draft",
                      "scope": {"profile": "local", "targets": ["orders"]},
                      "nodes": [], "dependencies": [], "nameMappings": [], "findings": [],
                      "startupOrder": ["catalog", "orders"], "evidence": []}
        for line, (name, port) in enumerate((("orders", 19081), ("catalog", 19082)), 1):
            self.draft["nodes"].append({"id": name, "kind": "application", "repoPath": ".",
                "execution": {"mode": "process", "command": ["node", name + ".js"], "workingDirectory": "."},
                "readiness": {"type": "http", "endpoint": "http", "path": "/", "timeoutSeconds": 10},
                "endpoints": [{"id": "http", "protocol": "http", "bind": {"host": "127.0.0.1", "port": port},
                    "addresses": [{"from": "host", "host": "127.0.0.1", "port": port, "scheme": "http"}]}]})
            self.evidence("/nodes/" + str(line - 1), line)
        self.draft["dependencies"].append({"from": "orders", "to": "catalog", "endpoint": "http",
            "injections": [{"channel": "environment", "key": "CATALOG_URL",
                            "source": {"node": "catalog", "endpoint": "http", "from": "host", "component": "url"}}]})
        self.evidence("/dependencies/0", 3)
        self.output = self.root / "candidate.json"

    def evidence(self, field, line):
        self.draft["evidence"].append({"field": field, "status": "observed",
                                       "locations": [{"path": "launch.txt", "line": line}]})

    def convert(self):
        path = self.root / "draft.json"
        path.write_text(json.dumps(self.draft), encoding="utf-8")
        return run_registration("draft-convert", path, self.root, self.output)

    def test_converts_verified_graph_and_preserves_existing_registry(self):
        self.assertFalse(inspect_draft(self.draft)["blockers"])
        self.assertEqual(self.convert()["order"], ["catalog", "orders"])
        original = self.output.read_bytes()
        data, plan = select_plan(self.root, "orders", "local", registry=self.output)
        self.assertEqual(plan["order"], ["catalog", "orders"])
        self.assertEqual(data["nodes"][0]["variants"]["local"]["injections"][0]["source"]["context"], "host")
        with self.assertRaisesRegex(RegistryError, "already exists"):
            self.convert()
        self.assertEqual(self.output.read_bytes(), original)

    def test_central_registry_retains_source_and_supports_worktree_override(self):
        from injector_core.registry import source_project

        with TemporaryDirectory() as directory:
            settings = Path(directory).resolve()
            self.output = settings / "candidate.json"
            self.convert()
            self.assertEqual(source_project(registry=self.output), self.root)
            data, plan = select_plan(source_project(registry=self.output), "orders", "local", registry=self.output)
            self.assertEqual(plan["order"], ["catalog", "orders"])
            self.assertEqual(data["projectRoot"], str(self.root))
            alternate = settings / "worktree"
            alternate.mkdir()
            self.assertEqual(source_project(alternate, registry=self.output), alternate)

    def test_incomplete_draft_remains_reviewable_without_creating_registry(self):
        self.draft["nodes"][0]["execution"] = None
        self.draft["findings"] = [{"id": "Q-01", "severity": "blocking", "field": "/nodes/0/execution"}]
        self.assertEqual(inspect_draft(self.draft)["blockers"], ["Q-01"])
        with self.assertRaisesRegex(RegistryError, "Q-01"):
            self.convert()
        self.draft["findings"].clear()
        with self.assertRaisesRegex(RegistryError, "nodes/0/execution: unresolved"):
            self.convert()
        self.assertFalse(self.output.exists())

    def test_scaffolds_a_gradle_headless_variant_with_the_reviewed_settings(self):
        execution = self.draft["nodes"][0]["execution"] = {
            "mode": "intellij", "projectPath": ".", "module": "orders.main", "mainClass": "Orders",
            "workingDirectory": "apps/orders", "environment": {"SPRING_PROFILES_ACTIVE": "test"},
            "vmProperties": {"probe.enabled": "true"}, "springProperties": {"probe.flag": "active"},
            "gradleBootJar": {"buildRoot": ".", "task": ":services:orders:bootJar"},
        }
        self.evidence("/nodes/0/execution/gradleBootJar", 1)
        self.assertEqual(self.convert()["order"], ["catalog", "orders"])
        data, plan = select_plan(self.root, "orders", "local", registry=self.output)
        self.assertEqual(plan["steps"][-1]["runner"], "intellij")
        variants = data["nodes"][0]["variants"]
        self.assertEqual(variants["headless"]["execution"], {
            "type": "process", "workingDirectory": "apps/orders", "gradleBootJar": execution["gradleBootJar"],
        })
        self.assertEqual({key: value for key, value in variants["headless"].items() if key != "execution"},
                         {key: value for key, value in variants["local"].items() if key != "execution"})
        _, selected = select_plan(self.root, "orders", "local", registry=self.output, variants={"orders": "headless"})
        self.assertEqual(selected["steps"][-1]["runner"], "process")

    def test_converts_reviewed_gradle_compose_execution(self):
        boot = {"buildRoot": "apps", "task": ":orders:bootJar"}
        self.draft["nodes"][0]["execution"] = {
            "mode": "compose", "file": "compose.yaml", "service": "orders", "projectName": "orders",
            "gradleBootJar": boot,
        }
        self.evidence("/nodes/0/execution/gradleBootJar", 1)
        self.convert()
        data, _ = select_plan(self.root, "orders", "local", registry=self.output)
        variants = data["nodes"][0]["variants"]
        self.assertEqual(variants["local"]["execution"]["gradleBootJar"], boot)
        self.assertEqual(set(variants), {"local"})

    def test_rejects_missing_evidence_cycle_and_host_collision(self):
        edge_evidence = self.draft["evidence"].pop()
        with self.assertRaisesRegex(RegistryError, "missing evidence"):
            self.convert()
        self.draft["evidence"].append(edge_evidence)
        self.draft["dependencies"].append({"from": "catalog", "to": "orders", "endpoint": None, "injections": []})
        self.evidence("/dependencies/1", 3)
        with self.assertRaisesRegex(RegistryError, "dependency cycle"):
            self.convert()
        self.draft["dependencies"].pop()
        self.draft["evidence"].pop()
        self.draft["nodes"][1]["endpoints"][0]["addresses"][0]["port"] = 19081
        with self.assertRaisesRegex(RegistryError, "host port conflicts"):
            self.convert()
        self.assertFalse(self.output.exists())

    def test_invalid_output_encoding_does_not_create_candidate(self):
        self.draft["nodes"][0]["execution"]["environment"] = {"LOCAL_NOTE": "\ud800"}
        with self.assertRaises(UnicodeEncodeError):
            self.convert()
        self.assertFalse(self.output.exists())
