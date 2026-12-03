from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/java-upgrade-review/scripts/review_evidence.py"


class JavaUpgradeReviewTests(unittest.TestCase):
    def run_helper(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)],
                              capture_output=True, text=True)

    @unittest.skipUnless(sys.version_info >= (3, 11), "catalog parsing uses tomllib")
    def test_gradle_tracks_bundle_request_and_configuration_lock_separately(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
            (root / "gradle").mkdir()
            (root / "app").mkdir()
            (root / "settings.gradle.kts").write_text('include(":app")\n', encoding="utf-8")
            (root / "app/build.gradle.kts").write_text(
                'implementation(libs.bundles.web.stack)\nimplementation(platform("example:stack-bom:7"))\n',
                encoding="utf-8")
            (root / "gradle/libs.versions.toml").write_text(
                '[versions]\ncore = { strictly = "[1.0, 3.0[", prefer = "1.5" }\n'
                '[libraries]\ncore-client = { module = "example:core", version.ref = "core" }\n'
                '[bundles]\nweb-stack = ["core-client"]\n', encoding="utf-8")
            (root / "app/gradle.lockfile").write_text(
                'example:core:2.1=compileClasspath, runtimeClasspath\n'
                'example:core-client:9.0=testRuntimeClasspath\n', encoding="utf-8")
            result = self.run_helper("gradle", "--root", root, "--scope", "app", "--coordinate", "example:core")

        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        evidence = json.loads(result.stdout)
        declarations = {entry["accessor"]: entry for entry in evidence["catalogDeclarations"]}
        self.assertEqual(declarations["libs.core.client"]["versionDeclaration"],
                         {"strictly": "[1.0, 3.0[", "prefer": "1.5"})
        self.assertEqual(declarations["libs.bundles.web.stack"]["members"], ["core-client"])
        self.assertEqual([(item["version"], item["configurations"]) for item in evidence["lockedVersions"]],
                         [("2.1", ["compileClasspath", "runtimeClasspath"])])
        counts = {item["literal"]: item["count"] for item in evidence["sourceCandidates"]["matches"]}
        self.assertEqual(counts["libs.bundles.web.stack"], 1)
        self.assertEqual(counts["platform"], 1)

    @unittest.skipUnless(sys.version_info >= (3, 11), "catalog parsing uses tomllib")
    def test_gradle_finds_plugin_alias_in_explicit_catalog(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
            (root / "gradle").mkdir()
            (root / "settings.gradle").write_text(
                "dependencyResolutionManagement { defaultLibrariesExtensionName = 'tools' }\n", encoding="utf-8")
            (root / "build.gradle").write_text("plugins { alias(tools.plugins.boot.app) }\n", encoding="utf-8")
            (root / "gradle/libs.versions.toml").write_text(
                '[plugins]\nboot_app = "org.springframework.boot:3.5.7"\n', encoding="utf-8")
            result = self.run_helper("gradle", "--root", root, "--scope", "build.gradle", "--plugin-id",
                                     "org.springframework.boot", "--catalog", "tools=gradle/libs.versions.toml")

        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        evidence = json.loads(result.stdout)
        declarations = [(entry["accessor"], entry["versionDeclaration"]) for entry in evidence["catalogDeclarations"]]
        self.assertEqual(declarations, [("tools.plugins.boot.app", "3.5.7")])
        self.assertEqual(evidence["lockedVersions"], [])
        candidates = {item["literal"]: item["locations"] for item in evidence["sourceCandidates"]["matches"]}
        self.assertEqual(candidates["tools.plugins.boot.app"][0]["path"], "build.gradle")
        self.assertEqual(candidates["defaultLibrariesExtensionName"][0]["path"], "settings.gradle")

    def test_locate_searches_scoped_json_and_reports_filtered_files(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
            scope = root / "example module"
            scope.mkdir()
            (scope / "settings.json").write_text('{"spring.profiles.active": "local"}\n', encoding="utf-8")
            (scope / "notes.txt").write_text("spring.profiles.active\n", encoding="utf-8")
            (root / "other.json").write_text('{"spring.profiles.active": "other"}\n', encoding="utf-8")
            result = self.run_helper("locate", "--root", root, "--scope", scope.name,
                                     "--literal", "spring.profiles.active")

        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        output = json.loads(result.stdout)
        self.assertEqual(output["filesFiltered"], 1)
        self.assertEqual(output["matches"][0]["count"], 1)
        self.assertEqual(output["matches"][0]["locations"][0]["path"], "example module/settings.json")

    def test_check_rejects_stale_anchor_and_unlinked_gap(self):
        original = {
            "schemaVersion": 1, "reviewedRevision": "test", "scopes": ["build.gradle"],
            "targets": [{"id": "app", "coordinate": "sample:library", "baseline": "1", "candidate": "2",
                         "versionBasis": "declared", "coverage": "partial", "coverageNote": "Publisher notes",
                         "sourceIds": ["notes"],
                         "locations": [{"path": "build.gradle", "line": 1, "literal": "sample:library:1"}]}],
            "sources": [{"id": "notes", "kind": "release", "reference": "release document", "detail": "v2"}],
            "findings": [{"title": "Check the declared version", "priority": "high", "applicability": "observed",
                          "action": "Review v2 notes", "targetIds": ["app"], "sourceIds": ["notes"],
                          "locations": [{"path": "build.gradle", "line": 1, "literal": "sample:library"}]}],
            "gaps": [{"targetIds": ["app"], "missing": "dependency graph", "impact": "transitive versions",
                      "next": "supply a prior graph report"}],
        }
        stale = deepcopy(original)
        stale["findings"][0]["locations"][0]["literal"] = "missing-symbol"
        unlinked = deepcopy(original)
        unlinked["gaps"] = []
        wrong_target = deepcopy(original)
        wrong_target["findings"][0]["targetIds"] = ["missing-target"]
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "build.gradle").write_text("implementation 'sample:library:1'\n", encoding="utf-8")
            path = root / "review.json"
            path.write_text(json.dumps(original), encoding="utf-8")
            result = self.run_helper("check", "--root", root, path)
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            for report, error in [(stale, "literal no longer matches"),
                                  (unlinked, "gap per target"), (wrong_target, "unknown target")]:
                with self.subTest(error=error):
                    path.write_text(json.dumps(report), encoding="utf-8")
                    result = self.run_helper("check", "--root", root, path)
                    self.assertEqual(result.returncode, 1, result.stderr or result.stdout)
                    self.assertIn(error, json.loads(result.stdout)["error"])
