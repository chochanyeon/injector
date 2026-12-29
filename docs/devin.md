# Use Injector from Devin

**English** · [한국어](devin.ko.md)

The plugin includes a [change verification workflow](change-verification.md) for user requests, repository requirements or changes that need additional evidence. Set up a reviewed policy and register the standalone Verifier MCP or add it to the sandbox MCP.

## Devin Cloud

Put an Injector checkout next to the application checkout in Devin's environment. Use paths visible inside that session for Injector, the registry and the application. Run Podman on that machine, with a working Linux backend and the app's build prerequisites. Supply environment references from the Devin session environment. A session ID and its local evidence belong to the machine that created them. For handoff to another VM, save the relevant report and log excerpts through the team's evidence workflow and start a new sandbox there. [Devin environment setup](https://docs.devin.ai/onboard-devin/environment)

Once the environment has Python and Podman, run from the session terminal.

```bash
export INJECTOR_ROOT="/path/to/injector"
python3 "$INJECTOR_ROOT/scripts/devin_setup.py"
python3 "$INJECTOR_ROOT/scripts/devin_setup.py" --check
```

The script installs Injector's Python dependencies into its checkout's virtual environment. The check prints one JSON object with the executable and entrypoint paths, the Compose provider version, or a prerequisite error. Use those paths for calls in the [runtime guide](agent-runtime.md). When ready, start one sandbox for the task, poll status, read affected node logs, and use Verifier where a reviewed scenario or suite is available. Include session ID, verdict, report path and cleanup result in the handoff.

Add `--java-min`, repeatable `--port` and `--fixture` options, or `--registry` with `--target` to include host or target diagnostics in the setup report. Host-only diagnostics also run directly with `sandbox doctor --host`. For verification without a running sandbox, use the [change policy setup check](change-verification.md) with `--change-only --check --project PROJECT --change-policy POLICY`.

To make the skill available in new Cloud sessions, open **Customize → Plugins → Add plugin → From repository**. Enter `chochanyeon/injector` and the subdirectory `plugins/injector-sandbox`. In the next session, use `/injector-sandbox:operate-injector-sandbox` and provide the Injector checkout, registry, app and profile. [Devin plugin installation](https://docs.devin.ai/product-guides/plugins#from-a-repository-a-zip-or-the-editor)

The CLI workflow runs directly inside the Devin VM. To enable tools in Cloud, generate the STDIO configuration on that VM using the commands below. In **Customize → MCPs**, add a custom **STDIO** server with the generated `command` and `args`. Verify discovery with `sandbox_capabilities` inside the session. [Devin Cloud custom MCP](https://docs.devin.ai/work-with-devin/mcp#setting-up-a-custom-mcp-server)

## Devin CLI on the host

When Devin runs locally, point it at the local Injector checkout and registry. The portable [Injector Sandbox plugin](../plugins/injector-sandbox/plugin.json) is an Agent Plugins package. Devin CLI supports installing it from the existing repository subfolder. [Devin CLI plugin formats and install commands](https://docs.devin.ai/cli/extensibility/plugins/overview)

```bash
devin plugins install chochanyeon/injector#plugins/injector-sandbox
```

The install uses your personal Devin scope. Add `--local` to keep it on this machine. [Devin plugin scopes](https://docs.devin.ai/product-guides/plugins#from-the-cli)

The plugin installs `/injector-sandbox:operate-injector-sandbox`. Generate the MCP entry once on each machine using the machine's checkout and approved paths. The output uses the virtual environment's absolute Python executable and works with a `python3`-only path on macOS. On Windows, run the same generator with the setup Python or `.venv/Scripts/python.exe`.

Set `INJECTOR_ROOT`, `INJECTOR_REGISTRY` and `INJECTOR_PROJECT` to the Injector checkout, reviewed registry, and default application checkout.

```bash
python3 "$INJECTOR_ROOT/scripts/devin_setup.py" --mcp
python3 "$INJECTOR_ROOT/scripts/devin_setup.py" --mcp-config --registry "$INJECTOR_REGISTRY" --project "$INJECTOR_PROJECT"
```

Merge the generated `mcpServers` entry into `~/.config/devin/mcp_config.json` on macOS or `%APPDATA%\devin\mcp_config.json` on Windows to use it across worktrees. For other platforms and scopes, see the [Devin CLI MCP configuration](https://docs.devin.ai/cli/extensibility/mcp/configuration).

Add one or more `--project-root <directory>` entries to approve alternate checkouts. Use `project` in check, start, list, or doctor to select one. The default checkout is always included. Add reviewed `--scenario <file>` and `--baseline <file>` entries for verification. To select defaults, also pass `--default-scenario` or `--default-baseline` with an approved path. The first launch request starts the broker with the MCP process's environment. Check `sandbox_doctor` for broker health and startup metadata. To apply changed environment variables, run `sandbox broker refresh` from the intended shell. If Windows reports `broker_external_required`, run `sandbox broker start` from that shell before calling the MCP tools.

`sandbox broker status` and `sandbox_doctor` compare the startup Git revision and SHA-256 of executable sources against the current checkout. Compare `runtime.sourceDigest` with `checkoutSourceDigest`. `sourceChanged: true` includes uncommitted edits. For `stale: true`, run the returned `refreshCommand` from the intended shell and recheck status. A null comparison means evidence was unavailable. Legacy brokers fall back to revision checks.

Compare CLI status and MCP status using `sessionIdentity.scopeId`, sessionId, attempt and the node PID plus createdAt. Check `controlPlane.warnings` on MCP replies. For `stale_adapter` reconnect MCP. For `stale_broker` use the broker refresh command. Inventory reads use the current checkout. For a session or process identity change read status again and inspect ownership before retrying any mutation.

On Windows, Verifier MCP uses the worker's broker for planning, status and gates when it is running. Refresh an older broker before using plan diagnostics or failed checkout retention. Start the broker from the environment you intend to verify.

If `sandbox_capabilities` or `sandbox_doctor` reports `changeVerification.configured: false`, draft and review a [verification policy](change-verification.md). Regenerate the existing entry with the same flags and `--change-policy POLICY`. If the sandbox entry uses a service directory as its default project, generate a separate Verifier entry with `--change-only --mcp-config --project GIT_ROOT --change-policy POLICY`. Merge the generated entry on the machine where Devin runs, reconnect, and use `change_doctor` to check the policy before starting a run.
