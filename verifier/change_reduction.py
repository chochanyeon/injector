"""Reduce a repeatable JUnit failure in disposable checkouts."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from .change_budget import VerificationError
from .change_checkout import _checkout_runner, _copy_file, _impact_paths, _inside, git, snapshot
from .change_scope import in_checkout_scope
from .change_verification import Cancelled, _cancelled, _observe, describe, load_policy, write_json


class ReductionStopped(Exception):
    pass


def _file_subset(files, evaluate, cache):
    current, partitions = files, 2
    while current:
        width = (len(current) + partitions - 1) // partitions
        for start in range(0, len(current), width):
            subset = current[:start] + current[start + width:]
            if evaluate(subset) == "expected_failure":
                current, partitions = subset, max(2, partitions - 1)
                yield current, False
                break
        else:
            if partitions >= len(current):
                minimal = all(cache[current[:index] + current[index + 1:]] == "passed" for index in range(len(current)))
                yield current, minimal
                return
            partitions = min(len(current), partitions * 2)


def _bisect(repository, base, head, evaluate, output):
    parent = git(repository, "rev-list", "--first-parent", head).decode().splitlines()
    if base not in parent[1:]:
        raise VerificationError("Commit reduction requires a baseline on the candidate's first-parent history")

    def reduce_step(*args):
        proc = subprocess.run(["git", "bisect", *args], cwd=repository, capture_output=True, timeout=30,
                              encoding="utf-8", errors="replace", env={**os.environ, "LC_ALL": "C", "LANGUAGE": "C"})
        with (output / "bisect.log").open("a", encoding="utf-8") as log:
            log.write(proc.stdout + proc.stderr)
        if proc.returncode:
            raise ReductionStopped("Git could not identify a single first bad commit")
        match = re.search(r"(?m)^([0-9a-f]{40,64}) is the first (?:bad|'bad') commit$", proc.stdout)
        return match[1] if match else None

    found = reduce_step("start", "--no-checkout", "--first-parent", head, base)
    actions = {"passed": "good", "expected_failure": "bad", "inconclusive": "skip"}
    visited = set()
    while found is None:
        revision = git(repository, "rev-parse", "--verify", "BISECT_HEAD").decode().strip()
        if revision in visited:
            raise ReductionStopped("Git bisect revisited the same commit without reporting a result")
        visited.add(revision)
        found = reduce_step(actions[evaluate(revision)])
    return found


def reduce_change(project, policy, base, check_id, mode, max_trials, output):
    if not 4 <= max_trials <= 128:
        raise VerificationError("maxTrials must be between 4 and 128")
    plan = describe(project, policy, base=base, selected=[check_id])
    checks, _, _, digest, _ = load_policy(policy)
    check = next(item for item in checks if item["id"] == check_id)
    if check["kind"] != "regression" or digest != plan["policySha256"]:
        raise VerificationError("Reduction needs one stable regression check and its assertion signature")
    if output.is_relative_to(project):
        raise VerificationError("Keep the reduction evidence directory outside the target checkout")
    output.mkdir(parents=True)
    report = {"schemaVersion": 1, "state": "complete", "verdict": "inconclusive", "mode": mode,
              "project": str(project), "base": plan["base"], "head": plan["head"], "policySha256": digest,
              "check": check_id, "test": check["test"], "failureContains": check["failureContains"],
              "maxTrials": max_trials, "trials": [], "evidencePath": str(output)}
    if "sparseCheckout" in check:
        report["sparseCheckout"] = check["sparseCheckout"]
    command = check["command"]["windows" if os.name == "nt" else "posix"]

    def persist():
        write_json(output / "report.json", report)

    try:
        with tempfile.TemporaryDirectory(prefix="reduction-", dir=output) as temporary:
            scratch = Path(temporary)
            inputs = scratch / "inputs"
            changed, fingerprint = snapshot(plan, inputs)
            report["candidateSha256"] = fingerprint
            if mode == "commits" and changed:
                raise VerificationError("Commit reduction needs a clean checkout. Use file reduction for working-tree changes.")
            checkout_revision = _checkout_runner(project)

            def checkout(*args):
                return checkout_revision(*args, check=check)

            candidate = scratch / "candidate"
            checkout(plan["head"], candidate, inputs, changed)
            pinned = tuple(check["testFiles"])
            report["pinnedTestFiles"] = list(pinned)
            cache = {}

            def evaluate(subject, *, final=False):
                _cancelled(output)
                if subject in cache and not final:
                    return cache[subject]
                if len(report["trials"]) >= max_trials - int(not final):
                    raise ReductionStopped("Trial budget reached")
                trial = {"files" if mode == "files" else "revision": subject, "attempts": []}
                report["trials"].append(trial)
                label = f"trial-{len(report['trials']):03}"
                for attempt in range(1, check.get("repeat", 2) + 1):
                    with tempfile.TemporaryDirectory(prefix="attempt-", dir=scratch) as attempt_dir:
                        path = Path(attempt_dir) / "checkout"
                        try:
                            if mode == "files":
                                checkout(plan["base"], path, candidate, subject)
                            else:
                                checkout(subject, path)
                            for name in pinned:
                                _copy_file(candidate, path, name)
                            result = _observe(check, path, output, f"{label}-{attempt}", command)
                        except (OSError, ValueError, subprocess.SubprocessError) as error:
                            result = {"verdict": "inconclusive", "reason": str(error)}
                        trial["attempts"].append(result)
                verdicts = {item["verdict"] for item in trial["attempts"]}
                verdict = next(iter(verdicts)) if len(verdicts) == 1 else "flaky"
                trial["verdict"] = cache[subject] = verdict
                persist()
                if verdict == "flaky":
                    raise ReductionStopped("Reproduction was inconsistent across fresh attempts")
                return verdict

            if mode == "files":
                paths = _impact_paths(project, plan["base"], plan["head"], changed) - set(pinned)
                all_files = tuple(sorted(name for name in paths if in_checkout_scope(name, check.get("sparseCheckout"))))
                good, bad = (), all_files
            else:
                good, bad = plan["base"], plan["head"]
            if evaluate(good) != "passed" or evaluate(bad) != "expected_failure":
                raise ReductionStopped("The baseline must pass and the full candidate must reproduce the configured assertion")
            if mode == "files":
                kept, minimal, reason = bad, False, None
                try:
                    for kept, minimal in _file_subset(bad, evaluate, cache):
                        pass
                except ReductionStopped as error:
                    if str(error) != "Trial budget reached":
                        raise
                    reason = str(error)
                if evaluate(kept, final=True) != "expected_failure":
                    raise ReductionStopped("The reduced files did not reproduce the assertion in the final run")
                archive, deleted = scratch / "archive", []
                archive.mkdir()
                for name in sorted(set(kept) | set(pinned)):
                    if _inside(candidate, name).is_file():
                        _copy_file(candidate, archive, name)
                    else:
                        deleted.append(name)
                shutil.make_archive(str(output / "reduced-inputs"), "zip", archive)
                report.update(files=kept, deletedFiles=deleted, archive="reduced-inputs.zip", oneMinimal=minimal)
                if not minimal:
                    raise ReductionStopped(reason or "Some single-file removals could not be classified")
            else:
                bisect = scratch / "bisect"
                checkout(plan["head"], bisect)
                found = _bisect(bisect, good, bad, evaluate, output)
                parent = git(bisect, "rev-parse", f"{found}^1").decode().strip()
                if evaluate(parent) != "passed" or evaluate(found, final=True) != "expected_failure":
                    raise ReductionStopped("The first bad commit and its passing parent could not be verified")
                report.update(firstBadCommit=found, passingParent=parent)
            report["verdict"] = "reduced"
    except (Cancelled, KeyboardInterrupt):
        report.update(state="cancelled", reason="Reduction cancelled")
    except (OSError, ValueError, subprocess.SubprocessError, ReductionStopped) as error:
        report["reason"] = str(error)
    finally:
        persist()
    return report
