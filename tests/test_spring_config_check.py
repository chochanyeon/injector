import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from injector_core import sandbox
from test_runtime import free_port, process_variant, write_registry


ROOT = Path(__file__).resolve().parents[1]


class SpringConfigCheckTests(unittest.TestCase):
    def test_additional_classpath_file_overrides_defaults_without_loading_profile_siblings(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            resources = root / "resources"
            region = resources / "infra/VDC_KR"
            region.mkdir(parents=True)
            (resources / "application.yml").write_text("region.key: ${absent}\n", encoding="utf-8")
            (region / "application.yml").write_text(
                "region.key: local-only-value\nspring.config.import: shared.properties\n", encoding="utf-8")
            (region / "shared.properties").write_text("region.other=ok\n", encoding="utf-8")
            (region / "application-local.yml").write_text(
                "spring.config.import: deliberately-missing.yml\n", encoding="utf-8")
            (root / "App.java").write_text('@Value("${region.key}") @Value("${region.other}")', encoding="utf-8")
            variant = process_variant(free_port())
            variant["springConfig"] = {"resourceRoots": ["resources"], "sources": ["App.java"],
                                       "requireValueKeys": True}
            variant["env"] = {"SPRING_PROFILES_ACTIVE": "local"}

            def check(location):
                variant["env"]["SPRING_CONFIG_ADDITIONAL_LOCATION"] = location
                write_registry(root, {"schemaVersion": "1.1", "nodes": [
                    {"id": "app", "kind": "application", "variants": {"local": variant}}],
                    "profiles": {"local": {"targets": ["app"], "selections": {"app": "local"}}}})
                report = sandbox.dispatch("check", registry=str(root / "registry.json"), target="app")
                self.assertNotIn("local-only-value", json.dumps(report))
                self.assertIn("springConfig", report, report)
                return report["springConfig"]["app"]

            exact = "classpath:/infra/VDC_KR/application.yml"
            checked = check(exact + ",optional:classpath:absent.yml")
            self.assertEqual(checked["status"], "checked", checked)
            self.assertEqual([item["status"] for item in checked["additionalLocations"]], ["found", "optional-missing"])
            self.assertIn("resources/infra/VDC_KR/shared.properties", checked["configFiles"])
            self.assertNotIn("resources/infra/VDC_KR/application-local.yml", checked["configFiles"])
            self.assertEqual(check("classpath:absent.yml")["additionalLocations"][0]["status"], "missing")
            for location in ("classpath:/infra/VDC_KR/", "classpath:/infra/*/application.yml", "classpath*:all.yml",
                             "file:resources/application.yml", "classpath:/../application.yml"):
                with self.subTest(location=location):
                    result = check(exact + "," + location)
                    self.assertEqual(result["additionalLocations"][1]["status"], "unverified")
                    self.assertEqual(result["status"], "blocked")

    def test_dependency_property_sources_satisfy_values_and_flag_dynamic_locations(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            app = root / "app/src/main/resources"
            shared = root / "shared/src/main/resources"
            app.mkdir(parents=True)
            shared.mkdir(parents=True)
            (app / "base.properties").write_text("base=private-default\n", encoding="utf-8")
            (shared / "pingpong-defaults.properties").write_text("ping.url=${base}\n", encoding="utf-8")
            (root / "App.java").write_text('@Value("${ping.url}")\n@Value("${base}")', encoding="utf-8")
            declaration = root / "shared/src/main/kotlin/Config.kt"
            declaration.parent.mkdir()
            declaration.write_text(
                '// @PropertySource("classpath:ignored.properties")\n'
                '@PropertySource(value = ["classpath:/pingpong-defaults.properties", "classpath:base.properties"])\n'
                '@PropertySource("classpath:absent.properties", ignoreResourceNotFound = true)', encoding="utf-8")
            variant = process_variant(free_port())
            variant["springConfig"] = {"resourceRoots": ["app/src/main/resources"],
                                       "sources": ["App.java", "shared/src/main"], "requireValueKeys": True}
            write_registry(root, {"schemaVersion": "1.1", "nodes": [
                {"id": "app", "kind": "application", "variants": {"local": variant}}],
                "profiles": {"local": {"targets": ["app"], "selections": {"app": "local"}}}})

            def check():
                report = sandbox.dispatch("check", registry=str(root / "registry.json"), target="app")
                self.assertIn("springConfig", report, report)
                self.assertNotIn("private-default", json.dumps(report))
                return report["springConfig"]["app"]

            result = check()
            self.assertEqual(result["status"], "checked", result)
            self.assertEqual(result["propertySources"][0]["path"], "shared/src/main/resources/pingpong-defaults.properties")
            self.assertEqual(result["propertySources"][2]["status"], "optional-missing")
            (shared / "pingpong-defaults.properties").write_text("ping.url=${absent}\n", encoding="utf-8")
            self.assertEqual(check()["missingValueReferences"]["references"][0]["key"], "ping.url")
            source = root / "App.java"
            source.write_text('\n'.join('@PropertySource("' + item + '")' for item in (
                "classpath*:base.properties", "classpath:*.properties", "classpath:${unknown}/base.properties",
                "classpath:absent.properties")), encoding="utf-8")
            result = check()
            self.assertEqual(result["status"], "blocked")
            self.assertEqual([entry["status"] for entry in result["propertySources"][:4]],
                             ["unverified", "unverified", "unverified", "missing"])

    def test_cli_checks_selected_vdc_before_boot_and_reports_missing_value_keys(self):
        with TemporaryDirectory() as folder:
            project = Path(folder).resolve()
            resources = project / "app/src/main/resources"
            source = project / "app/src/main/java/App.java"
            resources.mkdir(parents=True)
            source.parent.mkdir(parents=True)
            source.write_text('@Value("${region.required}")\n@Value("${ignored:default}")\n', encoding="utf-8")
            (resources / "application.yml").write_text(
                "spring.config.import: classpath:infra/${_COUPANG_VDC:${LOCAL_VDC:VDC_KR}}/region.yml\n"
                "---\nspring.config.activate.on-profile: offline\n"
                "spring.config.import: absent-for-other-profiles.yml\n", encoding="utf-8")
            (resources / "application-local.yml").write_text(
                "spring.config.import: optional:absent.yml\n", encoding="utf-8")
            for region, content in (("VDC_KR", "region.required: present"), ("VDC_GLOBAL", "region.other: present")):
                path = resources / "infra" / region / "region.yml"
                path.parent.mkdir(parents=True)
                path.write_text(content, encoding="utf-8")
            choice = process_variant(free_port())
            choice["springConfig"] = {
                "resourceRoots": ["app/src/main/resources"], "sources": ["app/src/main/java"],
                "requireValueKeys": True,
            }
            choice["env"] = {"SPRING_PROFILES_ACTIVE": "local"}
            data = {"schemaVersion": "1.1", "nodes": [
                {"id": "app", "kind": "application", "variants": {"local": choice}}],
                "profiles": {"local": {"targets": ["app"], "selections": {"app": "local"}}}}
            registry = project / "registry.json"

            def check(*flags):
                write_registry(project, data)
                process = subprocess.run([sys.executable, str(ROOT / "injector.py"), "sandbox", "check",
                                          "--target", "app", "--registry", str(registry), *flags],
                                         cwd=ROOT, capture_output=True, text=True, timeout=20)
                self.assertTrue(process.stdout, process.stderr)
                return process.returncode, json.loads(process.stdout)

            choice["env"]["_COUPANG_VDC"] = "VDC_MISSING"
            code, matrix = check("--spring-vdc", "VDC_KR", "--spring-vdc", "VDC_GLOBAL",
                                 "--spring-vdc", "VDC_MISSING")
            self.assertEqual(code, 1, matrix)
            regions = matrix["springVdcChecks"]
            self.assertEqual(regions["VDC_KR"]["app"]["status"], "checked")
            self.assertEqual(regions["VDC_GLOBAL"]["app"]["missingValueReferences"]["references"][0]["key"],
                             "region.required")
            self.assertEqual(regions["VDC_MISSING"]["app"]["imports"][0]["status"], "missing")
            self.assertEqual(regions["VDC_MISSING"]["app"]["imports"][0]["file"],
                             "app/src/main/resources/infra/VDC_MISSING/region.yml")
            self.assertNotIn("file", matrix["springConfig"]["app"]["imports"][0])
            self.assertEqual(matrix["springConfig"]["app"]["imports"][0]["status"], "missing")
            self.assertEqual(choice["env"]["_COUPANG_VDC"], "VDC_MISSING")
            from injector_core import spring_values
            with patch.object(spring_values, "_references", wraps=spring_values._references) as parse:
                sandbox.dispatch("check", registry=registry, target="app", spring_vdc=["VDC_KR", "VDC_GLOBAL"])
            self.assertEqual(parse.call_count, 1)
            code, blocked = check()
            self.assertEqual((code, blocked["status"]), (1, "blocked"), blocked)
            self.assertEqual([item["status"] for item in blocked["springConfig"]["app"]["imports"]],
                             ["missing", "optional-missing"])
            choice["env"]["_COUPANG_VDC"] = "VDC_GLOBAL"
            code, blocked = check()
            self.assertEqual(code, 1, blocked)
            report = blocked["springConfig"]["app"]
            self.assertEqual(report["imports"][0]["file"], "app/src/main/resources/infra/VDC_GLOBAL/region.yml")
            self.assertEqual(report["missingValueReferences"]["references"],
                             [{"path": "app/src/main/java/App.java", "line": 1, "key": "region.required", "hasDefault": False}])
            path.write_text("region.required: ${REVIEW_REGION_URL}", encoding="utf-8")
            code, unresolved = check()
            self.assertEqual(code, 1, unresolved)
            self.assertEqual(unresolved["springConfig"]["app"]["missingValueReferences"]["referenceCount"], 1)
            choice["env"]["REGION_REQUIRED"] = "from-the-environment"
            code, ready = check()
            self.assertEqual((code, ready["status"]), (0, "ready"), ready)
            self.assertNotIn("from-the-environment", json.dumps(ready))
            code, green = check("--spring-vdc", "VDC_KR", "--spring-vdc", "VDC_GLOBAL")
            self.assertEqual((code, green["status"]), (0, "ready"), green)
            self.assertTrue(all(group["app"]["status"] == "checked" for group in green["springVdcChecks"].values()))
            self.assertNotIn("from-the-environment", json.dumps(green))
            self.assertEqual(check("--spring-vdc", "../GLOBAL")[1]["error"]["code"], "invalid_spring_vdc")
            choice["execution"]["command"].append("-D_COUPANG_VDC=VDC_KR")
            code, pinned = check("--spring-vdc", "VDC_GLOBAL")
            self.assertEqual(code, 1, pinned)
            self.assertIn("spring_vdc_overridden", [item["code"] for item in
                          pinned["springVdcChecks"]["VDC_GLOBAL"]["app"]["issues"]])
            choice["execution"]["command"].pop()
            (resources / "application.yml").write_text(
                "spring.config.import: classpath:infra/$(_COUPANG_VDC:VDC_KR)/region.yml\n", encoding="utf-8")
            code, typo = check("--spring-vdc", "VDC_GLOBAL")
            self.assertEqual(code, 1, typo)
            self.assertIn("spring_import_placeholder_syntax", [issue["code"] for issue in
                          typo["springVdcChecks"]["VDC_GLOBAL"]["app"]["issues"]])
            self.assertFalse((project / ".local").exists())

            (resources / "application.yml").write_text("spring.config.import: vault://secret\n", encoding="utf-8")
            with patch.object(sandbox.runtime, "_podman", side_effect=AssertionError("Podman called for a process")):
                report = sandbox.dispatch("check", registry=registry, target="app")
            self.assertEqual(report["status"], "blocked", report)
            self.assertEqual(report["springConfig"]["app"]["imports"][0]["status"], "unverified")
