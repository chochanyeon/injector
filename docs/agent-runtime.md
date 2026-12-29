# Run and diagnose an environment as an agent

**English** · [한국어](agent-runtime.ko.md)

For Devin Cloud setup, Devin CLI and the plugin, start with the [Devin guide](devin.md).

## Trust boundary

Injector's sandbox manages the launch, observation, and cleanup of trusted checkouts, registries, and scenarios. Host processes and build commands run with the launching user's filesystem, environment, and network permissions. `INJECTOR_SANDBOX_DATA` is a managed scratch path. Code can still write elsewhere and make network requests. Use a separate OS isolation boundary for untrusted workloads. Approved MCP roots control checkout selection.

## Diagnose the host and discover a launch

```text
python <injector>/injector.py sandbox doctor --host --java-min 17 --port tcp:10002 --fixture <path>
python <injector>/injector.py sandbox doctor --host --registry <file> --project <checkout> --target <app> --profile <profile>
python <injector>/injector.py sandbox capabilities --registry <file> --project <checkout>
python <injector>/injector.py sandbox capabilities --registry <file> --project <checkout> --target <app> --profile <profile> --variant <node=variant>
```

Host diagnostics check the Java and Javac versions, Podman backend, and Compose provider. Request TCP or UDP ports and file or directory fixtures explicitly. Relative fixture paths use the selected checkout when provided. `--java-min` makes the Java version a requirement. With a selected target, the same diagnostics include registry and launch preflight, including executable and JAR paths, declared Compose read-only bind sources, and occupied registered ports. No services are started. `sandbox_capabilities` discovers approved targets, profiles, recommended registry selections, runners, endpoints, and diagnostic remediations. Include a target to see the expanded dependency plan, including imports. Variant overrides use `NODE=VARIANT`.

The Java checks in `checks` describe the host toolchain and carry `scope: "host"`. With a target, `registryCheck.javaRuntimes` reports the Java executables resolved for direct process variants and their detected major versions. In registry 1.1, set `execution.javaMajor` to an exact requirement such as `21`. The launch preflight rejects a mismatch. An undeclared requirement is reported as `requiredMajor: null`. Build toolchains and wrappers require their own project checks.

## Start with an agent session

Run the CLI with Injector's virtual environment Python. Pass absolute paths when launching from another checkout. Start returns a session ID and the worker prepares the app in the background. Repeating the same request ID and inputs returns the existing attempt. Use `--retry` with those inputs after `failed`, `cancelled`, or `interrupted`. It creates another attempt in the same session. Use a fresh request ID after RESET or for an independent session.

```text
python <injector>/injector.py sandbox capabilities
python <injector>/injector.py sandbox check --registry <file> --project <checkout> --target <app> --profile <profile>
python <injector>/injector.py sandbox start --registry <file> --project <checkout> --target <app> --profile <profile> --request-id <request-id>
python <injector>/injector.py sandbox status --session <id>
python <injector>/injector.py sandbox logs --session <id> --node <node> --limit 50 --wait-ms 2000
python <injector>/injector.py sandbox reset --session <id> --preview
python <injector>/injector.py sandbox reset --session <id> --confirm
```

Read the single JSON response from stdout. Use the same profile, `--variant` selections and, if applicable, `--scenario` for `check` and `start`. A successful check returns `plan` and starts no session. An error returns a nonzero exit and `error.code`, with `error.node` and `error.port` when applicable. Common codes include `unmanaged_external`, `compose_ownership`, `project_path`, `executable_unavailable`, and `port_in_use`. Check tests registered host ports and current configuration. Builds and readiness probes happen at launch. Poll status while it is `queued`, `starting`, or `cancelling`. An overlapping launch shows `waitingForPort` with the protocol and port. Disjoint port sets can start together. A listener that still occupies a claimed port after startup admission produces `port_in_use`. For `failed` or `degraded`, inspect the affected node and its dependency logs. A `debug-ready` result links to a generated IntelliJ configuration for the operator.

## Parallel startup, warm reuse and data snapshots

The scheduler starts ready dependency nodes with up to four jobs. Set `--jobs 1` for serial startup or select a pool of up to sixteen. MCP accepts `jobs` on start, reuse and restart. Shared Compose and Gradle mutations are coordinated and readiness checks can overlap.

For a group, use `sandbox reuse --registry <file> --target <group> --node <app>` or `sandbox_reuse(target=..., node=...)`. A cold start launches the full group. A warm refresh replaces the selected member.

Sandbox reuse checks Python entry scripts and Compose read-only bind sources by content. For registry 1.1 add `"reuseInputs": ["orders/src/main", "shared/prices", "fixtures/orders.json"]` to the dependency variant to include other inputs. Paths resolve from that node’s checkout. Choose small source or fixture directories containing ordinary files. Each launch reads their contents. A changed retained input requires a full restart.

After target-only edits, use `sandbox reuse` or `sandbox_reuse(target=..., wait_ms=10000)`. The same registry, checkout, target, profile, variants and scenario select the warm session. A stopped match resumes with preserved data. An active match refreshes its target when dependency configuration and live health permit. Use a full restart after changing dependency sources or fixtures, or when the dependency signature is missing. If multiple sessions match, select the intended ID from `reuseCandidates` and use restart-target.

For a KR → GVDC round trip, run `sandbox reuse --registry <file> --target both --node main --variant main=global --wait-ms 20000`, then repeat without `--variant` for the profile default. Omit `--node` for a standalone app. Keep overrides for all retained nodes identical. An active exact match takes priority. A single compatible live session returns `reuseDecision=variant-switch`. To keep peer overrides implicitly, use `restart-target --session <id> --node main --variant main=global`.

The dependency signature checks declared effective settings and inherited environment changes. A changed environment reference explicitly consumed by the target can be reused when it leaves dependency settings and Compose configuration identical. Protected launch variables such as PATH, JAVA_HOME, Gradle, Spring and Podman settings remain checked. Declare shared environment inputs in every consuming dependency. Sessions recorded by the earlier signature format require one full restart.

```text
python <injector>/injector.py sandbox reuse --registry <file> --project <checkout> --target <app> --profile <profile> --jobs 4 --wait-ms 10000
python <injector>/injector.py sandbox stop --session <id>
python <injector>/injector.py sandbox snapshot --session <id> --name seed
python <injector>/injector.py sandbox snapshots --session <id>
python <injector>/injector.py sandbox restore --session <id> --snapshot <snapshot-id>
python <injector>/injector.py sandbox restore --session <id> --snapshot <snapshot-id> --confirm
python <injector>/injector.py sandbox restart --session <id> --wait-ms 10000
python <injector>/injector.py sandbox snapshot-delete --session <id> --snapshot <snapshot-id>
python <injector>/injector.py sandbox snapshot-delete --session <id> --snapshot <snapshot-id> --confirm
```

Stop the session before capturing an offline snapshot of named local volumes and managed scratch. Anonymous volumes, arbitrary host paths, container writable layers and external databases are outside this storage contract. MCP exposes `sandbox_snapshot`, `sandbox_snapshots`, `sandbox_restore` and `sandbox_snapshot_delete`. Confirm a restore preview to validate checksums, save a recovery snapshot and replace current data. If interrupted, list snapshots and restore the pending target or its recovery snapshot before launching again. RESET retains snapshots, and confirmed restore revives a reset session as stopped. Snapshot data can include secrets and consume significant disk space. Keep it local and explicitly delete unwanted snapshots.

MCP data mutations submit a background job and wait up to ten seconds by default. CLI uses synchronous execution when the wait and request ID are omitted. Use `--wait-ms` for a bounded wait on an independent worker. Preserve the job ID and follow `nextAction` with `sandbox_data_status` while queued or running. `progress` identifies the current export, checksum, backup, import or scratch phase.

Within an attempt, repeating the same request ID and arguments returns the existing job. After a restart, read older jobs by explicit job ID. If `attempt` differs from `currentAttempt` or is unknown, the result is historical. Reusing its request ID returns `data_request_stale` without applying the operation. Inspect the live session and any pending restore before deciding whether to submit a fresh request. This also applies to STOP and confirmed RESET.

Interrupted captures may leave an incomplete archive. `sandbox snapshots` lists these IDs in `incompleteCaptures`. After the worker exits, preview and confirm snapshot deletion to remove an unwanted incomplete archive.

Restore verifies a staged copy of the replacement scratch before changing any storage. Interrupted replacement files appear as `restoreStaging` in snapshot lists and RESET previews. Retry the intended restore or its recovery snapshot after the worker exits. RESET clears the staging directory and retains captured snapshots.

Podman volume export archives omit the volume root directory metadata. Injector records and restores its numeric owner, group and permissions separately using a short-lived, network-disabled BusyBox helper container. The default image is `docker.io/library/busybox:1.37.0`. For a restricted registry environment, set `INJECTOR_SNAPSHOT_HELPER_IMAGE` to an accessible compatible image in the CLI or broker environment. Earlier snapshot manifests report `rootMetadataComplete: false`. Restore previews identify those volumes under `legacyRootMetadataMissing`. Restoration preserves an available current root record for that legacy volume, otherwise the newly created volume uses its default root metadata.

```text
python <injector>/injector.py sandbox snapshot --session <id> --name seed --wait-ms 10000 --request-id <request-id>
python <injector>/injector.py sandbox data-status --session <id> --job <job-id> --wait-ms 10000
python <injector>/injector.py sandbox restore --session <id> --snapshot <snapshot-id> --confirm --wait-ms 10000 --request-id <restore-request-id>
```

## Inspect Spring placeholders before boot

Run `sandbox spring-values --project <checkout> --spring-source <module>/src/main` to list literal `@Value` keys and source locations. Repeat `--spring-source` for shared modules. Pass the same option to `sandbox check` to include the scan even if launch preflight reports a blocker. MCP exposes `sandbox_spring_values(sources=[...])` and `sandbox_check(spring_sources=[...])`.

`sandbox check` reports `springConfig` by node when it finds conventional Java or Gradle resource roots or the variant declares `springConfig`. It checks local YAML and simple properties imports, including `classpath:`, checkout-local `file:` and import-relative files. It resolves Spring placeholders such as `${_COUPANG_VDC:VDC_KR}` from the selected settings and walks imported files. A missing required import blocks the check before any build or start. Results include literal required `@Value` references that the inspected config and runtime settings do not supply.

Run one migration preflight for the selected environment and both simulated regions.

```sh
python injector.py sandbox check --registry <registry> --target <app> --spring-vdc VDC_KR --spring-vdc VDC_GLOBAL
```

MCP accepts `sandbox_check(target="app", spring_vdcs=["VDC_KR", "VDC_GLOBAL"])`. Compare `springConfig` for the real selection with `springVdcChecks.VDC_GLOBAL.<node>` for the simulation. Each region overrides the effective `_COUPANG_VDC` environment value in memory after Compose settings are merged. JVM and application arguments retain their precedence. Use the Spring form `${_COUPANG_VDC:VDC_KR}`. A literal `$(...)` produces `spring_import_placeholder_syntax`.

Repeat the flag for up to 16 regions. Review `imports` for required files and `missingValueReferences.references` for source paths, lines and keys. A strict simulation blocks when configuration or source evidence is missing, partial or unresolved. The configured selection also needs to pass. Explicit simulation leaves the registry and launch environment intact. For the real launch set the node's environment and run the normal check again.

Read `snapshotCapability` even on a blocked Spring result. An unsupported volume is a rehearsal warning. Declare a named project volume covering each reported destination before seeding. A snapshot ownership failure lists all rejected names and their mounts together.

For a custom monorepo layout, set `springConfig.resourceRoots` and optionally `springConfig.sources` on the registry 1.1 variant. These paths are relative to the selected node checkout. Enable `springConfig.requireValueKeys` to block on missing references or partial evidence. Remote providers, custom loaders, container filesystem imports, advanced profile activation and config locations can produce partial results. Treat this report as a source check and use a runtime probe for application-defined property sources and bean activation.

Set `spring.config.additional-location` to a concrete file such as `classpath:/infra/VDC_KR/application.yml` through a JVM option, launch argument, `SPRING_CONFIG_ADDITIONAL_LOCATION` or injected Spring settings. `sandbox check` applies these files in order after normal configuration and records results in `springConfig.<node>.additionalLocations`. Required missing files block with `missing`. Missing `optional:` files report `optional-missing`. Directories, wildcards and `file:` report `unverified`. Automatic profile-specific siblings of additional files are deferred.

For Compose nodes, `snapshotCapability` reports explicit anonymous mounts and image-declared volumes without a covering mount. It uses the locally available image and reports `unknown` for missing images and build services. Check for `supported` before planning a snapshot-based rehearsal. A failed capture with `snapshot_volume_ownership` reports `error.volumes` with the recorded node, service and destination when available.

The [local state example](../examples/demo/monorepo/README.md#local-state-recovery) starts a single etcd member directly. Use distinct logical keys under Compose volumes with empty settings. Injector supplies each session prefix. Preserve Redis AOF, the Kafka KRaft log directory and both ZooKeeper data and transaction logs.

The scan reports direct literal keys and whether the placeholder has a default. It omits values and default contents. Spring resolves active profiles, configuration imports, and dynamic expressions at runtime. Use the scan to review candidate settings, then use readiness to confirm startup.

## Boot a Gradle application in CI

Record the reviewed `execution.gradleBootJar` in an IntelliJ registration draft and run `draft-convert`. Select the resulting `headless` variant with `--variant orders=headless` on `sandbox check` and `sandbox start`. In MCP, pass `variants=["orders=headless"]` to the equivalent tools. If an app dependency also uses IntelliJ by default, select a process or Compose variant for it as well. [Registration protocol](../skills/injector-register-monorepo/references/registration-protocol.md#convert-a-reviewed-draft)

The check validates the executable, working directory and the wrapper JAR and properties under the selected build's `gradle/wrapper/`. During start the node reports `building`. The selected Gradle task supplies its archive to Injector, which starts the JAR with the same registered environment, JVM options and Spring settings as the IDE variant. Use `JAVA_HOME` for the build and launch JDK, or make `java` available on PATH. The build timeout defaults to 600 seconds and can be set with `gradleBootJar.timeoutSeconds`. Readiness has its own timeout and begins after the Java process starts.

When the production Dockerfile consumes a host-built archive, declare the same `gradleBootJar` object in the schema 1.1 Compose execution.

```json
{
  "type": "compose",
  "file": "docker/compose.yaml",
  "service": "orders",
  "projectName": "orders-local",
  "gradleBootJar": {
    "buildRoot": "services/orders",
    "task": ":bootJar"
  }
}
```

The build root and Compose file are relative to the selected source checkout. Declare `build` for the Compose service and configure the Dockerfile to consume the task’s actual archive from its build context. Injector runs the reviewed task with the host wrapper, validates the archive and then executes `compose up --build`. It uses the host JDK and Gradle cache. Gradle failure or cancellation prevents image startup. Full and target restarts rebuild the corresponding workloads. IntelliJ before-launch also prepares build-backed dependencies again. [T-1070](work-items/T-1070.md)

For a sparse Verifier check, include the Gradle build inputs and the Compose build context in its reviewed scope.

In CI, wait for `ready` before treating boot as successful. Read `sandbox logs` on `gradle_build_failed` or `gradle_build_timeout`. Cancel a build still in progress or stop the session after the check to clean up the staged JAR and process.

## Migration rehearsals

Switch the target's variant in its existing session. Specify a member ID when the target is a group. Injector checks retained settings, endpoints and health before replacing the selected workload. Existing group sessions with older fingerprints need one full restart.

```text
python <injector>/injector.py sandbox restart-target --session <id> --variant platform=gvdc --wait-ms 10000
python <injector>/injector.py sandbox restart-target --session <group-id> --node vendor --variant vendor=gvdc --wait-ms 10000
python <injector>/injector.py sandbox spring-values --project <checkout> --spring-source vendor/src/main --spring-source admin/src/main --inventory
```

Pass `node` and `variants=["vendor=gvdc"]` to MCP `sandbox_restart_target`. Version 2 trace scenarios for a group use `requestNode` to select the receiving member. The inventory reports source locations and counts for `vdc-kr-default`, `required` and `other-default`.

Pass one `--spring-source` per module. Review `vdc-kr-default` and `required` in `springValues.keysByScope` first. Each key maps to its occurrence count. `truncated` applies only to source locations. The first matching scope owns each file. Check `issues` for incomplete scans.

Use `fromEnv` for `JAVA_HOME` and `{"envTemplate":"${INJECTOR_FIXTURES}/truststore.p12"}` to compose a value under `env`, `vmProperties` or registry 1.1 `springProperties`. Supply the variables in the CLI or broker environment.

```text
python <injector>/injector.py registry-tools scaffold fixtures.json --project <checkout>
python <injector>/injector.py registry-tools scaffold fixtures.json --project <checkout> --apply
python <injector>/injector.py registry-tools migrate-ports platform --registry <registry> --output <new-sibling-registry>
python <injector>/injector.py verify-matrix matrix.json --registry <registry> --project <checkout> --output <new-report-dir>
```

See [local gateway and Redis](../examples/local-auth/README.md) for registry 1.1 localPolicy, a paired Redis manifest, independent upstream selection and the HTTP v3 verification matrix. Use expect.location with a single reviewed absolute path on this origin for a redirect. The replay compares one Location header exactly and follows no redirect. A missing, different or repeated header fails without saving the observed URL. Query strings and external origins are excluded.

A scaffold manifest uses `{"schemaVersion":1,"files":[{"path":".injector-local/config.yml","template":"templates/config.example.yml"}]}`. Template paths are relative to the manifest. Destination paths are relative to the checkout. Existing files are preserved. Use sample values in shared templates.

For registry 1.1 add `"fixtureManifest":"fixtures/files.json"` under the selected process, intellij, compose or group execution. `prepare` and `sandbox start` create missing files before launch checks. `sandbox check` stays read-only. Resolve the manifest from the declaring registry even for imports, templates from the manifest directory and destinations from the node checkout.

Include Java and Kotlin modules in `springConfig.sources`. Read declaration locations and results under `springConfig.<node>.propertySources` in `sandbox check`. For `@PropertySource("classpath:pingpong-defaults.properties")` the checker searches configured resource roots in order, then the declaring module’s `src/main/resources`. Injected values and app configuration precede these defaults. Required missing files report `missing`, optional absences report `optional-missing`, and wildcards, `classpath*:` and unresolved locations report `unverified`. Strict mode blocks on unverified sources.

Run `migrate-ports` without `--output` to preview changes to the selected variants. It derives bind ports from the normalized Compose mapping and updates a container address when it used the old bind port. The converted sibling registry inlines local node files. Imported or ambiguous mappings are reported as issues.

A matrix uses `{"schemaVersion":1,"target":"platform","profile":"local","cases":[{"name":"KR","variants":{"platform":"kr"},"scenario":"expect-kr.json"},{"name":"GVDC","variants":{"platform":"gvdc"},"scenario":"expect-gvdc.json"}]}`. The scenario and optional baseline files are relative to the manifest. Each case verifies its own contract in a fresh sandbox on the same checkout and records its RESET outcome. Exit codes are 0 for PASS, 1 for FAIL and 2 for INCONCLUSIVE. A failed cleanup leaves later cases unrun.

## Read live health and diagnose failures

When a session reaches `debug-ready`, read `nextAction` for the generated IntelliJ run configuration and launch instruction. A configuration stored outside the IntelliJ project needs to be imported there. Headless app startup requires a configured process or Compose variant.

Broker startup is serialized in each Injector state directory. A separate operating-system lock stays held for the lifetime of the serving broker, and its owner record identifies the process. If a broker exits and an MCP launch request was refused before it could be handled, Injector starts or reuses a replacement and retries once. For an interrupted mutation whose admission is uncertain, check the session or run before retrying. Read-only list and doctor calls leave a stopped broker stopped.

Broker errors include the log path. Failed starts can also report a bounded `startupLogTail`, a `startupExitCode` when the child exited, or `startupTimedOut` when startup exceeded the deadline. Connection failures can include the broker's revision and refresh command. Read the local logs for additional detail.

For `port_in_use` from `sandbox check`, read `error.portOwnership`. If `owners` contains a session ID, check its target and live status and reuse the session when it matches the task. `hasOutOfScopeOwner` means a sandbox owns a matching binding outside the MCP scope. For an unattributed port, select another port or inspect listeners in doctor.

For a Compose mapping such as `127.0.0.1:18080:8080`, declare endpoint `bind.port` as 8080 and `addresses.host.port` as 18080. Declare separate endpoints for distinct listeners, such as Kafka's internal and external listeners. Preflight checks the mapping, host bindings, and duplicate port claims. TCP and UDP use distinct transport checks.

`sandbox status` rechecks the readiness selected at launch for every managed node. Use `health` and `issues` to distinguish an HTTP response code, a TCP connection failure, Compose health, and a missing workload. A failed probe returns `degraded` and can return to `ready` after recovery. When `healthProbeDeferred` is true, check again after the current probe or capture completes. This keeps status requests from adding traffic to a verification. An older running session can require a restart to record its readiness settings. `diagnostics.workerLog` points to the current attempt's worker output and tracebacks. `sandbox broker status` gives the broker log path and its startup version, revision, Python, and Podman availability. It omits the broker token and environment values.

`sandbox logs` returns a bounded live cursor plus `artifacts` with local paths to masked UTF-8 output. The files retain rotated lines and ordinary lines omitted from the cursor for length. They survive stop, restart and RESET, and grow as applications log. Use `expiredNodes` to decide when to read the archive. Check `captureIssues` before relying on completeness. Raw or masked lines exceeding 1 MiB are discarded with a marker. A failed archive or cursor sink is reported independently while the collector keeps draining output. The archives strip terminal controls and use the same masking rules as the live view.

Use `sandbox_storage` to measure local session files by category within the approved checkout. Pass a session ID for a single session, or use the registry and project filters in the CLI. The totals cover all matching sessions, while `limit` controls how many of the largest sessions are returned. `partial` identifies skipped or unreadable entries. This measures logical local file sizes; Podman VM image and volume sizes are outside that measurement.

Use `sandbox_prune_logs(session)` to preview node log deletion after stop or RESET. Pass `confirm=true` and the returned `previewToken` as `token` to apply the exact preview. If files changed, obtain a new preview. The deletion expires existing log cursors. It preserves saved snapshots, verification reports, scratch and worker diagnostics. Log retention is explicit and optional.

MCP STOP and confirmed RESET submit durable cleanup jobs. If cleanup is pending, follow `nextAction` with `sandbox_data_status` and retain the job ID across reconnects. The session reports `stopping` or `resetting` while the worker owns cleanup. Use a fresh request ID to retry an interrupted operation after inspecting ownership. CLI cleanup remains synchronous unless a wait or request ID is supplied. RESET still previews by default.

```text
python <injector>/injector.py sandbox stop --session <id> --wait-ms 10000 --request-id stop-1
python <injector>/injector.py sandbox reset --session <id> --confirm --wait-ms 10000 --request-id reset-1
python <injector>/injector.py sandbox data-status --session <id> --job <job-id> --wait-ms 10000
```

```text
python <injector>/injector.py sandbox storage --registry <registry> --project <checkout>
python <injector>/injector.py sandbox prune-logs --session <id>
python <injector>/injector.py sandbox prune-logs --session <id> --confirm --token <preview-token>
```

`status.environmentEvidence` points to the current attempt's process-environment evidence. It identifies the CLI or broker, names the inherited variables, and records the provenance of selected environment, VM and Spring settings without storing their values. A target-only restart records the app it launches. Earlier evidence remains in the earlier attempt. Supply matching values to the intended shell or broker when reproducing a launch.

Registry 1.1 variants can explicitly mark values using `"secretKeys": {"env": ["SDK_CONFIG"], "springProperties": ["client.auth.payload"]}`. A Spring entry may select a nested path or the parent of a subtree. JVM properties use `vmProperties`. For secrets read by the app from files, declare `"logSecrets": [{"fromFile": "fixtures/client.yml", "pointer": "/client/payload"}]`. The file lives inside the source checkout. Omit `pointer` for a plain text secret file. A JSON Pointer selects a scalar in YAML or JSON. Resolved references and explicit masks are passed in memory to the log readers. Masking covers the known text of these secrets in live and archived logs. Encoded or transformed forms need their own explicit inputs.

## Run Verifier repeatedly

A version 1 HTTP edge scenario can declare `expect` with a target status and JSON fields. `sandbox verify` evaluates that contract on the current checkout and still requires observed dependency calls for a passing verdict. A scenario with no `expect` uses a reviewed baseline for a verdict. [Parcel quote example](../examples/demo/parcel-quote/quote-scenario.json)

```text
python <injector>/injector.py sandbox verify --session <id> --scenario <file>
python <injector>/injector.py sandbox verifications --session <id>
python <injector>/injector.py sandbox verifications --session <id> --run <run-id>
python <injector>/injector.py sandbox restart-target --session <id> --scenario <file>
```

A verification returns a `runId`. Poll that run for its verdict and evidence. `status.verification` is the latest run in the current attempt. `verifications` includes previous attempts. Use `--request-id` for idempotent submission within an attempt. Each new run has independent trace or HTTP evidence. The worker runs captures serially and checks current readiness before capture.

Require `status=complete`, `verdict=PASS` and `evidenceStatus=intact` for the intended run. Injector rechecks the saved report, observation and any baseline snapshot. Changed or missing evidence is `invalid`. Older runs without checksums are `unverified`. Both return `INCONCLUSIVE`. Treat `recordedVerdict` as history and verify again with a new request ID. Restart older brokers and workers before capturing new evidence. Intact files describe that run only. Verify again after a code change.

A version 2 trace scenario can be selected after the headless sandbox is running. For version 1, start with `--scenario` to inject the HTTP proxy edge. Later runs may change request data or capture fields on that edge. If a scenario needs a different HTTP edge, `restart-target --scenario <file>` rewires the target and keeps its ready dependencies. Use `--baseline <observation.json>` for a parity verdict against a reviewed observation.

Injector validates the baseline when accepting the request and saves its exact bytes under the run directory. The response keeps the source path in `baseline` and also returns `baselineSnapshot` and `baselineSha256`. The capture uses the saved copy. If the source contents change, submit a new request ID. Existing results remain readable.

## Record an app by using it

Start a headless sandbox without a scenario. Once ready, open a recording for a local HTTP endpoint. Select a group member with `--node APP` or another endpoint with `--endpoint NAME` (default `http`).

```sh
python <injector>/injector.py sandbox record-start --session <id> --include-json
python <injector>/injector.py sandbox record-status --session <id>
python <injector>/injector.py sandbox record-stop --session <id> --recording <recording-id>
python <injector>/injector.py sandbox verify --session <id> --scenario <reviewed-case.json> --wait-ms 10000
```

Between start and stop, open the returned `url` if the app serves the UI, or set the client's API base to that URL. Only traffic through this listener is captured. For a separate frontend, supply its exact local `--origin http://localhost:5173` and configure CORS on the app. Writes take effect immediately. Use disposable data. Stop the recording before replaying anything.

Read `recordingId`, `recorded` and `skipped` from status. The listener closes after 300 seconds or 16 cases by default. Set `--seconds` up to 1800 and `--limit` up to 16. With saved cases, the result points to `suite.json` and adjacent `recorded-01.json` files under the session's recordings directory. Review paths, data, errors and expected behavior before replay. Each case stands alone. Stateful flows need fixtures and explicit assertions. Replay can repeat a write.

A recorded `suite.json` carries explicit session variant selections in `variantOverrides`. `check-suite` and `verify-suite` apply them to both checkouts. An unavailable selection blocks preflight. Other nodes use the current profile. A single `sandbox verify` uses the running session. If `recording_export_failed` appears, inspect the individual cases in `directory` and correct the output path before starting another recording.

Inspect `checked` and `unchecked` in the comparison report. Version 3 returns `INCONCLUSIVE` for matching status alone, including fix proofs. Select business fields with repeated `--response-field /amount --response-field /currency`. A status mismatch still fails. A `baseline_mismatch` stops replay before the request runs. Select matching evidence before retrying.

- JSON responses and 204 yield HTTP status checks. Default assertions include up to 16 top-level booleans. Repeat `--response-field /order/status` to select scalar JSON pointers instead. Missing selections skip that exchange.
- Omit `--include-json` to skip requests with bodies. Allow each query parameter with `--query-key NAME`. Headers and cookies pass through live and stay out of files. Filtering common credential names and known secrets is best effort. Paths and selected JSON may contain private data.
- Use local HTTP and bounded JSON (1 MiB). Version 3 checks the public response. Add dependency or trace checks separately for internal behavior. Replays requiring authentication need a test setup.
- MCP exposes `sandbox_record_start`, `sandbox_record_status` and `sandbox_record_stop`. A queued start needs a status read. Keep verification within the operator-approved scenario scope.

## Ordered HTTP replay

Use disposable test data. Run `python injector.py sandbox record-start --session <id> --sequence --include-json --header X-VDC`. In MCP choose `sandbox_record_start(sequence=true, include_json=true, headers=["x-vdc"], session=...)`. Complete one request before sending the next. Concurrent recorded requests receive 409. The proxy forwards writes immediately. Stop capture and review `writeCases`, `statusOnlyCases` and `skipped`. A skipped exchange blocks sequence export. If successful, the suite runs `flow.json` once. Replaying individual files too can duplicate writes.

The flow holds earlier requests in `setup` followed by the final request, with up to 16 total interactions against one endpoint. Each step checks its own status and selected fields, stopping on failure. Select stable business fields on the final response. Review each step's `expect` before replay. The header allowlist contains accept-language, x-vdc, x-tenant-id, x-locale, x-region and x-market. Supply test authentication through the fixture.

Review generated values before sharing. To reuse the ID from the first response, edit the following request in the flow. Step numbers start at 1. The example uses the same live ID twice.

```json
{
  "method": "PATCH",
  "path": "/orders/{value}",
  "json": {"orderId": "{value}"},
  "bindings": {
    "/path/2": {"step": 1, "field": "/id"},
    "/json/orderId": {"step": 1, "field": "/id"}
  }
}
```

The recorder saves literals. Reviewers assign bindings explicitly. Use an earlier JSON pointer yielding an integer or a nonempty string. Path IDs occupy one segment. Each replay reads its own responses. Bound values appear in evidence only when selected for assertions. Replay the reviewed file with `sandbox verify --session <id> --scenario <flow.json> --wait-ms 15000`.

## Observe Kafka and draft scenarios

Capture a Kafka checkpoint before a migration request. Capture another afterward to compare log-end offsets. Set `--record-partition` to sample commit-visible record offsets within that partition's checkpoint window. The sample includes at most `--record-limit` records and omits keys, values and headers.

```text
python <injector>/injector.py sandbox kafka-offsets --session <id> --node kafka --topic orders
python <injector>/injector.py sandbox kafka-offsets --session <id> --node kafka --topic orders --since <checkpoint-id> --record-partition 0
```

Use a sandbox-owned Kafka container with an Apache or Bitnami CLI. The default internal plaintext listener port is 9092. To use the Bitnami paths, pass `--layout bitnami`. MCP exposes `sandbox_kafka_offsets`. A checkpoint comparison measures offset advances. Keep request attribution and consumer processing checks in the app trace. Treat a partial sample as limited evidence. [Kafka formatter](https://github.com/apache/kafka/blob/3.9.1/tools/src/main/java/org/apache/kafka/tools/consumer/DefaultMessageFormatter.java)

Run a reviewed request fixture via `sandbox verify`, then use the returned run ID to draft the expected HTTP status and selected response fields. The export uses the request saved at admission and keeps the dependency or trace configuration. Review the request and expectations before treating the draft as a verification contract.

```text
python <injector>/injector.py sandbox verify --session <id> --scenario <request-fixture.json> --wait-ms 10000
python <injector>/injector.py sandbox scenario-draft --session <id> --run <run-id> --output <new-scenario.json>
```

MCP exposes the draft with `sandbox_scenario_draft`. Use `sandbox_verifications` to wait for a pending run. A version 1 scenario uses the edge wired at launch. A version 2 scenario uses the declared trace collector. Exports require an observed response and intact evidence.

## Restart, cancel, and diagnose

```text
python <injector>/injector.py sandbox restart --session <id>
python <injector>/injector.py sandbox restart-target --session <id>
python <injector>/injector.py sandbox cancel --session <id>
python <injector>/injector.py sandbox list --registry <file> --project <checkout>
python <injector>/injector.py sandbox doctor --registry <file> --project <checkout>
python <injector>/injector.py sandbox doctor --session <id>
```

Use `restart` to recreate all workloads under the same session ID and Compose project names. Use `restart-target` to recreate only a process or Compose target when the recorded plan still matches and its dependencies are ready. Declared Gradle builds run automatically when their nodes restart. Use a full restart after removing or renaming dependencies. Injector stops the previous graph using its saved ownership record. An older session without a recorded plan supports a full restart first.

If restart fails while an older workload manifest remains, `status` returns the failed `attempt` alongside the manifest's `runtimeAttempt`. Use `doctor --session` to inspect the resources still running.

`status.springConfigs` lists the headless Spring YAML generated for the current attempt. Previous attempts record their paths in `outcome.json`. The files contain the exact applied settings, including resolved values. Stop and restart preserve them. The RESET preview lists generated directories from all attempts in `springDirectories`. Confirmed RESET removes those directories and their contents. Log cursors remain scoped to the session.

Stop removes owned containers and their writable layers. It keeps project-owned named volumes, managed process scratch under `INJECTOR_SANDBOX_DATA`, and evidence. Mount state that must survive a restart in a named volume. Anonymous volumes may remain for RESET and are not reused by a recreated container. RESET removes session-owned containers, disposable volumes and networks, and scratch. Logs and reports stay available, and log cursors remain valid across attempts in the same session.

Cancel queues a cooperative rollback and status becomes `cancelling`. Wait for `cancelled`, or use `doctor` if rollback reports `cleanup_failed`. Readiness waits and port waits are interruptible. An in-flight Podman command reaches its normal timeout or completes before rollback proceeds. Cancel before the new attempt changes workloads can leave the preceding attempt's workloads intact. Use `stop` or RESET if the task also needs those workloads removed.

`doctor` compares the manifest to verified process identities and the selected Podman connection. It reports missing containers, tracked resources, and host listener PIDs where OS permissions allow. It also checks normal `prepare` manifests for the selected registry and checkout. For a legacy run, use `injector.py stop --registry <file> --project <checkout>`. If only a stale record remains, use `injector.py recover` with the same scope after confirming the former resources are gone. Then start a sandbox to create its own ownership record.

When `list` or inventory `doctor` returns `partial: true`, check `issues` before relying on the list. An invalid `status.json` or ownership manifest can leave workloads running. Preserve the files and inspect the host before restoring a known good record. An unfiltered local `sandbox list` can report unreadable status records that cannot be attributed to an approved MCP checkout.

Use `sandbox stop --session <id> --abandon` to archive a session when normal cleanup is blocked or when keeping the workloads is intentional. The command records the archive time and leaves processes, containers, ownership records, and evidence available. Use `sandbox list --include-archived` or inspect the session by ID. When the original checkout and engine are available, use normal `stop` or RESET to clean up. On MCP, pass `abandon=true` to `sandbox_stop` and `include_archived=true` to `sandbox_list`.

## Register a façade, group, or Spring process

In schema 1.1, use an alias when a node exposes endpoints backed by selected process or Compose dependencies. For a façade endpoint called `api`, use `"execution": {"type": "alias", "targets": {"api": {"node": "backend", "endpoint": "http"}}}`. Declare `backend` in `dependencies`, including when `backend` is a registry import. Declare the `api` endpoint with the provider's protocol, bind and address for each exposed context. A host name with a declared mapping to the same address and a different endpoint path are supported. Use HTTP or TCP readiness to probe the façade or `"readiness": {"type": "dependencies"}` to use the provider's readiness. Other nodes can inject the façade endpoint normally.

For a stack that just groups dependencies, use `"execution": {"type": "group"}`, `"endpoints": {}`, and `"readiness": {"type": "dependencies"}`. An application group can be the launch target. RESET owns the actual workloads. Keep `external` for unmanaged services in regular `prepare` with read-only readiness probes. Sandbox preflight reports those as `unmanaged_external`.

For headless Spring Boot, register a process whose command begins with `java`, for example `"command": ["java", "-jar", "build/libs/app.jar"]`. Relative arguments and `workingDirectory` use the selected checkout. Build the JAR with the project's build command before launch. Injector resolves `springProperties` and scenario URL injections together, writes a private YAML file in runtime storage, and passes its URI with `-Dspring.config.additional-location`. Sandbox process logs mask resolved Spring environment references and secret-like keys. Confirmed RESET removes the sandbox's generated YAML.

## Connect an MCP client

Install the optional MCP requirements with Python 3.11 or newer. The first launch or check from MCP starts a detached loopback broker when needed. Registry environment references for MCP-launched apps come from that broker. Use `sandbox broker refresh` from the shell with the intended environment to replace the broker. Existing detached workers keep running. `sandbox doctor` reports broker status and startup metadata without starting it.

```text
python -m pip install -r requirements-mcp.txt
python injector.py sandbox mcp --registry <file> --project <checkout> --project-root <worktree-directory>
```

Use the setup script's [generated Devin configuration](devin.md) to select the virtual environment Python. An MCP client can send `project` to choose a checkout within the approved roots. Session operations resolve the checkout from the session ID and check its scope. Repeat `--scenario <file>` and `--baseline <observation.json>` to approve selectable inputs for `sandbox_verify`. Pass a scenario to the target call explicitly or configure `--default-scenario` with an approved file. Target check, doctor and start use the same default. Select an approved baseline for verification or set `--default-baseline`. Capabilities reports both defaults. Refresh an existing broker after updating Injector. RESET previews by default in both interfaces. Review the listed scope, then use CLI `--confirm` or MCP `confirm=true` to apply.

For an authorized launch, discover targets with `sandbox_capabilities(compact=true)`. Add a target and profile to see its expanded plan and the relevant `variantChoices`, including defaults, runners, dependencies and any Gradle build declaration. Pass overrides as `NODE=VARIANT` and start with a request ID. Use `sandbox_check` for an explicit dry run.

Use `wait_ms=10000` on `sandbox_start`, `sandbox_restart`, `sandbox_restart_target` and `sandbox_verify` (CLI `--wait-ms 10000`). Zero submits immediately. Waits allow up to 20,000 ms after submission. The final health probe can take additional time. When a response is pending, follow `nextAction` with the existing IDs. Use `sandbox_status(session, compact=true, wait_ms=10000)` or `sandbox_verifications(session, run, wait_ms=10000)` to resume. Check the verification verdict and retain evidence paths.

Inspect `slowestNodes` for the three largest totals of completed startup phases. On failure follow `dependencyPath` to `focusNode` and inspect `focusHealth`. This selects a diagnostic starting point. Multiple independent failures can coexist. Use full status for all nodes and timings.

Read recent masked events with `sandbox_logs(session, node, tail=true, contains="exception")` (CLI `logs --tail --contains exception`). The optional filter matches literal text case-insensitively in the last 1,000 lines per node. Use the same filter and node selection with the cursor, without tail. For older matches start without a cursor or tail and follow `hasMore`. Check `tailTruncated`, `expiredNodes` and `artifacts` for omitted lines. Logs span attempts.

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
