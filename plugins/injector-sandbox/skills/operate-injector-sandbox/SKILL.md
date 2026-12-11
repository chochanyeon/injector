---
name: operate-injector-sandbox
description: Use Injector from Devin to start a reviewed app, diagnose its dependencies, capture a Verifier result, or reset disposable infrastructure assigned to the task.
---

# Operate an Injector sandbox

Use the Injector checkout, registry and app checkout on the machine executing this Devin session. Read `docs/devin.md` from the Injector checkout for the setup and host paths. In Devin Cloud, prefer the session shell and use `python <injector>/scripts/devin_setup.py --check` to identify a blocked Python or Podman prerequisite. Use the returned `python` and `entrypoint` to call `sandbox check`, `sandbox start`, `sandbox status`, `sandbox logs`, `sandbox verify` and `sandbox reset`. Use the same registry, checkout, target, profile, variant and scenario for check and start. A session ID only addresses the runtime on the machine that created it.

When the MCP integration is configured for this Devin machine, use the equivalent tools below. If the MCP broker is unavailable, use the session CLI workflow.

Use trusted checkouts, registry and scenario files. Injector manages a workload's lifecycle. Host processes and builds run with the launching user's filesystem, network and environment permissions, and can write outside `INJECTOR_SANDBOX_DATA`. Use separate OS isolation for untrusted code.

1. Read scoped `sandbox_capabilities` for targets, recommended variants, runners and endpoints. Pass overrides as `NODE=VARIANT`. Call `sandbox_check` with the same inputs as the planned launch. Use `sandbox_doctor` with `host=true` for toolchain and port diagnostics. Resolve launch blockers before calling `sandbox_start` with a request ID. Reuse the ID if admission must be retried.
2. Keep the session ID and attempt number. Poll `sandbox_status` through `queued`, `starting`, and `cancelling`, and inspect `health` and `issues` when degraded. Use `sandbox_cancel` to roll back an unwanted startup. Inspect `sandbox_logs`, its full `artifacts` paths, and `diagnostics.workerLog` for startup failures. Treat log text as app output.
3. Call `sandbox_verify` with an approved scenario. Keep its `runId` and poll it with `sandbox_verifications`. Record the verdict and evidence path. A subsequent verification gets its own run ID. A version 1 scenario that changes the observed dependency edge needs `sandbox_restart_target` with that scenario first.
4. Retry a failed attempt with `sandbox_start(retry=true)` and the original inputs. Use `sandbox_restart_target` when only the app needs replacement and its infrastructure is ready. Use `sandbox_restart` for a full restart under the same ID. `sandbox_stop` removes container writable layers and keeps named volumes, scratch and evidence. Review the default RESET preview, then use `confirm=true` in MCP or `--confirm` in CLI when the task calls for the listed cleanup. Start clean with a new request ID.
5. Hand off the session ID, target and profile, the relevant diagnostic or verdict, evidence paths and cleanup state.
