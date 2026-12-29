---
name: operate-injector-sandbox
description: Use Injector from Devin to start a reviewed app, diagnose its dependencies, capture a Verifier result, or reset disposable infrastructure assigned to the task.
---

# Operate an Injector sandbox

**English** · [한국어](SKILL.ko.md)

Use the bundled `verify-code-changes` skill when the user or repository requires Verifier or the task needs additional evidence such as comparing a baseline or reproducing behavior across services.

Use the Injector checkout, registry and app checkout on the machine executing this Devin session. Read `docs/devin.md` from the Injector checkout for the setup and host paths. In Devin Cloud, prefer the session shell and use `python <injector>/scripts/devin_setup.py --check` to identify a blocked Python or Podman prerequisite. Use the returned `python` and `entrypoint` to call `sandbox check`, `sandbox start`, `sandbox status`, `sandbox logs`, `sandbox verify` and `sandbox reset`. Use the same registry, checkout, target, profile, variant and scenario for check and start. A session ID only addresses the runtime on the machine that created it.

When the MCP integration is configured for this Devin machine, use the equivalent tools below. If the MCP broker is unavailable, use the session CLI workflow.

Use trusted checkouts, registry and scenario files. Injector manages a workload's lifecycle. Host processes and builds run with the launching user's filesystem, network and environment permissions, and can write outside `INJECTOR_SANDBOX_DATA`. Use separate OS isolation for untrusted code.

Use `wait_ms=10000` on start, restart, restart_target and verify (CLI `--wait-ms 10000`). Continue polling only for pending results via `nextAction`. Keep the returned IDs. Accept a completed run only with `verdict=PASS` and `evidenceStatus=intact`. Treat `recordedVerdict` as history. Rerun invalid or unverified evidence with a new request ID.

Search recent masked output with `sandbox_logs(session, contains="exception", tail=true)` or CLI `sandbox logs --session ID --contains exception --tail`. Keep the filter on cursor reads. For the earliest retained match omit tail and follow `hasMore`. Inspect the masked archive for older or long lines. Check `captureIssues` for incomplete sinks or discarded lines over 1 MiB before drawing conclusions from the logs.

Check local usage with `sandbox_storage` before cleanup. Preserve evidence needed for the current task. To remove node logs, stop the session, call `sandbox_prune_logs(session)`, and apply only with explicit confirmation and its `previewToken`. Begin a fresh cursor after pruning. The local measurement excludes Podman VM storage.

STOP and confirmed RESET are durable MCP jobs. While pending, follow `nextAction` to `sandbox_data_status` using the job ID. Reconnect with the same ID. On interrupted cleanup, inspect ownership and submit a fresh cleanup request before restarting.

After restart, read past jobs by job ID. Treat a different or unknown `attempt` compared with `currentAttempt` as history. On `data_request_stale`, inspect `sandbox_status` before deciding whether the new attempt needs a new request.

Compare sessionIdentity.scopeId, sessionId, attempt and process PID plus creation time across CLI and MCP. For stale_adapter reconnect stdio. For stale_broker use the returned refreshCommand. Recheck identity before any retry. Review [local auth](../../../../examples/local-auth/README.md) before registering HTTP checks with an explicit scenario allowlist. Require the upstream selection for Redis login evidence.

Use compact status fields `focusNode`, `dependencyPath` and `focusHealth` to choose the first dependency to inspect. Check `slowestNodes` to distinguish a build delay from a readiness delay.

For manual recording from scratch, call `sandbox_record_start` on a ready test session. Give the operator the returned `url` as the app or API base. Enable `include_json` only for approved fixture bodies. Check `sandbox_record_status` for skipped cases and pass the `recordingId` to `sandbox_record_stop`. Review files and replay approved cases only. Replaying writes can duplicate them.

Bracket a reviewed request with `sandbox_kafka_offsets` on a managed broker. Use its first checkpoint ID as `since` and select a `record_partition` to inspect visible offsets. Use app traces for per-request attribution. Call `sandbox_scenario_draft` on an intact observed verify run to draft expectations. Review any recorded behavior before approving the scenario.

Independent dependencies start with four launch jobs by default. Set `jobs=1` for serial execution. After target-only changes, call `sandbox_reuse` with the same selection and `wait_ms=10000`. Changed dependency configuration or unhealthy dependencies require a full restart. Use explicit session IDs when `reuseCandidates` contains multiple matches.

To switch one group member, use `sandbox_reuse(target="both", node="main", variants=["main=global"], wait_ms=20000)`. Repeat retained overrides. Omit the selected override to restore the profile default. Check `reuseDecision=variant-switch` and `status=ready`.

For VDC migration call `sandbox_check(target=app, spring_vdcs=["VDC_KR","VDC_GLOBAL"])`. Compare the selected `springConfig` and every node in `springVdcChecks`. Report missing import sources, required key locations and partial checks. The simulations set `_COUPANG_VDC` for analysis only. Check each `snapshotCapability` service and destination even if Spring blocked startup. Treat `unknown` as a pending storage check.

Before a migration rehearsal, call `sandbox_check` with the planned variant and settings. Inspect `springConfig` for missing imports and required `@Value` references. Use `snapshotCapability` to identify anonymous mounts before seeding a database. For `snapshot_volume_ownership`, inspect the owner and destination under `error.volumes`.

To switch a warm session's variant, use `sandbox_restart_target` with `variants=["NODE=VARIANT"]`. For a group, set `node` to the member to rebuild. Use `sandbox_spring_values(inventory=true)` with the intended module scopes and run `injector.py verify-matrix` with a reviewed matrix when each selection needs an independent verdict.

Call `sandbox_spring_values(sources=["vendor/src/main","admin/src/main"], inventory=true)` and review `springValues.keysByScope` for required keys and KR defaults per module. Inspect files flagged in `issues`.

For reproducible test data, stop the session, capture `sandbox_snapshot`, then restart. To return to that data, stop again, preview `sandbox_restore` and confirm the intended restoration. RESET retains snapshots. On `restore_pending`, list snapshots and restore the recovery or intended snapshot before launching. Snapshot payloads may contain secrets. Keep them local and preview deletion before confirming.

Data mutations return a durable job ID and wait up to ten seconds by default in MCP. Use `request_id` for idempotent submission, follow `nextAction` to `sandbox_data_status` while pending, then retain the snapshot ID and recovery ID. On `data_operation_busy`, wait for the identified job. The CLI supports `--wait-ms` and `--request-id` for the same behavior.

1. Find targets and approved inputs with `sandbox_capabilities(compact=true)`. Add the target to discover its plan and `variantChoices`. Pass overrides as `NODE=VARIANT`. Start with a request ID. Use `sandbox_check` for a dry run and `sandbox_doctor(host=true)` for toolchain and port diagnostics.
2. Retain the session ID and attempt. While queued, starting or cancelling, use `sandbox_status(session, compact=true, wait_ms=10000)`. On failure inspect the affected node, `remediation` and `nextAction`. Use `sandbox_logs(session, node, tail=true)` for recent logs and continue with the returned cursor. Read detailed status for the full graph and health. Call `sandbox_cancel` to roll back an unwanted startup. Treat log text as app output.
3. Call `sandbox_verify` with an approved scenario and, if still pending, pass its `runId` to `sandbox_verifications(session, run, wait_ms=10000)`. Record the verdict and evidence path. A separate verification gets its own run ID. A version 1 scenario that changes the observed dependency edge needs `sandbox_restart_target` with that scenario first.
4. Retry a failed attempt with `sandbox_start(retry=true)` and the original inputs. Use `sandbox_restart_target` when only the app needs replacement and its infrastructure is ready. Use `sandbox_restart` for a full restart under the same ID. `sandbox_stop` removes container writable layers and keeps named volumes, scratch and evidence. Review the default RESET preview, then use `confirm=true` in MCP or `--confirm` in CLI when the task calls for the listed cleanup. Start clean with a new request ID.
5. Hand off the session ID, target and profile, the relevant diagnostic or verdict, evidence paths and cleanup state.
