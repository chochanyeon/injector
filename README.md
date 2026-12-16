# Injector POC

**English** · [한국어](README.ko.md)

Injector prepares local dependencies and supplies JVM options, environment variables, and Spring configuration for applications you debug in IntelliJ IDEA. Verifier compares recorded local behavior and supports Gradle-based Spring upgrade checks. [Verifier guide](verifier/README.md)

Start with the [work index](docs/index.md) when resuming development. Each work item records its design, implementation, verification, and resume point. The repository root contains Injector itself. The HTTP observation demo shows how to record a dependency and compare the same scenario across two worktrees. [HTTP observation demo](examples/demo/http-observation/README.md)

The shop monorepo demo exercises six JVM services, shared PostgreSQL and Redis, Kafka delivery, and WireMock for pricing and Vault KV v2. Its checkout scenario compares correlated HTTP and Kafka activity across worktrees. [Shop monorepo demo](examples/demo/monorepo/README.md)

The parcel quote demo combines a Gradle Spring Boot gateway, a pricing library and two loopback HTTP fixtures. Use it to exercise headless registration, Spring configuration and repeatable baseline/candidate evidence. [Parcel quote dogfood](examples/demo/parcel-quote/README.md)

```text
injector/
├── injector.py          # Injector CLI
├── verifier/            # Gradle upgrade checks and observation comparison
├── schemas/             # Registry and HTTP observation contracts
├── tests/               # Injector tests
├── docs/                # Design and verification records
└── examples/demo/       # Example target project
    ├── pom.xml
    ├── src/main/java/poc/
    ├── config/project.json
    ├── docker/
    └── .run/            # Generated IntelliJ configurations (ignored by Git)
```

Run CLI examples from the repository root. Open the demo as a separate project in IntelliJ.

## Prerequisites

- JDK 17 or newer with `java` and `javac` on PATH
- Python 3.10 or newer
- Podman on PATH. Start the Podman machine before preparing an environment.
- IntelliJ IDEA. Open `examples/demo/pom.xml` as a Maven project.

On macOS, install the dependencies in a virtual environment at the repository root.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

On Windows, run the following in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Use Podman

Start your Podman machine on macOS or Windows with `podman machine start`. The Python requirements install `podman-compose`, which Injector and Verifier use as the Compose provider. Run them with the virtual environment's Python so they can find the provider. [Podman Compose](https://docs.podman.io/en/latest/markdown/podman-compose.1.html)

On macOS, start the dashboard with:

```sh
.venv/bin/python injector.py serve --open
```

On Windows PowerShell, start it with:

```powershell
.\.venv\Scripts\python.exe injector.py serve --open
```

Podman is the container engine for the dashboard, CLI, and Verifier. Add `"containerEngine": "podman"` at the registry root to declare it explicitly. Existing registries without the field also use Podman.

If an old container session blocks preparation, stop its workloads in the original engine or connection first. Run `python injector.py recover --registry registries/my-monorepo` with the same registry and checkout. Recovery archives the session record and leaves running workloads untouched. [Recovery and verification](docs/work-items/T-580.md)

## Prepare an environment in the browser

- **macOS:** Double-click **`Start-Injector.command`** in Finder. Terminal runs the server and opens the default browser.
- **Windows:** Double-click **`Start-Injector.vbs`** to open the default browser.

Both use `http://127.0.0.1:18770` and reuse a running Injector server. Keep the server's Terminal window open on macOS. If a ZIP download lost the executable bit, run `chmod +x Start-Injector.command` once.

Click **Server shutdown** (**서버 종료**) at the top of the dashboard to exit the local web server. Managed containers and local processes keep running. To stop those resources as well, click **Stop dependencies** (**의존성 종료**) first and wait for it to finish.

1. Use **Registry file → Choose file** (**Registry 파일 → 파일 선택**) to load a registry with `projectRoot`. Use **Project folder** (**프로젝트 폴더**) to override the checkout or supply the source path for a central registry without `projectRoot`. Filenames and extensions are unrestricted. A directory path uses the `registry.json` inside it. Leave **Registry file** empty to load `registry.json` from the source folder.
2. Select `dummy` or `real` and choose `platform-service`.
3. Review the execution order and click **Prepare environment** (**실행 환경 준비**). Redis starts before Catalog. With `real`, PostgreSQL also starts before Catalog.
4. After preparation, open `examples/demo/pom.xml` and Debug **`Injector-dummy-platform-service`** or **`Injector-real-platform-service`**. Check the response at `http://127.0.0.1:19080/demo`.
5. Stop the app in the IDE. Use **Stop dependencies** (**의존성 종료**) to stop Injector-managed processes and containers. Closing the browser leaves both the server and the dependencies running.

Injector remembers the last successfully loaded project folder and registry file. The next launch preselects and loads them. If either path has disappeared, the dashboard shows a notice and uses the server's startup selection. An explicit `serve --project` takes precedence when starting a new server. Injector stores only the paths in its Git-ignored `.local/web-selection.json`.

Stop the app in the IDE before changing profiles. Preparing again replaces resources from the previous Injector session for that project. Ports in use by other programs and existing Compose services are treated as conflicts. Container volumes and Compose networks are preserved.

Use **Check execution requirements** (**실행 조건 확인**) before preparing to check the selected app, profile, variants, and their dependencies. The result identifies the first blocker in the declared settings or execution definitions. The check leaves services and generated files untouched. Prepare still checks host resolution, port conflicts, and service readiness.

`python injector.py check platform-service --project examples/demo --profile dummy` runs the same check from the CLI. Pass `--registry` for a shared registry and `--variant NODE=VARIANT` to test an override. Success prints the execution order and any IntelliJ metadata as JSON. A failed check reports the first blocker and exits with code 1.

Register each required Compose `depends_on` service in the calling node's dependency graph. For each registered host endpoint, the checker compares its port and transport with the service's fixed publication. With host networking, the host and bind ports must agree. Compose configuration and startup both receive the node's resolved environment. For an IntelliJ target, the check reports the module and main class for confirmation in the imported IDE project.

Selecting the source folder's own `registry.json` explicitly uses the same execution session as leaving the Registry field empty. When a managed process exits before readiness, the error identifies the node and the path to its local diagnostic file when available. The file retains the last 64 KiB of process output and can contain application data. The browser and CLI show its path.

When a Compose file is nested, Injector uses the source-root `.env` as a fallback if the Compose directory has no `.env`. Set `COMPOSE_ENV_FILES` to one file to override this choice, or set `COMPOSE_DISABLE_ENV_FILE=1` to disable automatic `.env` loading.

On Windows, use a `Containerfile` at the build context root with the bundled `podman-compose`. For a custom build file, build with `podman build -f` and point the Compose service at the resulting image. [Podman build options](https://docs.podman.io/en/stable/markdown/podman-build.1.html)

You can also select `support-console`. It uses the same Java main class. Debug `Injector-<profile>-support-console` and check `http://127.0.0.1:19084/demo`. Both demo apps call Catalog. Redis, PostgreSQL, and the Vault mock exercise environment preparation and the dependency graph.

Use the Python executable from your environment. Without activation, substitute `.venv/bin/python` on macOS or `.\.venv\Scripts\python.exe` on Windows. With neither `--project` nor `--registry`, `prepare` reads `registry.json` from the current directory.

```powershell
python injector.py prepare platform-service --project examples/demo --mode dummy
python injector.py prepare platform-service --project examples/demo --mode real
python injector.py plan platform-service --project examples/demo --profile dummy --variant catalog=real
python injector.py prepare platform-service --project examples/demo --profile dummy --variant catalog=real
python injector.py stop --project examples/demo
python injector.py serve --open
```

The **Per-node execution** panel (**노드별 실행 방식**) updates the execution order and graph. On the CLI, pass `--variant NODE=VARIANT` once per node. The override applies to the request. A newly required dependency must have an entry in the profile's `selections`. Injector regenerates the IntelliJ configuration under the same app and profile name.

Use `--profile local-dev` for an explicit profile. `--mode dummy` resolves to one of `dummy`, `local-mock`, and `mock`, while `--mode real` resolves to `real` or `local-real`. Use `--profile` if more than one alias exists.

Process and Compose variants launch workloads. Registry schema 1.1 adds aliases for owned endpoints and groups for dependency-only targets. Regular `prepare` can probe unmanaged `external` dependencies. JVM and Spring YAML injection work on IntelliJ targets and processes using the `java` executable. Compose accepts environment injection, while JVM options belong in the service's own command. An IntelliJ app used as a dependency needs a process or Compose variant for automatic startup. Injector rejects secret values that would be persisted as XML environment variables or VM properties.

## Edit registry files

1. Select the source folder and the registry file and click **Edit registry** (**Registry 편집**). The editor can open existing files with JSON syntax errors. **Change folder** (**폴더 변경**) opens another worktree. For a split registry, choose the root or a node file from **Configuration file** (**설정 파일**).
2. **Validate** (**검증**) checks JSON syntax, schema, references, and cycles in the profile plans. Syntax errors show the line and column.
3. **Save** (**저장**) validates again before writing and refreshes the application and profile lists.

Expand **Autocomplete** (**자동완성**) in the root file to search for unregistered node JSON files by path and apply a choice to `nodeFiles`. In a declared node file, select a variant and use the forms to add a dependency, add an injection rule, or edit execution settings. The injection form offers endpoint and address choices supported by the dependency variants selected for that caller variant. **Apply to draft** (**초안에 반영**) updates the JSON in the editor. Click **Save** to write the selected file.

Under **Injection rules** (**주입 규칙**), select an existing rule to edit its key, channel or source, or remove it from the draft. Validation identifies a conflicting key and its settings layer in the affected profile.

**Collapse** (**접기**) keeps the draft, and reopening the editor for the same selection restores it. **Close** (**닫기**) and Esc ask before discarding unsaved edits. Saving checks both the open file and its parent registry for changes on disk. On a conflict the draft stays open. Copy any edits you want to keep before choosing **Reload file** (**파일 다시 읽기**).

The native file and folder dialogs open on the desktop running Injector. When using a remote preview, type the path if the host desktop is inaccessible. Restart an existing Injector server after installing an update to use its new API.

## Watch container readiness

Under **준비 현황 → 컨테이너 상태**, the dashboard checks the selected app's Compose services every three seconds after each response. It finds existing containers by Compose project and service labels, including services started outside Injector. It uses the registry's HTTP, TCP, or Compose health check. A Podman `unhealthy` result prevents readiness even when the endpoint responds. Multiple replicas sharing a host endpoint cannot be checked individually through that endpoint.

The default **자동 · 선택한 앱 우선** scope shows the selected engine's running containers when the selected app has no running Compose match. Select **전체 컨테이너 · 실행 중** to see that list directly. This list uses container health checks and identifies containers without one. Compose readiness in the graph follows the registry's project and service labels.

The browser remembers the scope and the selected profile, app, variants and IntelliJ XML path for each checkout and registry. **최초 확인** starts a new observation when the page reloads.

## View the dependency graph

The graph shows the applications in the selected profile and the infrastructure they use. Arrows point from each node to its direct dependencies. A shared dependency is shown once.

The graph opens for the selected app. Use **Display scope** (**표시 범위**) to switch apps or show all apps. Select a node to highlight its direct connections. The details show which nodes it uses and which nodes use it. **Direct dependencies** (**직접 의존성 목록**) shows the relationships as text.

A Compose node shows **실행 중** while its container is running and **준비 완료** once its registry readiness check passes. The graph refreshes its own display scope about every three seconds.

Use the header navigation to move between execution, dependencies, and verification. Preparation status, progress, and execution order appear together. Expand **Progress log** (**진행 기록**) for individual events.

The **준비 현황** panel highlights completed preparation and keeps its progress bar filled. The container panel shows how many of the selected application's Compose services are currently ready. During shutdown, each managed resource changes to **종료됨** after cleanup.

In the demo, **All apps** (**전체 앱**) shows both apps sharing Catalog and the Vault mock. Both `platform-service` and Catalog connect to Redis. The `dummy` profile has five nodes. The `real` profile adds PostgreSQL as a Catalog dependency.

## Verify worktrees in the browser

Open **Verification** (**검증**). The active project is the baseline. Select a candidate worktree and suite JSON. **Preflight** (**사전 점검**) lists blockers by worktree, scenario, or node. **Run suite** (**스위트 실행**) uses the same Verifier logic and reports the verdict for each case. Copy the report path from the result. The server saves evidence under its `.local/verification/` folder.

Reloading the page restores the latest suite inputs and result for the same project while the same server is running. Expand **HTTP·Kafka 관측 비교** to compare two existing observation JSON files. [Verifier suite format](verifier/README.md#run-a-suite)

Open **Saved verification history** (**저장된 검증 기록**) to revisit up to 20 recent web runs for the loaded baseline project, including after a server restart. Select a scenario to see its verdict, changed values, and baseline and candidate recordings. The history reads the web server's `.local/verification/` folder.

## Use local hostnames

Specify a name such as `catalog.local.test.com` in an endpoint's `addresses.host.host` and register the same name in `nameMappings`.

```json
{"hostname": "catalog.local.test.com", "address": "127.0.0.1", "method": "hosts"}
```

```sh
.venv/bin/python injector.py hosts preview --project examples/registry
sudo .venv/bin/python injector.py hosts apply --project examples/registry
sudo .venv/bin/python injector.py hosts remove --project examples/registry
```

On Windows, use `.\.venv\Scripts\python.exe` and run `apply` and `remove` from an elevated PowerShell. On macOS, run those two commands with `sudo`. Preview works without elevation.

`examples/registry` illustrates the declaration. Use your actual project path for runtime changes. Injector preserves matching manual entries and reports conflicts. `remove` deletes only the entries owned by that project. Run it with the old path before moving the project.

Use `method: external` for an existing OS resolver. Prepare checks that the selected graph's registered names resolve only to the expected IP. Manage hosts changes with the commands above and use Compose service names or `extra_hosts` inside Compose.

## Run the legacy demo

Run the following from the repository root. The first run downloads the container images.

```powershell
python injector.py up --profile mock --infra postgres redis kafka
```

This starts WireMock and the selected infrastructure, waits for readiness, and creates `examples/demo/.run/Injector-mock.run.xml`. Start the main app from IntelliJ.

1. Open `examples/demo/pom.xml` as a separate project and choose JDK 17 or newer.
2. Select `Injector-mock` after Maven import.
3. Set a breakpoint on the `body = ...` line in `src/main/java/poc/Main.java`.
4. Start Debug and call `http://localhost:18080/demo`.

At the breakpoint, inspect the `injector.profile` system property, `DEMO_MESSAGE`, and the API call. The `downstream` field contains the downstream JSON as a string.

To switch to the real sample API, stop the main app, run the following, and Debug the `Injector-real` configuration.

```powershell
python injector.py up --profile real --infra postgres redis kafka
```

The `mock` profile uses WireMock. The `real` profile uses the Java Catalog app. They listen on different ports, so the legacy `up` leaves the previous dependency running when switching profiles.

## Run without an IDE

```powershell
python injector.py run --profile mock
```

Run the matching `up` first. `run` compiles the Java source and runs the main app in the foreground. Stop it with Ctrl+C.

To run the main app in a container, stop any instance running in IntelliJ or on the CLI first.

```powershell
python injector.py up --profile mock --main-container
```

## Check and verify the repository

Run from the repository root with the virtual environment's Python. Install `requirements.txt` for both commands. The quick check needs Python 3.10+ and Node.js with `node --test`. It runs the Python suite with live integrations disabled, the web tests, and the launcher check on macOS.

```text
python verifier/verify_environment.py check
python verifier/verify_environment.py verify
```

Full verification also needs Python 3.11+ for MCP, JDK 17+, a working Linux Podman backend, and Git with Bash. On Windows use Git for Windows with Git Bash. The runner creates a fresh Python environment, builds Spring Boot and the shop, starts an isolated WireMock Vault, and enables all applicable Python integrations, including Podman and STDIO MCP. It runs the Node.js tests, the JVM baseline record and comparison, and the Verifier Git worktree cases. The shop suite exercises PostgreSQL, Redis, Kafka, WireMock, and Loki. Maven comes from `PATH` or a checksum-verified distribution. Gradle uses the repository wrapper.

Both commands print a JSON verdict and save `report.json` and stage logs under `.local/check-tests-*` or `.local/full-tests-*`. Read the first failed stage and its log. Use `--output` to choose a new evidence directory. Full verification allows only checks for a different OS to be skipped. CI runs the same entry points and uploads their evidence. For an application registered with Injector, use `check-suite` and `verify-suite` with its reviewed scenarios. [Project check and verify](docs/work-items/T-720.md) · [Verifier suite commands](verifier/README.md#run-a-suite)

## Legacy configuration and commands

The legacy configuration lives at `examples/demo/config/project.json`. Profile values override shared environment variables, and profile VM options follow the shared list.

```powershell
python injector.py plan --profile real --infra redis
python injector.py generate --profile real
python injector.py down
python -m unittest discover -s tests -v
```

`plan` displays environment variable names. `generate` writes the IntelliJ and Compose configurations without starting containers. Git ignores generated files under `.run/Injector-*.run.xml` and `.local/` because they contain runtime settings. The committed database password is a fixed demo value. Keep real credentials out of the repository.

`down` removes the `injector-poc` containers and network. It preserves volumes, but the current anonymous volumes are not guaranteed to reconnect to a subsequent `up`. Data retention and initialization remain open design items.

## Legacy demo ports

| Service | Host address |
|---|---|
| Main app | `localhost:18080/demo` |
| WireMock | `localhost:18081` |
| Catalog | `localhost:18082` |
| PostgreSQL | `localhost:15432`, database and user `demo` |
| Redis | `localhost:16379` |
| Kafka | `localhost:19092` |

Use Compose service names and internal ports between containers. Published ports bind to loopback. Blocking outbound traffic is outside the POC scope.

## Verification and limits

The legacy demo was checked with the following scenarios.

- Configuration merge and generated files with Korean text, XML special characters, and JVM options containing spaces
- Java 17 target compilation with JDK 25
- WireMock mapping responses, PostgreSQL queries, Redis PING, and Kafka topic creation
- IntelliJ IDEA 2025.3.3 with JDK 21, both profiles, and breakpoint pause and resume
- IntelliJ calls to WireMock and the real Catalog with injected JVM options and environment variables
- Dockerized main app calling both downstream variants at their internal addresses

The Java app receives infrastructure settings. Its own code exercises Catalog, while PostgreSQL, Redis, and Kafka were verified separately. The legacy workflow uses fixed profiles and ports for one environment. For current registry-based features such as prepare, session handling, and their limits, see the [work index](docs/index.md) and [project status](docs/status.md). The [design](docs/design.md) records broader decisions, and the [verification history](docs/validation-history.md) records the original procedures. Python, JSON, Compose, and generated IDE files are POC choices.

## Use a local Vault API mock

```powershell
python injector.py up --profile mock --vault-service orders
python injector.py vault-demo --vault-service orders
python injector.py vault-demo --vault-service payments
```

A separate WireMock container serves local values using a Vault KV v2 response. The demo client reads its message and feature flag from that response. The mock uses local authentication data.

The services share an address and port and use names in their paths, such as `/v1/secret/data/orders` and `/v1/secret/data/payments`. They can return different values for the same key in the `data.data` object. [Orders data](examples/demo/docker/vault-mock/__files/orders.json) · [Payments data](examples/demo/docker/vault-mock/__files/payments.json)

`--vault-service` enables the mock and selects a service. With `--with-vault` alone, the default is `orders`. The Java demo receives the Vault URL. A separate Python app exercises the API response. [Vault mock guide](examples/demo/docker/vault-mock/README.md) · [T-131](docs/work-items/T-131.md)

## Validate an application registry

Keep work registry files in Injector's `registries/<repo-id>/registry.json` and place node files in `nodes/` under that directory. Git ignores `registries/`. Set `projectRoot` to the default checkout using an absolute path or a path relative to the registry file, such as `../../../my-monorepo`. When given a registry file alone without `projectRoot`, Injector uses its containing folder. Set `defaultProfile` to a declared profile for routine launches. A single declared profile serves as the default by itself.

```text
python injector.py validate --registry registries/my-monorepo
python injector.py plan platform-service --registry registries/my-monorepo
python injector.py check platform-service --registry registries/my-monorepo
python injector.py prepare platform-service --registry registries/my-monorepo
python injector.py stop --registry registries/my-monorepo
```

The CLI also accepts an explicit file such as `--registry registries/my-monorepo/local-dev.json`. Pass `--project` to use a different worktree and `--profile` to select another profile. With an external registry, Injector stores generated Spring YAML, default IntelliJ XML, Compose overrides, and session files under `.local/injector/` scoped to the registry file and worktree.

For an IntelliJ variant, set `execution.runConfigPath` to an XML path inside the registered IntelliJ `projectPath`, such as `.run/MyApp.run.xml`. Injector applies it during preparation. Pass `--run-config-path` or enter **IntelliJ 실행 구성 경로** to override that path for the current action. Injector preserves the name in an existing standalone IntelliJ run configuration. The completion message shows the configuration name and the file written. [IntelliJ Application run configurations](https://www.jetbrains.com/help/idea/run-debug-configuration-java-application.html)

Use **파일 선택** beside the field to choose an existing XML or name a new file in the desktop dialog on Windows or macOS. It opens in the IntelliJ configuration directory when it exists and uses the field's current path if one is entered. **실행 환경 준비** writes the chosen XML.

Use a path in the registered IntelliJ project so the IDE can discover the project configuration file. Preflight identifies destinations outside that project.

```bash
python injector.py prepare platform-service --project "<worktree path>" --registry registries/my-monorepo --profile local --run-config-path ".idea/runConfigurations/MyApp.xml"
```

Use the same option with `check` to see the resolved destination before writing.

### Prepare automatically before IntelliJ Run or Debug

```text
python injector.py ide-tool platform-service --project examples/demo --profile dummy
```

1. Open or import the returned `runConfiguration` in IntelliJ.
2. In **Settings → Tools → External Tools**, create a local tool. Use the returned `program`, `arguments`, and `workingDirectory` for **Program**, **Arguments**, and **Working directory**.
3. In **Run → Edit Configurations**, add the tool to **Before launch → Run External tool** for that configuration. Keep it before the app launch.

The tool waits for preparation and returns a failure exit code if the app should not launch. Repeat launches can reuse a healthy session with the same plan. If the app's injected settings change, generate and import the updated configuration and replace the tool's arguments. Use `stop` to discard the prepared session or recover after a forced termination. [IntelliJ External Tools](https://www.jetbrains.com/help/idea/configuring-third-party-tools.html)

Injector also supports a source-root `registry.json`. Use registry schema 1.1 for Spring YAML settings. For multiple node files, list paths such as `["registry/nodes/platform-service.json", "registry/nodes/catalog.json"]` in `nodeFiles`. Each file contains one node with `id`, `kind`, and `variants`. A variant contains the environment, JVM settings, Spring settings, and injection rules. Put app-specific profile settings in `profileOverrides.<profile>`. The root contains shared defaults and the profile targets and variant selections. Inline `nodes` and root-level `profiles.<profile>.overrides` remain supported.

Resolve `nodeFiles` relative to the selected registry file's directory, and resolve `projectPath`, `execution.workingDirectory`, and Compose paths relative to the source checkout. IntelliJ execution defaults to its project directory. Set `execution.workingDirectory` on an IntelliJ variant to use another directory in the checkout. [Demo registry](examples/demo/registry.json) · [Platform service settings](examples/demo/registry/nodes/platform-service.json)

### Start an application registered in another checkout

Add an `imports` alias to the consuming registry. The path is relative to the registry declaring the alias, and the imported registry supplies its own `projectRoot` and node settings. `profile` can be omitted when the imported registry has a default or a single profile.

```json
{
  "imports": {
    "catalog-real": {
      "registry": "../catalog/registry.json",
      "target": "catalog-service",
      "profile": "local-real"
    }
  }
}
```

Use `catalog-real` in the consuming variant's `dependencies` and as `source.node` for an injection. The imported target supplies the endpoint. A mock variant can depend on a local WireMock node instead. Use a process or Compose variant for an automatically started application. `plan` shows the imported source paths and uses names such as `catalog-real.redis` for imported dependencies. `stop` operates on resources started by the original session. [Ownership and Podman research](docs/work-items/T-570.md)

An import target can also be an infrastructure node, including a mock or an external service. A registry shared solely as a dependency can use `"targets": []` in its profiles.

Use `discoveryDependencies` on a variant when an SDK locates a dependency internally. For example, `"discoveryDependencies": [{"node": "catalog-real", "mechanism": "Company SDK service discovery", "endpoint": "http"}]` adds a startup dependency and labels it in the plan and graph. The endpoint is optional. Declare the edge from configuration, source evidence, or runtime observations.

```powershell
python injector.py validate --project examples/registry
python injector.py validate --project examples/registry --profile local-real
```

Omit the profile to check all profiles. `--project` accepts an absolute or relative directory. Validation checks the structure and references, including selected nodes, dependencies, variants, and endpoints. It leaves processes, files, and secret values untouched.

```powershell
python injector.py resolve --project examples/registry --profile local-real --node catalog
```

`resolve` reads the environment variables referenced by `fromEnv` and reports keys and provenance with all values redacted. [T-030](docs/work-items/T-030.md)

```powershell
python injector.py plan --project examples/registry --profile local-real
python injector.py plan --project examples/registry --profile local-mock
```

`plan` shows transitive dependencies in DFS postorder, lists each shared dependency once, and reports a cycle with its path. Planning requires no secret values. For the legacy demo summary, run `plan` with neither `--project` nor `--registry`.

The [registry example](examples/registry/README.md) illustrates the model. Use `examples/demo/` for runnable examples. [Schema](docs/work-items/T-010.md) · [Loading and validation](docs/work-items/T-020.md) · [DFS planning](docs/work-items/T-040.md)

## Generate Spring YAML and JVM properties

Use `vmOptions` for JVM flags, `vmProperties` for named `-D` values read by `System.getProperty`, and `springProperties` for Spring YAML values in schema 1.1. Set them in shared defaults, a variant, or a profile override.

```powershell
python injector.py render --project examples/spring-config --profile local --node spring-probe
```

For this IntelliJ example, `render` writes `.local/injector/<profile>/<node>/spring-overrides.yml` and the app's `.run/Injector-<profile>-<node>.run.xml`. The XML combines VM-only settings with `spring.config.additional-location`, which points to the generated YAML. The command leaves the original YAML untouched. Start the app separately.

For IntelliJ YAML, `fromEnv` is emitted as `${ENV_NAME}` for Spring to resolve in the app environment. Java process variants resolve Spring settings at launch, use runtime storage for the generated YAML, and remove that file on stop. Injector checks for key conflicts and an existing additional location. [Spring configuration example](examples/spring-config/README.md) · [Sandbox runtime guide](docs/agent-runtime.md)

## Use an LLM for monorepo onboarding

Use the [registration skill](skills/injector-register-monorepo/SKILL.md) and [draft protocol](skills/injector-register-monorepo/references/registration-protocol.md). An LLM without skill support can read the same files.

For a first registration, identify runnable apps, then trace the selected app's infrastructure and application dependencies. For Spring apps, verify which sources actually apply to the selected execution mode. [Monorepo discovery guide](skills/injector-register-monorepo/references/monorepo-initialization.md) · [Spring configuration checklist](skills/injector-register-monorepo/references/spring-configuration-audit.md)

For reviewed runtime changes, trace consumers, profiles, and JVM flags to select the right injection channel. Use `draft-check` to review a discovery draft and `draft-convert` to produce a new candidate from a reviewed profile. Use `validate`, `plan`, `resolve`, and `render` as appropriate. [Runtime registry guide](skills/injector-register-monorepo/references/runtime-registry-guide.md) · [Conversion steps](skills/injector-register-monorepo/references/registration-protocol.md#convert-a-reviewed-draft)

```text
Read skills/injector-register-monorepo/SKILL.md.
Inspect <target app> in <monorepo path> for the local profile.
Record endpoints, transitive dependencies, and injection points with source evidence.
Produce a registration draft and a report of open questions.
```

Drafts and findings go in `registries/<repo-id>/onboarding/`. Put reviewed runtime files in the same repository's registry directory and select the source with `--project`. Injector reads the reviewed `registry.json` at runtime.

Use `python injector.py sandbox check` or `sandbox_check` in MCP to validate the agent's launch inputs. Then start a session, read live application logs, run Verifier, and reset session-owned infrastructure. [Devin setup and plugin](docs/devin.md) · [Agent operating guide](docs/agent-runtime.md) · [Session contract](docs/work-items/T-600.md)

## Save verified work

Commit and push each verified work item to `https://github.com/chochanyeon/injector`. Record remaining verification separately.

## References

- [WireMock on Docker](https://wiremock.org/docs/standalone/docker/)
- [IntelliJ Application run configuration](https://www.jetbrains.com/help/idea/run-debug-configuration-java-application.html)
