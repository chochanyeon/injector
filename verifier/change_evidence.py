"""Check a saved decision against its ordered results and the reviewed policy."""

from .change_scope import checkout_coverage


class InvalidEvidence(ValueError):
    pass


def check_descriptor(check):
    descriptor = {"id": check["id"], "kind": check["kind"]}
    if "sparseCheckout" in check:
        descriptor["sparseCheckout"] = check["sparseCheckout"]
    return descriptor


def validate_record(report, run_id, evidence_version):
    if (report.get("runId") != run_id or report.get("state") not in ("queued", "running", "blocked", "cancelled", "complete")
            or not isinstance(report.get("checks"), list) or not isinstance(report.get("results", []), list)
            or any(not isinstance(item, dict) or not isinstance(item.get("id"), str) for item in report["checks"])
            or any(report.get(key) is not None and not isinstance(report[key], str) for key in ("base", "head", "claimId"))):
        raise InvalidEvidence("Invalid verification run record")
    if report["state"] == "complete" and (
            not all(isinstance(report.get(key), str) for key in ("head", "policySha256", "candidateSha256", "verdict"))
            or not isinstance(report.get("claims", []), list)
            or any(not isinstance(claim, dict) or "verdict" not in claim for claim in report.get("claims", []))
            or report.get("evidenceVersion") == evidence_version
            and not all(isinstance(report.get(key), dict) for key in ("inputSha256", "executionInputs"))):
        raise InvalidEvidence("Incomplete verification run record")


def _consistent_success(check, result):
    kind = check["kind"]
    if kind == "scenario":
        # The current suite names are checked after the scenario fingerprints match.
        return result["verdict"] == "passed"
    if kind == "counterexample":
        generation = result["generation"]
        return (result["verdict"] == "passed" and generation["verdict"] == "passed"
                and generation["exitCode"] == 0 and generation["test"] == check["property"]
                and generation["observation"] == "passed" and "counterexample" not in result)
    if kind == "migration":
        from .migration_verification import PHASES, migration_state

        before, after = (migration_state(result[key]) for key in ("baseline", "upgrade"))
        phases = result["phases"]
        return (result["verdict"] == "passed" and result["cleanup"] == "removed"
                and before["version"] == check["baselineVersion"] and after["version"] == check["candidateVersion"]
                and before["rows"] == after["rows"] and any(before["rows"].values())
                and before["invariants"] == after["invariants"] and all(before["invariants"].values())
                and tuple(item["phase"] for item in phases) == PHASES
                and all(item["verdict"] == "passed" and item["exitCode"] == 0 and item["executed"] > 0
                        and item["failedTests"] == [] for item in phases))
    if kind == "concurrency":
        from .inventory_concurrency import expected_state, outcomes

        workload, history = check["workload"], result["history"]
        accepted = min(workload["operations"], workload["state"]["initialStock"])
        return (result["verdict"] == "passed" and result["outcomes"] == outcomes(workload, history)
                and result["outcomes"] == {"accepted": accepted, "rejected": workload["operations"] - accepted, "unknown": 0}
                and [event["operation"] for event in history] == list(range(workload["operations"]))
                and all(0 <= event["startedNs"] <= event["finishedNs"] for event in history)
                and all(result[key]["verdict"] == "PASS" and result[key]["actual"] == expected_state(workload, count)
                        for key, count in (("initial", 0), ("final", accepted))))
    if kind == "service-compatibility":
        from .service_compatibility import PAIRINGS

        schema, pairs = result["schema"], result["pairs"]
        return (result["verdict"] == "passed" and schema["verdict"] == "passed"
                and schema["exitCode"] == 0 and schema["breakingCount"] == 0
                and tuple((pair["consumerSide"], pair["providerSide"]) for pair in pairs) == PAIRINGS
                and all(pair["verdict"] == "passed" and pair["targetStatus"] == check["expect"]["status"]
                        and pair["targetFieldsMatched"] is True and pair["providerStatuses"]
                        and all(200 <= code < 300 for code in pair["providerStatuses"]) for pair in pairs))
    if kind == "test-preservation":
        before, after = result["baseline"], result["candidate"]
        return (result["verdict"] == "passed" and result["lostCount"] == 0 and result["lostTests"] == []
                and 0 < before["executed"] == result["preservedCount"] <= after["executed"]
                and all(side["verdict"] == "passed" and side["exitCode"] == 0 and side["failedTests"] == []
                        for side in (before, after)))
    if kind == "mutation-preservation":
        before, after = result["baseline"], result["candidate"]
        if (result["verdict"] != "passed" or result["lostCount"] != 0 or result["lostMutants"] != []
                or len(before) != check.get("repeat", 2) or len(after) != len(before)):
            return False
        scope = before[0]["scopeSha256"]
        total = before[0]["mutations"]
        if not scope or not 0 < before[0]["killed"] == result["preservedCount"] <= after[0]["killed"]:
            return False
        return all(item["verdict"] == "passed" and item["exitCode"] == 0 and item["executionErrors"] == 0
                   and item["scopeSha256"] == scope and item["mutations"] == total
                   and item["killed"] == side[0]["killed"] and 0 <= item["gaps"] == total - item["killed"]
                   and item["outcomeSha256"] and item["outcomeSha256"] == side[0]["outcomeSha256"]
                   for side in (before, after) for item in side)
    if kind == "regression":
        count = check.get("repeat", 2)
        if result["verdict"] != "proved":
            return False
        for side, expected in (("baseline", "expected_failure"), ("candidate", "passed")):
            attempts = result[side]["attempts"]
            if len(attempts) != count or result[side]["verdict"] != expected:
                return False
            if any(item["verdict"] != expected or item["test"] != check["test"] for item in attempts):
                return False
            if side == "baseline" and not all(item["assertionMatched"] and item["exitCode"] != 0 for item in attempts):
                return False
            if side == "candidate" and not all(item["exitCode"] == 0 for item in attempts):
                return False
        return True
    attempts = result["attempts"]
    if result["verdict"] != "passed" or len(attempts) != check.get("repeat", 1):
        return False
    for item in attempts:
        if item["verdict"] != "passed" or item["exitCode"] != 0:
            return False
        if kind == "mutation":
            if item["mutations"] <= 0 or item["gaps"] or item["executionErrors"]:
                return False
        elif item["executed"] <= 0 or item["failedTests"]:
            return False
        if kind == "architecture" and (item["architectureFailures"] or type(item["resolvedViolations"]) is not int
                                       or item["resolvedViolations"] < 0):
            return False
        if kind == "resilience" and item["faultTraffic"]["after"] <= item["faultTraffic"]["before"]:
            return False
    return True


def validate_results(report, checks, claims):
    """Rebuild the decision from the reviewed policy and the ordered check results."""
    try:
        selected_ids = {item["id"] for item in report["checks"]}
        selected = [item for item in checks if item["id"] in selected_ids]
        expected = [check_descriptor(item) for item in selected]
        completed = [check_descriptor(item) for item in report["results"]]
        if not expected or expected != report["checks"] or completed != expected:
            raise InvalidEvidence("Verification results do not match the selected checks. Run verification again.")
        for check, result in zip(selected, report["results"]):
            if check["kind"] in {"test-preservation", "mutation-preservation", "counterexample", "migration"} and not report.get("base"):
                raise InvalidEvidence("Missing preservation baseline")
            if result["verdict"] in {"passed", "proved"} and not _consistent_success(check, result):
                raise InvalidEvidence(f"{check['id']}: success does not match the recorded attempts")
            if check["kind"] == "service-compatibility" and result["verdict"] == "passed":
                revisions = {"baseline": report["base"], "candidate": report["head"]}
                if (not revisions["baseline"] or result["edge"] != report["serviceEdges"][check["id"]]
                        or any(pair[role + "Revision"] != revisions[pair[role + "Side"]]
                               for pair in result["pairs"] for role in ("consumer", "provider"))):
                    raise InvalidEvidence(f"{check['id']}: service evidence does not match the reviewed edge and revisions")
        missing = sorted(item["id"] for item in checks if item["id"] not in selected_ids)
        if report["claimId"] is not None:
            claims = [claim for claim in claims if claim["id"] == report["claimId"]]
            if not claims:
                raise InvalidEvidence("The recorded claim is missing from the policy")
        summary = summarize_results({**report, "missingPolicyChecks": missing, "claims": claims})
        if (missing != report["missingPolicyChecks"] or report.get("claimVerdict") != summary.get("claimVerdict")
                or any(report.get(key) != value for key, value in summary.items())):
            raise InvalidEvidence("Verification summary does not match the results and policy. Run verification again.")
        return selected
    except (KeyError, TypeError) as error:
        raise InvalidEvidence("Incomplete verification evidence. Run verification again.") from error


def summarize_results(plan):
    results = {item["id"]: item["verdict"] for item in plan["results"]}
    successful = {name for name, verdict in results.items() if verdict in {"passed", "proved"}}
    checks_verdict = "supported" if successful == results.keys() else "needs_attention"
    policy_verdict = "incomplete" if plan["missingPolicyChecks"] else checks_verdict
    claims = []
    for claim in plan["claims"]:
        required = set(claim["requiredChecks"])
        missing = sorted(required - results.keys())
        unsuccessful = sorted((required & results.keys()) - successful)
        verdict = "needs_attention" if unsuccessful else "inconclusive" if missing else "supported"
        claims.append({**claim, "verdict": verdict, "missingChecks": missing, "unsuccessfulChecks": unsuccessful})
    summary = {"checksVerdict": checks_verdict, "policyVerdict": policy_verdict, "claims": claims}
    claim_verdict = None
    if plan["claimId"] is not None:
        claim_verdict = claims[0]["verdict"]
    elif plan["claim"]:
        claim_verdict = "unmapped"
    if claim_verdict is not None:
        summary["claimVerdict"] = claim_verdict
    if checks_verdict != "supported" or claim_verdict not in {None, "supported"}:
        summary["verdict"] = "needs_attention"
    else:
        summary["verdict"] = "supported" if claim_verdict == "supported" else policy_verdict
    return summary


def check_completion(report, claim_id=None):
    decision = {"schemaVersion": 1, "runId": report["runId"], "state": report["state"],
                "scope": "claim" if claim_id is not None else "policy", "verdict": "needs_attention"}
    if claim_id is not None:
        decision["claimId"] = claim_id
    if report["state"] != "complete":
        return {**decision, "reason": report.get("reason", "Verification has not completed"),
                **({"reasonCode": report["reasonCode"]} if "reasonCode" in report else {})}
    decision["currentness"] = report["currentness"]
    if report["currentness"] != "current":
        return {**decision, "reason": report["currentnessReason"]}
    if "scopeChangedPaths" in report:
        checks = report["checks"]
        if claim_id is not None:
            required = next((claim["requiredChecks"] for claim in report["claims"] if claim["id"] == claim_id), ())
            checks = [check for check in checks if check["id"] in required]
        coverage = checkout_coverage(report["scopeChangedPaths"], checks)
        decision["checkoutCoverage"] = coverage
        if coverage["excludedFiles"]:
            decision["scopeWarning"] = {"code": "changed_files_outside_verification_scope",
                                        "message": "Review excluded paths and select additional checks when relevant."}
    if claim_id is not None:
        for claim in report["claims"]:
            if claim["id"] == claim_id:
                return {**decision, "verdict": claim["verdict"], "missingChecks": claim["missingChecks"],
                        "unsuccessfulChecks": claim["unsuccessfulChecks"]}
        return {**decision, "reason": "This run has no evidence for the requested claim"}
    return {**decision, "verdict": report["policyVerdict"], "missingChecks": report["missingPolicyChecks"],
            "unsuccessfulChecks": [item["id"] for item in report["results"]
                                   if item["verdict"] not in {"passed", "proved"}]}


def select_check_evidence(report, check_id):
    check = next((item for item in report["checks"] if item["id"] == check_id), None)
    if check is None:
        raise InvalidEvidence("Unknown selected check. Use change_plan or change_status to inspect available checks.")
    keys = ("schemaVersion", "runId", "project", "policy", "base", "head", "state", "verdict",
            "currentness", "currentnessReason", "recordedVerdict", "evidencePath")
    evidence = {**{key: report[key] for key in keys if key in report}, "check": check,
                "result": next((item for item in report.get("results", ()) if item["id"] == check_id), None)}
    if projects := report.get("sourceProjects", {}).get(check_id):
        evidence["sourceProjects"] = projects
    return evidence


def _compact_check(result):
    summary = {"id": result["id"], "verdict": result["verdict"]}
    if "outsideSparseCheckout" in result:
        scope = result["outsideSparseCheckout"]
        summary["outsideSparseCheckout"] = {"count": scope["count"], "paths": scope["paths"][:10]}
    if result["verdict"] in {"passed", "proved"}:
        return summary
    attempts = list(result.get("attempts", []))
    for side in ("baseline", "candidate"):
        if isinstance(observation := result.get(side), dict):
            attempts.extend(observation.get("attempts", [observation]))
            if "verdict" in observation:
                summary[side + "Verdict"] = observation["verdict"]
    failure = next((attempt for attempt in attempts if attempt.get("verdict") not in
                    {"passed", "proved", "expected_failure"}), result)
    diagnostic = {key: failure[key] for key in ("exitCode", "evidence", "reasonCode") if key in failure}
    if reason := result.get("reason") or failure.get("reason"):
        diagnostic["reason"] = reason[:500]
    if failed := failure.get("failedTests"):
        diagnostic["failedTests"] = [name[:200] for name in failed[:5]]
    for key in ("lostCount", "gaps", "executionErrors"):
        if key in result:
            diagnostic[key] = result[key]
        elif key in failure:
            diagnostic[key] = failure[key]
    if diagnostic:
        summary["diagnostic"] = diagnostic
    return summary


def compact_status(report):
    keys = ("schemaVersion", "runId", "state", "verdict", "reason", "reasonCode", "currentness", "currentnessReason",
            "checksVerdict", "policyVerdict", "claimVerdict", "recordedVerdict",
            "recordedChecksVerdict", "recordedPolicyVerdict", "recordedClaimVerdict", "evidencePath",
            "base", "claimId", "checkoutCoverage")
    results = report.get("results", [])
    summary = {key: report[key] for key in keys if key in report}
    summary.update(completedChecks=len(results), totalChecks=len(report.get("checks", [])),
                   checkResults=[_compact_check(result) for result in results])
    if report["state"] == "running" and "activeCheck" in report:
        summary["activeCheck"] = report["activeCheck"]
    if issues := report.get("issues"):
        summary.update(issues=issues[:10], issueCount=len(issues))
    if warnings := report.get("warnings"):
        summary.update(warnings=warnings[:10], warningCount=len(warnings))
    if (coverage := summary.get("checkoutCoverage")) and coverage["excludedFiles"]:
        summary["scopeWarning"] = {"code": "changed_files_outside_verification_scope",
                                   "message": "Review excluded paths and select additional checks when relevant."}
    return summary
