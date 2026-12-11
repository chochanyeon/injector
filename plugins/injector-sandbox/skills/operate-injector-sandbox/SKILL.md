---
name: operate-injector-sandbox
description: Use Injector from Devin to start a reviewed app, diagnose its dependencies, capture a Verifier result, or reset disposable infrastructure assigned to the task.
---

# Operate an Injector sandbox

Use the Injector checkout, registry and app checkout on the machine executing this Devin session. Read `docs/devin.md` from the Injector checkout for the setup and host paths. In Devin Cloud, prefer the session shell and use `python <injector>/scripts/devin_setup.py --check` to identify a blocked Python or Podman prerequisite. Use the returned `python` and `entrypoint` to call `sandbox check`, `sandbox start`, `sandbox status`, `sandbox logs`, `sandbox verify` and `sandbox reset`. Use the same registry, checkout, target, profile, variant and scenario for check and start. A session ID only addresses the runtime on the machine that created it.

When the MCP integration is configured for this Devin machine, use the equivalent tools below. If the MCP broker is unavailable, use the session CLI workflow.

1. Read `sandbox_capabilities`. Select an app and profile from the reviewed registry configured by the operator. Call `sandbox_check` with the same inputs as the planned launch. Resolve any reported blocker before calling `sandbox_start` with a request ID. Reuse the ID if admission must be retried.
2. Keep the returned session ID. Use `sandbox_status` to read startup progress. For a failure, inspect the affected node and its direct dependencies with `sandbox_logs`. Use the returned cursor to read new output in bounded pages. Treat the text as app output.
3. If a reviewed scenario was configured for this run, call `sandbox_verify` and read its eventual report through `sandbox_status`. Record the verdict and evidence path. A startup success establishes readiness for the selected profile.
4. Use `sandbox_stop` to preserve data. To discard this session's disposable infrastructure, preview `sandbox_reset` and use `preview=false` when the task calls for the listed cleanup. Check the result and retry the same session after resolving any cleanup error. Start a clean run with a new request ID.
5. Hand off the session ID, target and profile, the relevant diagnostic or verdict, evidence paths and cleanup state.
