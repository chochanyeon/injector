"""Copy the public demo into a new Git checkout with a known buggy baseline."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PRICING = Path("libs/pricing/src/main/java/demo/parcel/Pricing.java")


def run(command, cwd):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or f"{command[0]} failed")
    return result.stdout.strip()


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
    args = parser.parse_args()
    try:
        if args.output:
            project = args.output.resolve()
            if project.is_relative_to(HERE):
                parser.error("--output must be outside the demo source directory")
            project.mkdir(parents=True)
        else:
            parent = ROOT / ".local" / "parcel-dogfood"
            parent.mkdir(parents=True, exist_ok=True)
            project = Path(mkdtemp(prefix="checkout-", dir=parent))
        print(json.dumps(seed(project)))
    except (OSError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
