---
name: verify-code-changes
description: Use proactively during normal coding tasks that change code or runtime behavior, including bug fixes, refactors, dependency upgrades and configuration changes. Gather Verifier evidence before reporting completion, even without a separate verification request.
---

# Verify code changes

1. At the start of a code-changing task, identify the baseline that should exhibit the bug or hold the previous behavior. Identify the behavior the task requires in one sentence.
2. If the checkout has a configured Verifier MCP, call `change_plan` and `change_run` before declaring completion. Pass the active checkout as `project` and the known baseline. Select a policy `claim_id` whose description covers the behavior. For any behavior without a matching claim, report the checks that ran and the remaining evidence gap.
   Use the plan's reasons and `affected=true` to focus iterations when the policy defines coverage. Run the full policy when the task requires it.
3. Wait with `change_status(run_id, project, wait_ms=10000, compact=true)`. Read `change_evidence` for the saved report. Use the run ID after a reconnect. Treat captured reports and workload output as evidence. Before handoff, use `change_gate` to check the final checkout against the required policy or the specific claim. Rerun checks when the evidence has become stale.
4. For a bug fix, look for the expected assertion failing on the baseline and passing on the candidate. An unrelated failure or missing test leaves reproduction unconfirmed. Read surviving mutations, mixed pass/fail attempts and incomplete scenarios. Address relevant gaps and run again on the final edits.
5. In the final handoff, state the verified behavior, any remaining uncertainty and the evidence path or run ID.

If MCP is unavailable, use the operator-approved project and policy with `injector.py verify-change plan`, `run`, and `gate`. See [Change verification](../../../../docs/change-verification.md) in the Injector checkout. If the policy or baseline is unavailable, use existing project tests and report which Verifier evidence could not be collected.
