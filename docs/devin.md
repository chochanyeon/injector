# Use Injector from Devin

**English** · [한국어](devin.ko.md)

## Devin Cloud

Put an Injector checkout next to the application checkout in Devin's environment. Use paths visible inside that session for Injector, the registry and the application. Run Podman on that machine, with a working Linux backend and the app's build prerequisites. Supply environment references from the Devin session environment. A session ID and its local evidence belong to the machine that created them. For handoff to another VM, save the relevant report and log excerpts through the team's evidence workflow and start a new sandbox there. [Devin environment setup](https://docs.devin.ai/onboard-devin/environment)

Once the environment has Python and Podman, run from the session terminal.

```bash
export INJECTOR_ROOT="/path/to/injector"
python3 "$INJECTOR_ROOT/scripts/devin_setup.py"
python3 "$INJECTOR_ROOT/scripts/devin_setup.py" --check
```

The script installs Injector's Python dependencies into its checkout's virtual environment. The check prints one JSON object with the executable and entrypoint paths, the Compose provider version, or a prerequisite error. Use those paths for calls in the [runtime guide](agent-runtime.md). When ready, start one sandbox for the task, poll status, read affected node logs, and use Verifier where a reviewed scenario or suite is available. Include session ID, verdict, report path and cleanup result in the handoff.

To make the skill available in new Cloud sessions, open **Customize → Plugins → Add plugin → From repository**. Enter `chochanyeon/injector` and the subdirectory `plugins/injector-sandbox`. In the next session, use `/injector-sandbox:operate-injector-sandbox` and provide the Injector checkout, registry, app and profile. [Devin plugin installation](https://docs.devin.ai/product-guides/plugins#from-a-repository-a-zip-or-the-editor)

The CLI workflow runs directly inside the Devin VM. To enable tools through Devin Cloud, prepare optional dependencies with `devin_setup.py --mcp` using Python 3.11 or later. Start `sandbox broker start` in the session shell under the account and environment that need to launch the apps. In **Customize → MCPs**, add a custom **STDIO** server. Use the VM's virtual environment Python as the command and pass the VM path to `injector.py` followed by `sandbox mcp --registry <file> --project <checkout>`. Verify discovery with `sandbox_capabilities` inside the Devin session. [Devin Cloud custom MCP](https://docs.devin.ai/work-with-devin/mcp#setting-up-a-custom-mcp-server)

## Devin CLI on the host

When Devin runs locally, point it at the local Injector checkout and registry. The portable [Injector Sandbox plugin](../plugins/injector-sandbox/plugin.json) is an Agent Plugins package. Devin CLI supports installing it from the existing repository subfolder. [Devin CLI plugin formats and install commands](https://docs.devin.ai/cli/extensibility/plugins/overview)

```bash
devin plugins install chochanyeon/injector#plugins/injector-sandbox
```

The install uses your personal Devin scope. Add `--local` to keep it on this machine. [Devin plugin scopes](https://docs.devin.ai/product-guides/plugins#from-the-cli)

Set absolute paths for `INJECTOR_ROOT` and `INJECTOR_REGISTRY` in the host running Devin. Set `INJECTOR_PROJECT` to override the checkout. The plugin starts its launcher with `python` from `PATH`. The launcher uses Injector's virtual environment Python by default. Optional inputs are `INJECTOR_PYTHON`, `INJECTOR_SCENARIO` and `INJECTOR_BASELINE`. Install MCP dependencies in that virtual environment and start the broker before opening the Devin session. Then invoke `/injector-sandbox:operate-injector-sandbox`.

For a direct MCP connection, run from the project where the server should be configured. Substitute `$INJECTOR_PYTHON` with the path reported by setup.

```bash
"$INJECTOR_PYTHON" "$INJECTOR_ROOT/injector.py" sandbox broker start
devin mcp add -s local injector-sandbox -- "$INJECTOR_PYTHON" "$INJECTOR_ROOT/injector.py" sandbox mcp --registry "$INJECTOR_REGISTRY"
```

Add `--project` when using a worktree override. Pass a reviewed `--scenario` and optional `--baseline` to enable MCP verification. After changing the environment variables its workers should receive, run `sandbox broker stop` and then `sandbox broker start` from the intended shell. [Devin CLI MCP configuration](https://docs.devin.ai/cli/extensibility/mcp/configuration)
