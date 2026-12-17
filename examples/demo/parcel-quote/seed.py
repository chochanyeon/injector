"""Copy the public demo into a new Git checkout with a known buggy baseline."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import mkdtemp


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PRICING = Path("libs/pricing/src/main/java/demo/parcel/Pricing.java")


def run(command, cwd):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, errors="replace")
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or f"{command[0]} failed")
    return result.stdout.strip()


def java_home():
    home = os.environ.get("JAVA_HOME")
    suffix = ".exe" if os.name == "nt" else ""
    java = Path(home) / "bin" / ("java" + suffix) if home else shutil.which("java")
    hint = "Set JAVA_HOME to a JDK 17+ directory containing bin/java and bin/javac."
    if not java or not Path(java).is_file():
        raise RuntimeError(hint)
    probe = subprocess.run([java, "-XshowSettings:properties", "-version"], capture_output=True,
                           text=True, errors="replace", timeout=10)
    settings = dict(re.findall(r"^\s*(java\.home|java\.specification\.version) = (.+)$", probe.stderr, re.M))
    home = home or settings.get("java.home")
    version = settings.get("java.specification.version", "")
    if (probe.returncode or not home or not version.isdigit() or int(version) < 17
            or not (Path(home) / "bin" / ("javac" + suffix)).is_file()):
        raise RuntimeError(hint)
    return str(Path(home).resolve())


def injector(*args):
    try:
        return json.loads(run([sys.executable, str(ROOT / "injector.py"), *args], ROOT))
    except RuntimeError as failure:
        try:
            report = json.loads(str(failure))
        except json.JSONDecodeError:
            raise failure
        error = report.get("error") or {}
        if error.get("code") and error.get("message"):
            raise RuntimeError(f"{error['code']}: {error['message']}") from failure
        if report.get("evidencePath"):
            reason = report.get("reason") or report.get("verdict")
            raise RuntimeError(f"Verification failed: {reason}. Evidence: {report['evidencePath']}") from failure
        raise


def wait(operation, session, *args):
    while True:
        report = injector("sandbox", operation, "--session", session, *args, "--wait-ms", "10000")
        if report["status"] not in ("queued", "starting", "running", "cancelling"):
            return report
        print(f"{operation}: {report['status']}...", file=sys.stderr)


def verify(inputs):
    launch = ("--project", inputs["project"], "--registry", inputs["registry"], "--target", "gateway",
              "--variant", "gateway=headless", "--scenario", inputs["scenario"])
    injector("sandbox", "check", *launch, "--spring-source", "apps/gateway/src/main")
    session = injector("sandbox", "start", *launch)["sessionId"]
    try:
        print(f"Starting gateway and fixtures. Session {session}", file=sys.stderr)
        ready = wait("status", session)
        if ready["status"] != "ready":
            raise RuntimeError(f"Startup failed: {ready}")
        request = injector("sandbox", "verify", "--session", session)
        http = wait("verifications", session, "--run", request["runId"])
        if http["status"] != "complete" or http.get("verdict") != "PASS":
            raise RuntimeError(f"HTTP verification did not pass: {http}")
        observed = json.loads(Path(http["observation"]).read_bytes())
        base = observed["calls"][0]["responseFields"]["/baseCents"]
        total = observed["target"]["fields"]["/totalCents"]
        print(f"HTTP PASS. Carrier {base} cents, quote {total} cents. Resetting session.", file=sys.stderr)
    except KeyboardInterrupt:
        if injector("sandbox", "status", "--session", session)["status"] in ("queued", "starting"):
            injector("sandbox", "cancel", "--session", session)
            wait("status", session)
        raise
    finally:
        reset = injector("sandbox", "reset", "--session", session, "--confirm")
        if reset["status"] != "reset":
            raise RuntimeError(f"Cleanup failed: {reset}")

    print("Running the pricing test twice per revision...", file=sys.stderr)
    scope = ("--project", inputs["project"], "--policy", inputs["policy"], "--base", inputs["base"],
             "--claim-id", "handling-threshold")
    change = injector("verify-change", "run", *scope)
    gate = injector("verify-change", "gate", change["runId"], *scope)
    if gate["verdict"] != "supported" or gate.get("currentness") != "current":
        raise RuntimeError(f"Change verification did not pass: {gate}")
    return {"httpVerdict": http["verdict"], "baseCents": base, "totalCents": total,
            "sessionId": session, "observation": http["observation"],
            "cleanup": reset["status"], "runId": change["runId"], "evidencePath": change["evidencePath"],
            "verdict": gate["verdict"], "currentness": gate["currentness"]}


def seed(project):
    shutil.copytree(HERE, project, dirs_exist_ok=True, ignore=shutil.ignore_patterns(
        ".git", ".gradle", ".local", "build", "__pycache__", "seed.py",
    ))
    registry = project / "registry.json"
    run([sys.executable, str(ROOT / "injector.py"), "draft-convert", "registration-draft.json",
         "--project", str(project), "--output", str(registry)], project)
    pricing = project / PRICING
    candidate = pricing.read_bytes()
    boundary = b"packages >= 3"
    if candidate.count(boundary) != 1:
        raise RuntimeError("The pricing baseline requires one three-package boundary")
    run(["git", "init", "-q"], project)
    pricing.write_bytes(candidate.replace(boundary, b"packages > 3"))
    try:
        run(["git", "add", "--all"], project)
        run(["git", "update-index", "--chmod=+x", "gradlew"], project)
        run(["git", "-c", "user.name=Injector Demo", "-c", "user.email=parcel@example.invalid",
             "-c", "commit.gpgsign=false", "commit", "-qm", "Baseline with a missing handling fee"], project)
    finally:
        pricing.write_bytes(candidate)
    return {"project": str(project), "base": run(["git", "rev-parse", "HEAD"], project),
            "registry": str(registry), "policy": str(project / "change-policy.json"),
            "scenario": str(project / "quote-scenario.json")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="new directory for the disposable checkout")
    parser.add_argument("--verify", action="store_true", help="boot, observe, reset and prove the pricing fix")
    args = parser.parse_args()
    try:
        if args.verify:
            os.environ["JAVA_HOME"] = java_home()
            print(f"Using JAVA_HOME={os.environ['JAVA_HOME']}", file=sys.stderr)
        if args.output:
            project = args.output.resolve()
            if project.is_relative_to(HERE):
                parser.error("--output must be outside the demo source directory")
            try:
                project.mkdir(parents=True)
            except FileExistsError:
                parser.exit(1, "Output already exists. Omit --output for a fresh checkout or choose a new directory.\n")
        else:
            parent = ROOT / ".local" / "parcel-dogfood"
            parent.mkdir(parents=True, exist_ok=True)
            project = Path(mkdtemp(prefix="checkout-", dir=parent))
        result = seed(project)
        if args.verify:
            print(f"Checkout: {project}", file=sys.stderr)
            result.update(verify(result))
        print(json.dumps(result, indent=2 if args.verify else None))
    except KeyboardInterrupt:
        parser.exit(130, "Parcel demo interrupted.\n")
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
