# Injector

**English** · [한국어](README.ko.md)　|　[Quick start](#quick-start) · [Parcel demo](#what-should-three-parcels-cost) · [Command reference](docs/local-guide.md) · [Project status](docs/status.md)

**Pick an app to debug. Injector prepares its dependencies in order and supplies the addresses and settings it needs.** Set a breakpoint in IntelliJ or run the JVM app headlessly. When you need evidence that a fix works, use the bundled **Verifier** to compare test results and service calls across revisions.

![Injector reads a profile and target from registry.json, prepares dependencies and supplies settings to IntelliJ or a headless JVM.](docs/images/injector.svg)

Suppose you switch from a stub to the real Catalog service. Now you need another database and a different API address. Record those relationships once in the [registry](examples/demo/registry.json) so teammates and agents can inspect the same launch plan.

## Quick start

Start in the repository root with **Python 3.10 or newer**. The `plan` command prints the startup order as JSON without launching services or generating files. You can skip the JDK, Podman and IntelliJ for this step.

**macOS**

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

**Windows · PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, use `.\.venv\Scripts\python.exe` in place of `python` for installation and all subsequent commands.

Try changing just Catalog in the second command. A **profile** selects a combination of services. A **variant** selects how one service runs.

```sh
python injector.py plan platform-service --project examples/demo --profile dummy
python injector.py plan platform-service --project examples/demo --profile dummy --variant catalog=real
```

![Startup order. In dummy, Catalog follows Redis. Selecting real adds PostgreSQL between them and changes the Catalog port from 19081 to 19082.](docs/images/catalog.svg)

The `order` array grows from four steps to five. During preparation, Injector uses the [selected Catalog port](examples/demo/registry/nodes/catalog.json) to set [CATALOG_URL in the app](examples/demo/registry/nodes/platform-service.json). The override applies to this request only.

To run a real app without an IDE or containers, skip to the [parcel demo](#what-should-three-parcels-cost).

## Debug from the dashboard

### Use Podman

The default demo needs JDK 17+, IntelliJ IDEA and Podman. Follow the [Podman setup instructions](docs/local-guide.md#use-podman). If the machine is stopped, run `podman machine start`, then open the dashboard. The dashboard labels are in Korean.

```sh
python injector.py serve --project examples/demo --open
```

**1. Read the launch order.** Choose the `real` profile and `platform-service`. The right pane shows the plan before anything starts.

![Dashboard with the real profile selected. Redis, PostgreSQL, Catalog, a Vault mock and the IntelliJ app are waiting to start.](docs/images/launch-plan.png)

**2. Find out why PostgreSQL is there.** Select `catalog` in the dependency graph. Arrows point toward the services a node uses. The app and Catalog share Redis, so Injector prepares it once.

![Selecting Catalog highlights the link from platform-service and the two dependencies, Redis and PostgreSQL.](docs/images/dependency-graph.png)

**3. Set a breakpoint.** Click **실행 조건 확인** (check), then **실행 환경 준비** (prepare). Open `examples/demo/pom.xml` in IntelliJ, debug `Injector-real-platform-service` and [send a demo request](http://127.0.0.1:19080/demo). When finished, stop the app in the IDE and click **의존성 종료** (stop dependencies). Closing the browser leaves services running.

[Prepare before IntelliJ starts](docs/local-guide.md#prepare-automatically-before-intellij-run-or-debug) · [Run the same workflow from the CLI](docs/local-guide.md#prepare-an-environment-in-the-browser)

## What should three parcels cost?

The [parcel quote demo](examples/demo/parcel-quote/README.md) has one rule. **Add a 200-cent handling fee for three or more packages.** The baseline misses the fee at exactly three packages. What will the fix return?

Set up the Python environment from the [quick start](#quick-start), then run the command below from the repository root. You'll need Git, JDK 17+ and free TCP ports 19841–19843. If `JAVA_HOME` is unset, the demo locates the JDK through Java on PATH for this run only. The first run may take longer while Gradle and its dependencies download.

```sh
python examples/demo/parcel-quote/seed.py --verify
```

Each run creates a fresh Git checkout, boots the app, sends the HTTP request, stops the three processes and compares revisions. [On Windows with JDK 25](docs/work-items/T-1060.md#verification), the first run took 56 seconds and the repeat took 40 seconds.

**On success**, the final JSON includes `httpVerdict: PASS`, `baseCents: 1200`, `totalCents: 1400`, `cleanup: reset`, `verdict: supported` and `currentness: current`. [Troubleshooting and manual steps](examples/demo/parcel-quote/README.md)

**Does the candidate call the right services?** Injector starts a Spring Boot gateway and two local HTTP fixtures. The token URL comes from an environment variable, the carrier URL from generated Spring YAML, and the region from a JVM property.

![The gateway fetches a token, requests the regional carrier rate of 1,200 cents and returns 1,400 cents including handling.](docs/images/quote.svg)

`sandbox verify` checks for an observed carrier call and a gateway response with HTTP 200, a total of 1,400 cents and region `test-lab`. Missing call evidence prevents a pass.

**Did that one-line change fix the bug?** Separately, `verify-change` runs the same pricing JUnit test twice on the baseline and twice on the candidate.

![At three packages, the baseline checks greater than three and fails twice at 1,200 cents. The candidate includes three, adds 200 cents and passes twice.](docs/images/threshold.svg)

In the [recorded run](docs/work-items/T-1040.md#verification), both baseline attempts failed for the expected reason and both candidate attempts passed. This supports the claim about **the fee at three packages**. For everyday edits to pricing, start with `:pricing:test`.

## Bring your own project

### Validate an application registry

[Register one app](docs/local-guide.md#validate-an-application-registry) and its direct dependencies. Run `validate` to check references, `plan` to inspect the order and `check` to catch launch issues. An agent can [draft the registration](docs/local-guide.md#use-an-llm-for-monorepo-onboarding) for review.

### Start an application registered in another checkout

Use [registry imports](docs/local-guide.md#start-an-application-registered-in-another-checkout) to connect services from another repository. Select the source with `--project` and the runtime definition with `--registry`.

| Question | Example or guide |
|---|---|
| Which settings does Spring read? | [YAML and JVM properties](examples/spring-config/README.md) |
| Did an HTTP request reach the intended service? | [Record and compare one call](examples/demo/http-observation/README.md) |
| What changed between checkout and the Kafka delivery event? | [Shop with six JVM services](examples/demo/monorepo/README.md) |
| How can an agent start and clean up a session? | [Sandbox operations](docs/agent-runtime.md) · [Devin and MCP](docs/devin.md) |
| Which checks should run, and what do their results mean? | [Change policies](docs/change-verification.md) · [Verifier](verifier/README.md) |

> The sandbox manages startup and cleanup. Builds and processes use the local account's filesystem and network permissions. Use trusted checkouts and execution definitions.

## Check and verify the repository

When developing Injector itself, start with the [work index](docs/index.md). The quick check uses Python and Node.js. Full verification exercises live services and has [additional prerequisites](docs/local-guide.md#check-and-verify-the-repository).

```sh
python verifier/verify_environment.py check
python verifier/verify_environment.py sandbox
python verifier/verify_environment.py verify
```

Use `sandbox` for live Podman, Gradle and MCP coverage independently of the demo builds. Install `requirements-mcp.txt` first. All three commands save `report.json` and stage logs under `.local/`. [Design](docs/design.md) · [Verification history](docs/validation-history.md)
