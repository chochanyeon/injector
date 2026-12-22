"""Share change verification commands with developers, agents, and CI."""
import argparse
import json
from pathlib import Path
import subprocess

from .change_verification import (blocked_result, compact_status, describe, doctor, gate_run, get_run, list_runs,
                                  prepare_run, prune_runs, run_checks, storage_root)
from .change_evidence import select_check_evidence


def main(argv):
    if len(argv) == 2 and argv[0] == "_worker":
        run = Path(argv[1]).resolve()
        if run.parent != storage_root():
            return 2
        return int(run_checks(run).get("verdict") != "supported")

    parser = argparse.ArgumentParser(prog="injector.py verify-change", description=__doc__)
    operations = parser.add_subparsers(dest="action", required=True)
    for action in ("init", "doctor", "plan", "run", "list", "prune", "status", "cancel", "gate", "mcp", "reduce"):
        command = operations.add_parser(action)
        command.add_argument("--project", type=Path, default=Path.cwd())
        if action == "init":
            command.add_argument("--build-root", help="Gradle build root relative to the checkout")
            command.add_argument("--task", help="Reviewed Gradle test task for the selected service")
        else:
            command.add_argument("--policy", type=Path, required=True)
        if action in {"plan", "run", "gate"}:
            command.add_argument("--base")
        if action in {"plan", "run"}:
            command.add_argument("--claim")
            command.add_argument("--claim-id", help="Behavior claim from the verification policy")
            command.add_argument("--check", action="append")
            command.add_argument("--affected", action="store_true", help="Select checks for the changed paths")
        if action == "run":
            command.add_argument("--save-inputs", action="store_true", help="Keep a ZIP of the uncommitted candidate files")
            command.add_argument("--keep-failed-checkouts", action="store_true",
                                 help="Keep materialized workspaces for unsuccessful checks")
        if action == "list":
            command.add_argument("--limit", type=int, default=10, help="Recent runs to return (1-50)")
        if action == "prune":
            command.add_argument("--older-than-days", type=int, required=True)
            command.add_argument("--confirm", action="store_true", help="Remove matching terminal evidence directories")
        if action in {"status", "cancel", "gate"}:
            command.add_argument("run_id")
        if action == "gate":
            command.add_argument("--claim-id", help="Check one behavior claim instead of the full policy")
        if action == "status":
            view = command.add_mutually_exclusive_group()
            view.add_argument("--compact", action="store_true", help="Print progress, check verdicts and run issues")
            view.add_argument("--check-id", help="Read evidence for one selected check")
        if action == "reduce":
            command.add_argument("--base", required=True)
            command.add_argument("--check", required=True)
            command.add_argument("--mode", choices=("files", "commits"), default="files")
            command.add_argument("--max-trials", type=int, default=32)
            command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "init":
            from .change_onboarding import draft_policy

            report = draft_policy(args.project, args.build_root, task=args.task)
            print(json.dumps(report))
            return int("draftPolicy" not in report)
        strict = args.action not in {"list", "prune", "status", "cancel", "gate"}
        project, policy = args.project.resolve(strict=strict), args.policy.resolve(strict=strict)
        if args.action == "doctor":
            report = doctor(project, policy)
            print(json.dumps(report))
            return 0 if report["state"] == "ready" else 2
        if args.action == "mcp":
            from .change_mcp import serve

            serve(project, policy)
            return 0
        if args.action == "reduce":
            from .change_reduction import reduce_change

            report = reduce_change(project, policy, args.base, args.check, args.mode, args.max_trials, args.output.resolve())
            print(json.dumps(report))
            return int(report["verdict"] != "reduced")
        storage = storage_root()
        if args.action in {"plan", "run"}:
            report = describe(project, policy, args.base, args.check, args.claim, args.claim_id, args.affected)
            if args.action == "run":
                report = run_checks(prepare_run(storage, report, save_inputs=args.save_inputs,
                                                keep_failed_checkouts=args.keep_failed_checkouts))
        elif args.action == "list":
            report = list_runs(storage, project, policy, args.limit)
        elif args.action == "prune":
            report = prune_runs(storage, project, policy, args.older_than_days, confirm=args.confirm)
        elif args.action == "gate":
            report = gate_run(storage, args.run_id, project, policy, claim_id=args.claim_id, base=args.base)
        else:
            report = get_run(storage, args.run_id, project, policy, cancel=args.action == "cancel")
            if args.action == "status" and args.compact:
                report = compact_status(report)
            elif args.action == "status" and args.check_id is not None:
                report = select_check_evidence(report, args.check_id)
        print(json.dumps(report))
        return int(report.get("verdict") not in {None, "supported"})
    except (ImportError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps(blocked_result(error)))
        return 2
