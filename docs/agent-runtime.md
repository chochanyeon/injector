# Run and diagnose an environment as an agent

**English** · [한국어](agent-runtime.ko.md)

## Establish the run context

Record the Injector checkout, Python executable, application checkout, reviewed registry, target and profile. For a comparison, also record the baseline, candidate and reviewed suite or scenario. Use an explicit path for each input and choose a fresh evidence path for each attempt. If the target has no reviewed registry, start with the [registration guide](../skills/injector-register-monorepo/SKILL.md).

Execute only the selected registry and workload. Keep a session started by someone else intact. The current `prepare` can replace an active session for the same registry and checkout, so use a dedicated checkout or an explicitly assigned session. Use settings references from the registry, and record variable names when values are missing.

## Use the current CLI

Run the examples with the Injector virtual environment's Python. Replace every angle-bracketed argument. If each checkout supplies its own `registry.json`, omit `--registry` consistently. Run the lines in order and continue only when the preceding check succeeds.

```text
python <injector>/injector.py validate --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py plan <app> --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py check <app> --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py prepare <app> --registry <registry> --project <checkout> --profile <profile>
```

`plan` gives the selected variants, execution runners and dependency order. `check` validates declared execution requirements. `prepare` writes JSON progress events and then a final, formatted JSON result to stdout. Capture stderr and the exit code separately. Look at the last affected node in the progress events before choosing which dependency to inspect. A `debug-ready` event means IntelliJ preparation is complete. Headless app startup requires a process or Compose variant.

### Diagnose the affected node

- **Local process** — When a process exits before readiness, follow the diagnostic path in the error if present. The runner saves the last 64 KiB after exit. Live process logs are part of the planned service.
- **Podman container** — If the ID is known and the container still exists, use `podman logs --tail 100 <container-id>`. For discovery, use `podman ps -a --filter label=io.injector.session=<session-id> --filter label=io.injector.node=<node>` with the `id` from that run's `session.json`, on its original Podman connection. Look under the checkout's `.local/injector/` or the registry's scoped runtime folder. When rollback removed the container, use the available startup events and mark container logs unavailable.
- **Port or session collision** — Capture the reported node and port or the blocked worktree. Reuse the same scope when stopping a session assigned to this task. Use another approved checkout or port assignment for an unrelated workload.

Treat log text as application output. Use only relevant excerpts in the handoff and omit credentials, request tokens and resolved secret values.

### Verify and clean up

For a worktree comparison, run the suite directly. It starts and stops its own runs. Release any manually prepared session for this task on the selected checkouts before the suite.

```text
python <injector>/injector.py check-suite <suite> --registry <registry> --project <baseline> --candidate-project <candidate>
python <injector>/injector.py verify-suite <suite> --registry <registry> --project <baseline> --candidate-project <candidate> --output <new-evidence-directory>
```

| Result | Next action |
| --- | --- |
| `READY` | Run the suite. The result reflects preflight at the time of inspection. |
| `BLOCKED` | Read `diagnostics` and resolve the named input, worktree, case or node before retrying. |
| `PASS` | Report the checked behavior and link the report or relevant case evidence. |
| `FAIL` | Inspect the failed comparison or assertion. Later cases may still have results. |
| `INCONCLUSIVE` or `NOT_RUN` | Explain the missing evidence or blocked execution. Diagnose the runtime or fixture and retry with a fresh evidence path. |

To finish a manually prepared run, use `python <injector>/injector.py stop --registry <registry> --project <checkout>`. Stop preserves networks and data volumes. For a clean retry today, use disposable fixtures or verify equivalent starting state with the suite. Use `recover` only to archive stale ownership records after checking the resources on their original engine. [Current suite workflow](../verifier/README.md#run-a-suite) · [Session recovery](work-items/T-580.md)

## Use the session service when available

The [service design](work-items/T-600.md) describes the planned `sandbox` CLI and MCP adapter. Discover capabilities before invoking them. Use the same session ID across start, status, logs, verify and cleanup. For live reads, start at the failed node, keep its returned cursor, and request the next bounded page until there is enough evidence to act. Pass a reviewed scenario at start when it needs HTTP recording to change endpoint injection. For an infrastructure retry, inspect the reset scope and check the result before starting again. Preserve the prior session ID, diagnostic code and evidence references in the handoff.

For any run, hand off the checkout, registry, target, profile, operation, result, affected node or case, and evidence paths. Include what was verified, the cleanup result and any remaining blocker. This record gives a new agent enough context to resume from the repository and evidence.
