# Run and diagnose an environment as an agent

**English** · [한국어](agent-runtime.ko.md)

For Devin Cloud setup, Devin CLI and the plugin, start with the [Devin guide](devin.md).

## Start with an agent session

Run the CLI with Injector's virtual environment Python. Pass absolute paths when launching from another checkout. Start returns a session ID and the worker prepares the app in the background. Use the same request ID to retry admission and a new request ID for a fresh run.

```text
python <injector>/injector.py sandbox capabilities
python <injector>/injector.py sandbox check --registry <file> --project <checkout> --target <app> --profile <profile>
python <injector>/injector.py sandbox start --registry <file> --project <checkout> --target <app> --profile <profile> --request-id <request-id>
python <injector>/injector.py sandbox status --session <id>
python <injector>/injector.py sandbox logs --session <id> --node <node> --limit 50 --wait-ms 2000
python <injector>/injector.py sandbox reset --session <id> --preview
python <injector>/injector.py sandbox reset --session <id>
```

Read the single JSON response from stdout. Use the same profile, `--variant` selections and, if applicable, `--scenario` for `check` and `start`. A successful check returns `plan` and starts no session. An error returns a nonzero exit and `error.code`, with `error.node` and `error.port` when applicable. Common codes include `unmanaged_external`, `compose_ownership`, `project_path`, `executable_unavailable`, and `port_in_use`. Check tests registered host ports and current configuration. Builds, readiness probes, and port reservation happen at launch. Poll status while it is `queued` or `starting`. For `failed` or `degraded`, inspect the affected node and its dependency logs. Log pages return a cursor for the same session and node selection. A `debug-ready` result links to a generated IntelliJ configuration for the operator.

For a headless Verifier capture, pass `--scenario <file>` at start. When ready, call `sandbox verify --session <id>` and poll status for `verification.report`. For a version 1 HTTP capture, pass `--baseline <observation.json>` to obtain a parity verdict. A version 2 recording can check its declared expectations. Each session captures the requested verification once.

Stop preserves data. Reset removes session-owned containers, dedicated volumes and networks, and managed process scratch data. Process variants can write disposable state to `INJECTOR_SANDBOX_DATA`. Logs and evidence remain available. Use process or Compose variants for headless execution. The clean Compose path accepts default project-owned storage and read-only host binds. It reports writable host mounts and shared configuration as preflight blockers. Fixed ports must be available for the selected profile.

## Register a façade, group, or Spring process

In schema 1.1, use an alias when a node exposes endpoints backed by selected process or Compose dependencies. For a façade endpoint called `api`, use `"execution": {"type": "alias", "targets": {"api": {"node": "backend", "endpoint": "http"}}}`. Declare `backend` in `dependencies`, including when `backend` is a registry import. Declare the `api` endpoint with the provider's protocol, bind and address for each exposed context. A host name with a declared mapping to the same address and a different endpoint path are supported. Use HTTP or TCP readiness to probe the façade or `"readiness": {"type": "dependencies"}` to use the provider's readiness. Other nodes can inject the façade endpoint normally.

For a stack that just groups dependencies, use `"execution": {"type": "group"}`, `"endpoints": {}`, and `"readiness": {"type": "dependencies"}`. An application group can be the launch target. RESET owns the actual workloads. Keep `external` for unmanaged services in regular `prepare` with read-only readiness probes. Sandbox preflight reports those as `unmanaged_external`.

For headless Spring Boot, register a process whose command begins with `java`, for example `"command": ["java", "-jar", "build/libs/app.jar"]`. Relative arguments and `workingDirectory` use the selected checkout. Build the JAR with the project's build command before launch. Injector resolves `springProperties` and scenario URL injections together, writes a private YAML file in runtime storage, and passes its URI with `-Dspring.config.additional-location`. Sandbox process logs mask resolved Spring environment references and secret-like keys. Stop, startup rollback and RESET remove the process configuration file.

## Connect an MCP client

Install the optional MCP requirements with Python 3.11 or newer. Run `sandbox broker start` in the local shell before connecting a client. This starts a loopback launcher outside the client's subprocess tree, so a client disconnect leaves the sandbox worker reachable. Registry environment references for MCP-launched apps come from the broker's environment.

```text
python -m pip install -r requirements-mcp.txt
python injector.py sandbox broker start
python injector.py sandbox mcp --registry <file> --project <checkout>
```

Configure the last command as the client's stdio command. To enable reviewed verification, pass `--scenario <file>` and, for HTTP parity, `--baseline <observation.json>`. The connection can operate on sessions for that registry and checkout. Call `sandbox_check` before `sandbox_start`. Both use the broker's environment. Reset previews by default in MCP. Use `preview=false` to confirm the listed scope.

## Establish the run context

Record the Injector checkout, Python executable, application checkout, reviewed registry, target and profile. For a comparison, also record the baseline, candidate and reviewed suite or scenario. Use an explicit path for each input and choose a fresh evidence path for each attempt. If the target has no reviewed registry, start with the [registration guide](../skills/injector-register-monorepo/SKILL.md).

Execute only the selected registry and workload. Keep a session started by someone else intact. The current `prepare` can replace an active session for the same registry and checkout, so use a dedicated checkout or an explicitly assigned session. Use settings references from the registry, and record variable names when values are missing.

## Use the original project commands

Run the examples with the Injector virtual environment's Python. Replace every angle-bracketed argument. If each checkout supplies its own `registry.json`, omit `--registry` consistently. Run the lines in order and continue only when the preceding check succeeds.

```text
python <injector>/injector.py validate --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py plan <app> --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py check <app> --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py prepare <app> --registry <registry> --project <checkout> --profile <profile>
```

`plan` gives the selected variants, execution runners and dependency order. `check` validates declared execution requirements. `prepare` writes JSON progress events and then a final, formatted JSON result to stdout. Capture stderr and the exit code separately. Look at the last affected node in the progress events before choosing which dependency to inspect. A `debug-ready` event means IntelliJ preparation is complete. Headless app startup requires a process or Compose variant.

### Diagnose the affected node

- **Local process** — When a process exits before readiness, follow the diagnostic path in the error if present. The original runner saves the last 64 KiB after exit. Use the session CLI for live process logs.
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

## Hand off a session

Hand off the session ID, checkout, registry, target, profile, operation, result, affected node or case, and evidence paths. Include what was verified, the cleanup result and any remaining blocker. [Session contract and verification](work-items/T-600.md)
