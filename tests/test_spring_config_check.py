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
