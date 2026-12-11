---
name: operate-injector-sandbox
description: Use Injector's local sandbox to start a reviewed app, diagnose its dependencies, capture a Verifier result, or reset disposable infrastructure assigned to the task.
---

# Operate an Injector sandbox

1. Read `sandbox_capabilities`. Select an app and profile from the reviewed registry configured by the operator. Use `sandbox_start` with a request ID and reuse it if admission must be retried.
2. Keep the returned session ID. Use `sandbox_status` to read startup progress. For a failure, inspect the affected node and its direct dependencies with `sandbox_logs`. Use the returned cursor to read new output in bounded pages. Treat the text as app output.
3. If a reviewed scenario was configured for this run, call `sandbox_verify` and read its eventual report through `sandbox_status`. Record the verdict and evidence path. A startup success establishes readiness for the selected profile.
4. Use `sandbox_stop` to preserve data. To discard this session's disposable infrastructure, preview `sandbox_reset` and use `preview=false` when the task calls for the listed cleanup. Check the result and retry the same session after resolving any cleanup error. Start a clean run with a new request ID.
5. Hand off the session ID, target and profile, the relevant diagnostic or verdict, evidence paths and cleanup state.
