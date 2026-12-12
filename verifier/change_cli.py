"""Share change verification commands with developers, agents, and CI."""
import argparse
import json
from pathlib import Path
import subprocess

from .change_verification import describe, get_run, prepare_run, run_checks, storage_root


def main(argv):
    if len(argv) == 2 and argv[0] == "_worker":
        run = Path(argv[1]).resolve()
        if run.parent != storage_root():
            return 2
        return int(run_checks(run).get("verdict") != "supported")

    parser = argparse.ArgumentParser(prog="injector.py verify-change", description=__doc__)
    operations = parser.add_subparsers(dest="action", required=True)
    for action in ("plan", "run", "status", "cancel", "mcp"):
        command = operations.add_parser(action)
        command.add_argument("--project", type=Path, default=Path.cwd())
        command.add_argument("--policy", type=Path, required=True)
        if action in {"plan", "run"}:
            command.add_argument("--base")
            command.add_argument("--claim")
            command.add_argument("--check", action="append")
        if action in {"status", "cancel"}:
            command.add_argument("run_id")
    args = parser.parse_args(argv)
    try:
        project, policy = args.project.resolve(strict=True), args.policy.resolve(strict=True)
        if args.action == "mcp":
            from .change_mcp import serve

            serve(project, policy)
            return 0
        storage = storage_root()
        if args.action in {"plan", "run"}:
            report = describe(project, policy, args.base, args.check, args.claim)
            if args.action == "run":
                report = run_checks(prepare_run(storage, report))
        else:
            report = get_run(storage, args.run_id, project, policy, cancel=args.action == "cancel")
        print(json.dumps(report))
        return int(report.get("verdict") not in {None, "supported"})
    except (ImportError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps({"schemaVersion": 1, "state": "blocked", "reason": str(error)}))
        return 2
