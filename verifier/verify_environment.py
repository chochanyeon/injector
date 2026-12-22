"""Run quick checks or build and verify the complete Injector test environment."""
import argparse
from datetime import datetime, timezone
from hashlib import sha512
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener, urlopen
from uuid import uuid4
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from injector_core.container_cli import compose_environment

VERIFIER = ROOT / "verifier"
SPRING_JAR = ROOT / "examples/spring-config/target/spring-config-probe-0.1.0.jar"
MAVEN_VERSION = "3.9.16"
MAVEN_SUM = ("ed41650d42485cfc243fad22158caf9cbb5dc408ce7a09ddb94dd42a019de929ca43065"
             "bfa450612cf12bf78b5cafa3884b96c090de326ff590448c933454af3")
PYTHON_TESTS = """
import os
import sys
import unittest

tests = unittest.defaultTestLoader.discover('tests', pattern=sys.argv[1])
result = unittest.TextTestRunner(verbosity=2).run(tests)
platform_skips = set()
if os.name != "nt":
    platform_skips.add("test_sandbox.SandboxTests.test_windows_state_read_retries_plain_permission_error")
    platform_skips.add("test_change_verification.ChangeVerificationTest.test_report_write_retries_a_transient_sharing_failure")
if os.name != "nt" and sys.platform != "darwin":
    platform_skips.add("test_hostnames.HostsTests.test_preview_apply_and_remove_preserve_original_bytes")
unexpected = [test.id() for test, _ in result.skipped if test.id() not in platform_skips]
for name in unexpected:
    print(f'Full verification requires this test: {name}', file=sys.stderr)
raise SystemExit(not result.testsRun or not result.wasSuccessful() or bool(unexpected))
"""


def _tool(name):
    path = shutil.which(name)
    if path is None:
        raise RuntimeError(f"Install {name} and put it on PATH.")
    return path


def _capture(arguments, env=None):
    return subprocess.check_output(arguments, cwd=ROOT, env=env, text=True, stderr=subprocess.STDOUT).strip()


class Verification:
    def __init__(self, output):
        self.output = output
        self.stages = []
        self.env = {name: value for name, value in os.environ.items() if not name.startswith("INJECTOR_TEST_")}
        self.env.update(GIT_TERMINAL_PROMPT="0", PYTHONUNBUFFERED="1")

    def stage(self, name, action):
        filename = name + ".log"
        result = {"id": name, "status": "FAIL", "log": filename}
        self.stages.append(result)
        print(f"Running {name}", file=sys.stderr, flush=True)
        with (self.output / filename).open("x", encoding="utf-8") as log:
            try:
                action(log)
            except subprocess.CalledProcessError as error:
                result["exitCode"] = error.returncode
                if error.output:
                    print(error.output, file=log)
                print(f"Command exit status {error.returncode}", file=log)
            except (OSError, RuntimeError) as error:
                print(error, file=log)
            except KeyboardInterrupt:
                result["status"] = "INTERRUPTED"
                raise
            else:
                result.update(status="PASS", exitCode=0)
        print(f"{result['status']} {name}", file=sys.stderr, flush=True)
        return result["status"] == "PASS"

    def command(self, name, arguments, *, cwd=ROOT, env=None):
        return self.stage(name, lambda log: subprocess.run(arguments, cwd=cwd, env=self.env if env is None else env,
                                                         stdout=log, stderr=subprocess.STDOUT, check=True,
                                                         creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0))

    def blocked(self, name, reason):
        self.stages.append({"id": name, "status": "NOT_RUN", "reason": reason})

    def check_prerequisites(self, log):
        if sys.version_info < (3, 10):
            raise RuntimeError("Use Python 3.10 or newer.")
        self.node = _tool("node")
        print(_capture([self.node, "--version"]), file=log)

    def preflight(self, log):
        self.check_prerequisites(log)
        git = _tool("git")
        if os.name == "nt":
            git_root = Path(_capture([git, "--exec-path"])).parents[2]
            self.bash = git_root / "bin/bash.exe"
            if not self.bash.is_file():
                raise RuntimeError("Install Git for Windows with Git Bash.")
        else:
            self.bash = _tool("bash")
        self.sandbox_preflight(log)

    def sandbox_preflight(self, log):
        if sys.version_info < (3, 11):
            raise RuntimeError("Use Python 3.11 or newer for STDIO MCP.")
        self.container_cli = _tool("podman")
        java_home = self.env.get("JAVA_HOME")
        if not java_home:
            settings = _capture([_tool("java"), "-XshowSettings:properties", "-version"])
            match = re.search(r"^\s*java\.home = (.+)$", settings, flags=re.MULTILINE)
            if not match:
                raise RuntimeError("Set JAVA_HOME to a JDK 17 or newer.")
            java_home = match[1].strip()
        java_bin = Path(java_home) / "bin"
        suffix = ".exe" if os.name == "nt" else ""
        self.java = java_bin / ("java" + suffix)
        javac = java_bin / ("javac" + suffix)
        if not (self.java.is_file() and javac.is_file()):
            raise RuntimeError("Set JAVA_HOME to a JDK with java and javac.")
        version = _capture([javac, "-version"])
        match = re.search(r"javac (\d+)", version)
        if not match or int(match[1]) < 17:
            raise RuntimeError("Use JDK 17 or newer.")
        self.env.update(JAVA_HOME=str(java_bin.parent), PATH=str(java_bin) + os.pathsep + self.env.get("PATH", ""))
        compose_env = compose_environment(self.env)
        for details in (version, _capture([self.container_cli, "compose", "version"], compose_env)):
            print(details, file=log)
        if _capture([self.container_cli, "info", "--format", "{{.Host.OS}}"], self.env) != "linux":
            raise RuntimeError("Start Podman with a Linux machine.")

    def local_sandbox_preflight(self, log):
        if find_spec("mcp") is None:
            raise RuntimeError("Install requirements-mcp.txt into this Python environment.")
        self.sandbox_preflight(log)

    def maven(self, log):
        self.mvn = shutil.which("mvn")
        if self.mvn:
            print(self.mvn, file=log)
            return
        package = f"apache-maven-{MAVEN_VERSION}"
        file = f"{package}-bin.zip"
        address = f"https://archive.apache.org/dist/maven/maven-3/{MAVEN_VERSION}/binaries/{file}"
        with urlopen(address, timeout=60) as response:
            content = response.read(16 * 1024 * 1024)
        if sha512(content).hexdigest() != MAVEN_SUM:
            raise RuntimeError(f"Maven {MAVEN_VERSION} download checksum did not match.")
        archive = self.output / file
        archive.write_bytes(content)
        with ZipFile(archive) as distribution:
            distribution.extractall(self.output)
        bin_dir = self.output / package / "bin"
        self.mvn = bin_dir / ("mvn.cmd" if os.name == "nt" else "mvn")
        if os.name != "nt":
            self.mvn.chmod(0o755)
        print(f"Verified and extracted {file}", file=log)

    def sandbox_tests(self, python):
        env = dict(self.env, INJECTOR_TEST_JAVA=str(self.java), INJECTOR_TEST_PODMAN="1", INJECTOR_TEST_MCP="1")
        self.command("sandbox-tests", [python, "-c", PYTHON_TESTS, "test_sandbox*.py"], env=env)

    def python_tests(self, python):
        project = f"injector-test-{uuid4().hex[:12]}"
        compose = [self.container_cli, "compose", "-p", project, "-f", "examples/demo/docker/prepare-compose.yaml"]
        compose_env = compose_environment(self.env)

        def start_vault(log):
            subprocess.run([*compose, "run", "-d", "--rm", "--no-deps", "--name", project,
                            "--publish", "127.0.0.1::8080", "vault-mock"],
                           cwd=ROOT, env=compose_env, stdout=log, stderr=subprocess.STDOUT, check=True)
            address = _capture([self.container_cli, "port", project, "8080/tcp"], self.env)
            if not re.fullmatch(r"127\.0\.0\.1:\d+", address):
                raise RuntimeError("Could not identify WireMock's isolated listener.")
            url = "http://" + address
            opener = build_opener(ProxyHandler({}))
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                try:
                    with opener.open(url + "/__admin/health", timeout=2):
                        self.env["INJECTOR_TEST_VAULT_URL"] = url
                        print(f"WireMock ready at {url}", file=log)
                        return
                except OSError:
                    time.sleep(0.5)
            raise RuntimeError("WireMock Vault did not become ready.")

        try:
            if self.stage("vault-start", start_vault):
                self.env.update(INJECTOR_TEST_SHOP="1", INJECTOR_TEST_JAVA=str(self.java),
                                INJECTOR_TEST_SPRING_JAR=str(SPRING_JAR), INJECTOR_TEST_REPORTS=str(self.output),
                                INJECTOR_TEST_PODMAN="1", INJECTOR_TEST_MCP="1")
                self.command("python-tests", [python, "-c", PYTHON_TESTS, "test*.py"])
            else:
                self.blocked("python-tests", "WireMock Vault did not start")
                self.sandbox_tests(python)
        finally:
            self.command("vault-cleanup", [*compose, "down", "--remove-orphans"], env=compose_env)

    def frontend_tests(self):
        self.command("web-tests", [self.node, "--test", "tests/test_web_app.js"])
        if sys.platform == "darwin":
            self.command("macos-launcher", ["sh", "tests/check_macos_launcher.sh"])

    def check(self):
        if self.stage("preflight", self.check_prerequisites):
            self.command("python-tests", [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"])
            self.frontend_tests()

    def run(self):
        if not self.stage("preflight", self.preflight):
            return
        python = self.output / ("python/Scripts/python.exe" if os.name == "nt" else "python/bin/python")
        python_ready = self.command("python-env", [sys.executable, "-m", "venv", self.output / "python"])
        if python_ready:
            python_ready = self.command("python-dependencies", [python, "-m", "pip", "install", "--no-input",
                                                                "--disable-pip-version-check", "-r", "requirements-mcp.txt"])
        spring_ready = self.stage("maven", self.maven)
        if spring_ready:
            spring_ready = self.command("spring-build", [self.mvn, "-B", "-ntp", "-f", "examples/spring-config/pom.xml", "package"])
        gradle = [self.bash, "./gradlew", "--console=plain"]
        shop_ready = self.command("shop-build", [*gradle, "-p", "../examples/demo/monorepo", "installDist"], cwd=VERIFIER)
        self.frontend_tests()
        if python_ready and spring_ready and shop_ready:
            self.python_tests(python)
        else:
            self.blocked("python-tests", "Python dependencies, Spring build, or shop build failed")
            if python_ready:
                self.sandbox_tests(python)

        baseline = "-Pbaseline.path=" + (self.output / "jvm-baseline.json").as_posix()
        if os.name == "nt" and not str(VERIFIER).isascii():
            # The Windows Java launcher reads Gradle worker argument files in the native code page.
            gradle.append("-Dfile.encoding=COMPAT")
        if self.command("jvm-record", [*gradle, "test", "-Pverify.mode=record", baseline], cwd=VERIFIER):
            self.command("jvm-verify", [*gradle, "test", "--rerun-tasks", "-Pverify.mode=verify", baseline], cwd=VERIFIER)
        else:
            self.blocked("jvm-verify", "JVM baseline recording failed")
        self.command("jvm-worktrees", [self.bash, "src/test/scripts/integration.sh"], cwd=VERIFIER)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=("check", "sandbox", "verify"), default="verify",
                        help="check for quick tests, sandbox for live Podman and MCP, or verify for the full environment")
    parser.add_argument("--output", type=Path, help="new directory for logs and evidence")
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    prefix = "full-tests" if args.mode == "verify" else args.mode + "-tests"
    output = (args.output or ROOT / ".local" / f"{prefix}-{stamp}-{uuid4().hex[:6]}").resolve()
    try:
        output.mkdir(parents=True)
    except OSError as error:
        parser.exit(2, f"Could not create a new evidence directory: {error}\n")
    print(f"Evidence directory {output}", file=sys.stderr, flush=True)
    verification = Verification(output)
    exit_code = 1
    try:
        if args.mode == "check":
            verification.check()
        elif args.mode == "sandbox":
            if verification.stage("preflight", verification.local_sandbox_preflight):
                verification.sandbox_tests(sys.executable)
        else:
            verification.run()
        exit_code = int(any(stage["status"] != "PASS" for stage in verification.stages))
    except KeyboardInterrupt:
        exit_code = 130
    finally:
        report = {"schemaVersion": 1, "mode": args.mode, "verdict": "PASS" if exit_code == 0 else "FAIL", "exitCode": exit_code,
                  "stages": verification.stages, "report": str(output / "report.json")}
        evidence = output / "shop-suite/report.json"
        if evidence.is_file():
            report["shopSuite"] = evidence.relative_to(output).as_posix()
        content = json.dumps(report, indent=2) + "\n"
        (output / "report.json").write_text(content, encoding="utf-8")
        print(content, end="")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
