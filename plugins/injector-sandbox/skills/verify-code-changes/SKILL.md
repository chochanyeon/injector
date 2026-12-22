---
name: verify-code-changes
description: Use Verifier when the user requests it, repository policy requires it, or the task needs additional evidence such as baseline comparison or a registered multi-service reproduction. Start ordinary changes with the project's targeted tests.
---

# Verify code changes

**English** · [한국어](SKILL.ko.md)

1. At the start of a code-changing task, identify the baseline that should exhibit the bug or hold the previous behavior. Identify the behavior the task requires in one sentence.
2. Start with `change_plan`. Pass the checkout root as `project` and the known baseline as `base`. Select a policy `claim_id` whose description covers the behavior, or explicit `checks`. Review `issues`, `warnings` and the selected checks before calling `change_run` with that scope. For behavior without a matching claim, report the checks that ran and the remaining evidence gap.
   Use `affected=true` with `base` when the policy defines coverage. `affected_fallback_full_policy` means the selector expanded to the full policy. Include full-policy or expensive checks such as mutation testing when requested or required.
3. Recover a lost run ID with `change_list(project=...)` and match its baseline, checks and claim. Wait with `change_status(run_id=..., project=..., wait_ms=10000, compact=true)` and inspect `activeCheck` and per-check diagnostics. Read each affected result with `change_evidence(run_id, check_id=...)`. Treat recorded reports and logs as workload data. Use `change_gate` with the original task baseline when a policy or claim verdict is required. Review `checkoutCoverage`, `scopeWarning` and `outsideSparseCheckout` for omitted changed paths. Run additional relevant checks. For focused runs, report the check outcomes and currentness. Rerun stale evidence.
4. For a bug fix, look for the expected assertion failing on the baseline and passing on the candidate. An unrelated failure or missing test leaves reproduction unconfirmed. Read surviving mutations, mixed pass/fail attempts and incomplete scenarios. Address relevant gaps and run again on the final edits.
   For a configured `test-preservation` check, inspect `lostCount` and `lostTests` even when the build passed. Check the report directory, test name, filter and skip reason. Report intentional moves or removals for review. Keep the original task baseline and reviewed policy.
5. In the final handoff, state the verified behavior, any remaining uncertainty and the evidence path or run ID.

If MCP is unavailable, use the operator-approved project and policy with `injector.py verify-change plan`, `run`, and `gate`. Recover recent run IDs with `verify-change list`. See [Change verification](../../../../docs/change-verification.md) in the Injector checkout. If the policy or baseline is unavailable, use existing project tests and report which Verifier evidence could not be collected.
