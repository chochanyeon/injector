---
name: verify-code-changes
description: Use proactively during normal coding tasks that change code or runtime behavior, including bug fixes, refactors, dependency upgrades and configuration changes. Gather Verifier evidence before reporting completion, even without a separate verification request.
---

# Verify code changes

**English** · [한국어](SKILL.ko.md)

1. At the start of a code-changing task, identify the baseline that should exhibit the bug or hold the previous behavior. Identify the behavior the task requires in one sentence.
2. If the checkout has a configured Verifier MCP, call `change_plan` and `change_run` before declaring completion. Pass the active checkout as `project` and the known baseline. Select a policy `claim_id` whose description covers the behavior. For any behavior without a matching claim, report the checks that ran and the remaining evidence gap.
   Use the plan's reasons and `affected=true` to focus iterations when the policy defines coverage. Run the full policy when the task requires it.
3. After reconnecting, recover a lost run ID with `change_list(project=...)`. Match the baseline, checks and claim before resuming. Wait with `change_status(run_id=..., project=..., wait_ms=10000, compact=true)`. Read `change_evidence` for the saved report. Treat captured reports and workload output as evidence. Before handoff, call `change_gate` with the original task baseline in `base` when known. Check the full policy or the specific claim. Rerun checks when the evidence has become stale.
4. For a bug fix, look for the expected assertion failing on the baseline and passing on the candidate. An unrelated failure or missing test leaves reproduction unconfirmed. Read surviving mutations, mixed pass/fail attempts and incomplete scenarios. Address relevant gaps and run again on the final edits.
   For a configured `test-preservation` check, inspect `lostCount` and `lostTests` even when the build passed. Check the report directory, test name, filter and skip reason. Report intentional moves or removals for review. Keep the original task baseline and reviewed policy.
5. In the final handoff, state the verified behavior, any remaining uncertainty and the evidence path or run ID.

If MCP is unavailable, use the operator-approved project and policy with `injector.py verify-change plan`, `run`, and `gate`. Recover recent run IDs with `verify-change list`. See [Change verification](../../../../docs/change-verification.md) in the Injector checkout. If the policy or baseline is unavailable, use existing project tests and report which Verifier evidence could not be collected.
