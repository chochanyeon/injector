# Project status

**English** · [한국어](status.ko.md)

Last updated December 22, 2026. See the [work index](index.md) and individual work items for design and verification details.

## 1. Current stage

The single-demo POC works. The registry supports schemas 1.0 and 1.1, validation of external projects, endpoint resolution, settings merge, DFS postorder planning, and IntelliJ XML and Spring YAML generation. Prepare runs process, Compose, and external dependencies in order. The CLI and loopback web UI share the runtime. Some new IDE, browser, and native picker flows still need direct verification. Python, JSON, and Compose are POC choices.

Develop Injector at the repository root. The Java and Vault demos live at `examples/demo/`, and the Spring probe at `examples/spring-config/`. Run `python injector.py ...` from the root and open the demo Maven project separately in IntelliJ.

## 2. Feature status

| Feature | Status | Behavior and limits | Evidence |
|---|---|---|---|
| JVM and environment merge | Partial | Legacy merge. Registry supports provenance and conflict checks for JVM, environment, and Spring settings. Runner limits are in T-060. | `injector.py:resolve` |
| IntelliJ injection | Implemented for Application configurations | Generates XML and Spring YAML. A configured local External Tool prepares dependencies before Run or Debug. | T-060, T-120 |
| IntelliJ XML destination | Implemented | Dashboard and CLI can write directly to an IntelliJ project file and preserve the existing configuration name. | T-480 |
| IntelliJ XML destination picker | Implemented | The dashboard opens a desktop dialog to select an existing or new XML path. | T-490 |
| Legacy real or mocked API | Partial | The mock or real profile chooses WireMock or Catalog. | Demo `config/project.json` |
| DB, Kafka, and Redis startup | Partial | Fixed Compose services with healthchecks. The demo app does not use those services directly. | Demo `docker/compose.yaml` |
| Main app | Partial | CLI Java and Podman paths. Developers start IntelliJ Debug. | `injector.py:main` |
| `plan` | Complete for planning | `--project` prints DFS order and dependency metadata. The legacy summary remains available. | T-040 |
| `down` | Partial | Removes containers and networks for the fixed Compose project. Session ownership and recovery are tracked separately. | `injector.py:compose` |
| Vault mock | Complete for demo | WireMock KV v2 read paths with per-service values and a fixed local token. Company Vault and SDK integrations remain unverified. | T-130, T-131 |
| LLM registration | Implemented | A reusable search gathers source locations. The onboarding guide resolves remaining candidates and records evidence before registry review. | T-005, T-140, T-340 |
| Registry schema | Complete | Version 1.0 and the 1.1 Spring extension. | T-010, T-140 |
| Spring YAML and JVM settings | Complete for local rendering | Types and environment placeholders are preserved. IntelliJ uses an additional location. | T-140 |
| Registry loading | Complete for validation | Validates schema, references, and paths. Prepare can use external projects. | T-020 |
| Endpoint and settings resolution | Complete in memory | Resolves caller contexts, merges settings, records provenance, checks conflicts, and handles secret references. | T-030 |
| DFS and shared dependencies | Complete for planning | Postorder traversal, deduplication, and cycle reporting. | T-040 |
| Execution and readiness | Complete for initial scope | Process, Compose, and external runners. HTTP, TCP, and container healthchecks. Owned resources are cleaned up. | T-050 |
| Prepare target | Partially verified | Prepares dependencies and generates Debug configuration. New IDE flow still needs a direct check. | T-060 |
| Browser preparation | Partially verified | Double-click launchers, loopback API, and UI. Manual browser checks remain. | T-150 |
| Registry editor | Partially verified | Opens, validates, and saves files, detects external edits, and uses OS pickers. The macOS picker remains to be verified. | T-170 |
| Per-app files | Implemented | Combines `nodeFiles` and edits individual files in the browser. | T-190 |
| Registry autocomplete | Verified in Windows Chrome | Suggests node file paths, dependencies, injection endpoints, and execution fields. | T-420 |
| Injection rule repair | Verified in Windows Chrome | Validates reachable profiles for key conflicts and edits or removes existing rules in a node draft. | T-440 |
| Central registry storage | Partially verified | Select a registry file separately from the source folder. Shares settings from Injector's `registries/` and isolates runtime state per file and worktree. | T-200 |
| Web selection persistence | Implemented | Normal launches restore the last successfully loaded project and registry paths. | T-240 |
| Registry execution check | Implemented | Browser and CLI check declared settings and runner requirements. Both report the IntelliJ module and main class for IDE confirmation. | T-220, T-230, T-320 |
| Dependency graph | Partially verified | Profile and app filters and direct connection highlighting. Small and large layout checks remain. | T-180 |
| Verifier | Integrated | The original Gradle upgrade verifier runs from `verifier/`. | T-250 |
| Java dependency upgrades | Design complete | Planned comparison of resolved dependencies, consumer compatibility, runtime behavior, and upstream release evidence. | [T-510](work-items/T-510.md) |
| Read-only Gradle upgrade review | Dogfooded | The skill traces catalog and plugin declarations, scoped lock entries, publisher guidance and existing reports to source. | [T-530](work-items/T-530.md) |
| Container engine | Podman only | CLI, web, IntelliJ preparation, and Verifier use Podman and `podman-compose`. A registry can declare the engine. Windows checks cover port ranges, environment overrides, and local image builds. | [T-580](work-items/T-580.md), [T-590](work-items/T-590.md) |
| Registry-based project setup | Verified on Windows | A central registry can select the source folder, default profile, IntelliJ XML path, and app working directory. The dashboard and CLI allow worktree overrides. | [T-560](work-items/T-560.md), [T-580](work-items/T-580.md) |
| Cross-registry dependencies | Verified on Windows | Import application or other nodes into one DFS plan and start them in their own checkout under the root session. Declared SDK discovery contributes to planning and the graph. | [T-570](work-items/T-570.md), [T-580](work-items/T-580.md) |
| HTTP observation | Implemented for one local edge | CLI recording, paired worktree execution, and Verifier comparison with side-by-side results on the dependency graph. | T-260, T-310 |
| Correlated request trace | Implemented for local Loki | Compares HTTP and Kafka events across worktrees and identifies missing required events. | T-330 |
| Local fix verification | Implemented for version 2 scenarios | Checks initial and final state, verifies a named failure and its fix, and saves node startup evidence. | T-350 |
| Worktree verification suite | Implemented for one target and profile | Combines fix and parity checks with fresh sessions and linked JSON and Markdown reports. | T-360 |
| Trace event counts | Implemented for correlated events | Checks expected and forbidden effects within a configured settling window. | T-370 |
| Non-interactive agent workflow | Partially implemented | `check-suite` and `verify-suite` share a read-only preflight with structured diagnostics. The full target-project workflow is open. | T-380 |
| Local runtime for agent sessions | Verified on Windows | Session CLI, live logs, owned infrastructure reset, and local MCP with a reconnectable worker. | [T-600](work-items/T-600.md), [Guide](agent-runtime.md) |
| Devin integration | Setup and local STDIO verified on Windows | The guide covers the Cloud VM CLI, plugin installation in Cloud and Devin CLI, and optional STDIO MCP registration. | [T-610](work-items/T-610.md), [Devin guide](devin.md) |
| Sandbox runtime dogfood | Verified with local Podman and Spring Boot | Federated endpoint aliases, dependency groups, a read-only CLI and MCP check, and direct Java process launch with Spring YAML. | [T-620](work-items/T-620.md) |
| Sandbox lifecycle | Verified with Windows Podman and MCP | Same-session restart and retry, target restart, startup cancellation, port-scoped admission, and read-only diagnostics for both session families. | [T-630](work-items/T-630.md) |
| Sandbox health and verification | Verified on Windows and Podman | Live readiness, worker and broker logs, full masked output archives, and independent verification runs within an attempt. | [T-640](work-items/T-640.md) |
| Devin configuration and scope | Implemented | Generated absolute Python configuration, approved worktree selection, broker diagnostics and automatic startup, and preview-first RESET. | [T-650](work-items/T-650.md) |
| Agent diagnostics and settings evidence | Verified on Windows | Host and launch diagnostics, scoped capabilities, redacted environment provenance, and explicit file and setting masks. | [T-660](work-items/T-660.md) |
| Sandbox regression | macOS, Windows, and Ubuntu CI passed | Covers native path handling, Podman ownership and cleanup, startup cancellation, port conflicts, health degradation, and MCP reconnection. | [T-670](work-items/T-670.md) |
| Sandbox dual-stack restart | Implemented | Matches owned dual-stack listeners during restart, protects unrelated listeners, and reports an earlier runtime attempt when its workload manifest remains. | [T-680](work-items/T-680.md) |
| Sandbox evidence and Java diagnostics | Implemented | Keeps Spring launch YAML by attempt until reset, uses a portable TCP test, and reports the direct process Java separately from host tools. | [T-690](work-items/T-690.md) |
| MCP interaction and sandbox performance | Implemented | Compact launch discovery and bounded waits reduce agent calls. Target planning, verification lookup, and Compose preflight reuse shared work. | [T-700](work-items/T-700.md) |
| Sandbox port conflict attribution | Implemented | Check identifies verified sandbox owners within the caller's scope and keeps conflicting launches blocked. | [T-710](work-items/T-710.md) |
| Project checks for agents and CI | Implemented | Quick check and full verification share entry points, test suites, JSON verdicts and evidence across local and CI runs. | [T-720](work-items/T-720.md) |
| Agent change verification | Implemented | Coding skill and MCP instructions tell agents to trigger repository-defined checks during ordinary edits. CLI and MCP use the same snapshot runner and evidence format. | [T-730](work-items/T-730.md) |
| Verification verdict reliability | Implemented | Requires consistent before-and-after assertions, all declared report sources, and observed proxy traffic for a passing resilience check. | [T-740](work-items/T-740.md) |
| Evidence applicability | Implemented | Historical verdicts stay available. Current verdicts require the same checkout, policy and recorded scenario inputs. | [T-750](work-items/T-750.md) |
| Evidence per claim | Implemented | Approved behavior claims declare required checks. Focused executions report both claim and full policy outcomes. | [T-760](work-items/T-760.md) |
| Impact-based check selection | Implemented | Recommends checks with reasons and keeps full-policy completion distinct from a focused run. | [T-770](work-items/T-770.md) |
| Verification policy onboarding | Implemented | Discovers Gradle wrappers and JVM test sources, then drafts per-module test report paths for review. | [T-780](work-items/T-780.md) |
| Completion gate | Implemented | CLI and MCP recheck the current evidence before accepting completion for a full policy or a selected claim. | [T-790](work-items/T-790.md) |
| Verification efficiency | Implemented | Shares Git metadata within a run while keeping independent checkouts. Supports compact progress polling. | [T-800](work-items/T-800.md) |
| Verifier first run and rollout | Implemented | Uses the active Python for the inventory demo, scopes monorepo discovery, reports stale brokers and missing MCP policy configuration, and measures full checkout costs. | [T-940](work-items/T-940.md) |
| Verifier approval and operation | Implemented | Checks execution fingerprints, drafts service tasks, enforces a run budget and indexes histories with optional retention pruning. | [T-950](work-items/T-950.md) |
| Monorepo snapshots and registry entry points | Implemented | Omits reviewed Git links and diagnoses missing snapshot entry points for registry-based process checks. | [T-960](work-items/T-960.md) |
| Sparse Verifier checkouts | Implemented | Materializes reviewed directories per check and reports excluded changes and checkout timing. | [T-970](work-items/T-970.md) |
| Sparse checkout compatibility | Implemented | Requires Git 2.35 or later for sparse checks, verifies cone and root file presence, and surfaces the Gradle launcher JDK during drafting. | [T-980](work-items/T-980.md) |
| Plan diagnostics and failed checkouts | Implemented | Plans report missing declared inputs. CLI and MCP can retain the original workspaces of unsuccessful checks. | [T-990](work-items/T-990.md) |
| Broker recovery and IDE handoff | Implemented | Holds a lifetime lock, retries safe refused requests once, reports startup diagnostics and gives debug-ready sessions an IDE launch action. | [T-1000](work-items/T-1000.md) |
| Selective verification | Implemented | Guides agents to targeted project tests by default and surfaces scope warnings, run issues and check verdicts in CLI and MCP. | [T-1010](work-items/T-1010.md) |
| Headless Gradle launch | Implemented | Draft conversion adds a process variant for reviewed Boot applications. The sandbox builds and runs the selected archive and checks readiness. | [T-1020](work-items/T-1020.md) |
| Sandbox recovery and pre-boot checks | Implemented | Archives sessions with their ownership records, scans Spring placeholder references, and recovers missing saved web selections. | [T-1030](work-items/T-1030.md) |
| Public parcel quote dogfood | Implemented | Exercises reviewed registration, Spring injection, headless Gradle and regression evidence in a disposable checkout. HTTP edge scenarios accept response expectations, and Gradle no-argument JUnit names match a bare method selector. | [T-1040](work-items/T-1040.md) |
| Visual walkthrough | Documented | The [README](../README.md) covers planning, the live dashboard and parcel verification. The [reference](local-guide.md) covers setup and commands. | [T-1050](work-items/T-1050.md) |
| Parcel first run | Implemented | The [parcel demo](../examples/demo/parcel-quote/README.md) runs JDK detection, HTTP observation, session reset and regression verification with `seed.py --verify`. | [T-1060](work-items/T-1060.md) |
| Gradle Boot build before Compose | Implemented | Runs the reviewed host Gradle task before image building and validates the archive. | [T-1070](work-items/T-1070.md) |
| Agent discovery and diagnosis | Implemented | Target-specific variants, compact status, next actions, recent logs and selected check evidence. | [T-1080](work-items/T-1080.md) |
| Verification checkout consistency | Implemented | Imported services use the matching snapshot and out-of-scope projects block the comparison. | [T-1090](work-items/T-1090.md) |
| JUnit execution evidence | Implemented | Validate reported totals and disabled or skipped test cases. Reject incomplete evidence. | [T-1100](work-items/T-1100.md) |
| Restart recovery | Implemented | Use the active graph for recovery after a failed launch attempt. | [T-1110](work-items/T-1110.md) |
| Port validation | Implemented | Validate Compose host and target port pairs and detect overlapping host claims. | [T-1120](work-items/T-1120.md) |
| MCP input and worker health | Implemented | Resolve default inputs consistently and detect loss of the verification worker. | [T-1130](work-items/T-1130.md) |
| Verification scope evidence | Implemented | Expose excluded changes in compact and gate responses. | [T-1140](work-items/T-1140.md) |
| Registration and skill synchronization | Implemented | Keep the source root in generated registries and refresh the installed registration guide. | [T-1150](work-items/T-1150.md) |
| Runtime module responsibilities | Implemented | Separate tested cohesive responsibilities while keeping existing entry points usable. | [T-1160](work-items/T-1160.md) |
| Single-call startup and verification | Implemented | Return compact launch status or the selected verification result in one bounded CLI or MCP call. | [T-1170](work-items/T-1170.md) |
| Faster masked log search | Implemented | Capture available output in batches and search retained masked lines across nodes with a resumable cursor. | [T-1180](work-items/T-1180.md) |
| Dependency diagnosis and startup timings | Implemented | Identify the affected dependency and report completed startup phase timings from the current attempt. | [T-1190](work-items/T-1190.md) |
| Independent sandbox integration checks | Implemented | Run live Podman, Gradle and MCP checks even when demo prerequisites fail. Preserve any full-suite failure. | [T-1200](work-items/T-1200.md) |
| Parallel sandbox startup | Implemented | Start independent dependencies concurrently within a bounded worker pool and maintain dependency readiness and rollback. | [T-1210](work-items/T-1210.md) |
| Warm sandbox reuse | Implemented | Discover an exact matching session, refresh its target and retain ready dependencies only when their effective configuration matches. | [T-1220](work-items/T-1220.md) |
| Offline data snapshots | Implemented | Capture stopped session named volumes and scratch, preview and recover checked restores, retain snapshots across RESET. | [T-1230](work-items/T-1230.md) |
| Independent Podman projects | Implemented | Admit ready nodes efficiently, overlap independent Compose projects and batch ownership checks. | [T-1240](work-items/T-1240.md) |
| Durable snapshot operations | Implemented | Track independent snapshot workers, progress, bounded waits, reconnectable jobs and idempotency. | [T-1250](work-items/T-1250.md) |
| Safe restore admission | Implemented | Verify staged scratch before storage mutation and recover interrupted replacement. | [T-1260](work-items/T-1260.md) |
| Resilient log collection | Implemented | Bound pathological lines, retain masked ordinary output and report independent capture failures. | [T-1270](work-items/T-1270.md) |
| Sandbox storage inventory | Implemented | Measure scoped local file usage and explicitly prune stopped-session node logs using a fresh preview token. | [T-1280](work-items/T-1280.md) |
| Durable sandbox cleanup | Implemented | Track STOP and confirmed RESET across client disconnects, report progress and require recovery of interrupted cleanup. | [T-1290](work-items/T-1290.md) |
| Launch and rollback attribution | Implemented | Preserve the failing node and cleanup diagnostic when preparation fails. | [T-1300](work-items/T-1300.md) |
| Process cleanup and concurrent session state | Implemented | Stop POSIX processes without waiting on zombies and recheck transient file lookups. | [T-1310](work-items/T-1310.md) |
| Recheck sandbox verification evidence | Implemented | Recheck saved observations, reports and baselines on read. Inconclusive results retain the recorded verdict. | [T-1320](work-items/T-1320.md) |
| Bound latest verification lookup cost | Implemented | Read one indexed run on status and degrade safely when its request is damaged. | [T-1330](work-items/T-1330.md) |
| Keep data jobs tied to their launch attempt | Implemented | Reject earlier data request IDs after restart and label historical results. | [T-1340](work-items/T-1340.md) |
| Preserve readiness evidence in volume recovery tests | Implemented | Preserve the full status when a snapshot restart misses readiness. The intermittent CI cause remains open. | [T-1350](work-items/T-1350.md) |
| Stage Gradle Boot JARs with configuration on demand | Implemented | Register the staging task on the selected project before task selection. | [T-1360](work-items/T-1360.md) |
| Check Spring configuration and snapshot storage before launch | Implemented | Resolve local Spring imports and report anonymous Compose volume destinations before startup. | [T-1370](work-items/T-1370.md) |
| Run warm variant changes and migration rehearsals | Implemented | Restart one workload, prepare portable settings and verify a variant matrix on one checkout. | [T-1380](work-items/T-1380.md) |
| Use stable process identities on Linux | Implemented | Use kernel start ticks and boot ID for new ownership records. | [T-1390](work-items/T-1390.md) |
| Kafka observation and scenario drafts | Implemented | Compare owned Kafka checkpoints, sample record offsets and draft expectations from intact HTTP evidence. | [T-1400](work-items/T-1400.md) |
| Manual HTTP scenario recording | Implemented | Record local interactions in a ready sandbox and review independent response checks before replay. | [T-1410](work-items/T-1410.md) |
| Cross-platform recording and replay review | Implemented | Replay explicit variant choices, isolate suite export errors and reject inconsistent response evidence. | [T-1420](work-items/T-1420.md) |
| Prevent misleading passes during replay | Implemented | Check evidence, retry inputs, baseline compatibility and required Spring references. Expose response coverage. | [T-1430](work-items/T-1430.md) |
| Detect changed dependency inputs on warm restart | Implemented | Track read-only bind mounts, Python entry scripts and declared source paths before a target refresh. | [T-1440](work-items/T-1440.md) |
| Replay ordered HTTP interactions | Implemented | Use response IDs, selected business headers and per-step checks within a case. | [T-1450](work-items/T-1450.md) |
| Correlate Kafka publication and consumption by business ID | Implemented | Check delivery identity and duplicate counts within a request. | [T-1460](work-items/T-1460.md) |
| Check region-specific Spring imports and snapshot readiness before launch | Implemented | Compare Spring regions, stage nested Gradle modules on demand and report every unowned volume. | [T-1470](work-items/T-1470.md) |
| Switch a target or group member in a warm session | Implemented | Reuse the same dependencies while switching one app or restoring its profile default. | [T-1480](work-items/T-1480.md) |
| Report VDC migration keys by source scope | Implemented | Count keys per module beyond the location preview. | [T-1490](work-items/T-1490.md) |
| Prepare declared fixtures and check Spring property defaults | Implemented | Resolve imported fixtures and dependency module properties. | [T-1500](work-items/T-1500.md) |
| Detect broker source edits and resolve exact Spring additional files | Implemented | Check local edits and load explicit classpath config files. | [T-1510](work-items/T-1510.md) |
| Run a local etcd member and recover per-session service data | Implemented | Exercise direct etcd startup and four-service recovery with Podman. | [T-1520](work-items/T-1520.md) |
| Reconcile sandbox reads across MCP and CLI | Implemented | Expose adapter and broker drift plus scoped session and process identity. | [T-1530](work-items/T-1530.md) |
| Guard local overrides and verify a gateway with a Redis-backed upstream | Implemented | Check local settings, seed paired fixtures and replay eight reviewed cases. | [T-1540](work-items/T-1540.md) |
| Readiness and evidence | Implemented | Checks live Podman ownership and health. Requires execution evidence per report pattern. Older verification results require a new run for approval. | [T-810](work-items/T-810.md) |
| Recovery and evidence consistency | Implemented | Full restart handles removed nodes. Inventory isolates unreadable records. The editor detects parent registry changes, and Verifier diagnoses policies and checks saved decisions. Windows workers launch without a visible console. | [T-820](work-items/T-820.md) |
| Recover Verifier runs | Implemented | CLI and MCP list recent runs by checkout and policy. The gate can require the task baseline. Windows checks broker storage before launch. | [T-830](work-items/T-830.md) |
| Stable comparison inputs | Implemented | The sandbox preserves baseline observations at admission. Verifier checks JUnit failure and error counts against recorded test cases. | [T-840](work-items/T-840.md) |
| Agent verification roadmap | Implemented | Eight priorities with scoped implementations and reproduction evidence. | [T-850](work-items/T-850.md) |
| JUnit test preservation | Implemented | Opt-in comparison of passing cases by module report directory, class, name and count. | [T-860](work-items/T-860.md) |
| PIT mutation preservation | Implemented | Compare reviewed and candidate tests on the candidate code and block lost mutation kills. | [T-865](work-items/T-865.md) |
| JVM architecture rules | Implemented | Run reviewed ArchUnit tests with a copied violation store and detect new dependencies and cycles. | [T-870](work-items/T-870.md) |
| HTTP service compatibility | Implemented for one reviewed edge | Check OpenAPI changes and all four consumer/provider pairings before approval. | [T-880](work-items/T-880.md) |
| Full test environment | Verified on Windows | A clean checkout passed all 13 stages, including 150 unskipped Python tests, the live shop suite and the JVM verifier. | T-390 |
| Web dashboard | Verified in Windows Chrome | Project selection, execution, the dependency graph, and worktree verification share the local browser workflow. | T-400 |
| Web server shutdown | Implemented | The dashboard exits the local server after confirmation and prevents shutdown during active work. | T-430 |
| Container readiness monitor | Implemented | Watches Compose dependencies by registry readiness and running containers by Podman health. | T-450, T-580 |
| Container rediscovery | Verified on restart | Automatically lists running containers if the active plan has no live Compose matches, and restores browser selections. | T-500, T-580 |
| Graph running badges | Implemented | Marks running Compose nodes in the graph's selected app or all-apps view. | T-460 |
| Readiness and shutdown completion | Implemented | Shows live Compose readiness in the graph, retains completed progress, and reports each managed resource after shutdown. | T-470 |
| Saved verification evidence | Implemented | Reopens project-scoped web runs from disk and shows case verdicts, differences, and recordings. | T-410 |
| Shop monorepo demo | Implemented | Six Gradle JVM modules run with shared infrastructure and replaceable pricing. | T-270 |
| Shop demo Vault and logs | Implemented | All six apps read their own Vault path, including both Pricing variants. One Loki query finds related checkout HTTP and Kafka events by request ID. | T-280, T-290 |
| Execution and comparison review fixes | Implemented | Default registry session identity, Compose port validation, local process diagnostics, selected HTTP query values, and original array indexes for Verifier exclusions. | T-300 |
| Custom hostnames | Partially verified | Preview, apply, remove, and resolution checks on Windows and macOS. Elevated system application remains. | T-070, T-160 |
| macOS and Windows launchers | Partially verified | Finder and VBS launchers with CI on both systems. Direct Finder verification remains. | T-160 |
| Variant overrides | Complete | Request-specific choices apply to the plan, graph, and injection. | T-080 |
| Sessions and recovery | Complete for documented ownership | Checks ports, foreign Compose services, and Podman connection identity. Stops owned resources in reverse order. Recovery archives stale ownership records. | T-050, T-090, T-580 |

`registration-draft.json` is a review artifact. Convert a reviewed profile into a new runtime candidate with `draft-convert`. [T-100](work-items/T-100.md)

## 3. Source map

| Path | Responsibility |
|---|---|
| [injector.py](../injector.py) | CLI, legacy resolution, XML generation, Compose calls, Java execution |
| [tests/test_injector.py](../tests/test_injector.py) | Legacy settings and generation checks plus Vault option and service selection |
| [registry-v1 schema](../schemas/registry-v1.schema.json) | Registry 1.0 |
| [registry-v1.1 schema](../schemas/registry-v1.1.schema.json) | Spring extension |
| [runtime.py](../injector_core/runtime.py) | Prepare, stop, sessions, and readiness |
| [web.py](../injector_core/web.py) | Loopback server and job API |
| [rendering.py](../injector_core/rendering.py) | YAML and IntelliJ XML generation |
| [registry.py](../injector_core/registry.py) | Registry loading and reference validation |
| [tests/test_registry.py](../tests/test_registry.py) | Loader and CLI validation tests |
| [Demo settings](../examples/demo/config/project.json) | Legacy demo configuration |
| [Demo Java sources](../examples/demo/src/main/java/poc/) | Main app and Catalog |
| [Demo Docker files](../examples/demo/docker/) | Compose, Dockerfile, and WireMock mappings |
| [Registration skill](../skills/injector-register-monorepo/) | Tracked skill source |

The installed skill copy lives outside Git. Synchronize changes from the repository and verify the installed copy.

## 4. Verification

- The November 21 Windows review passed all 130 Python tests with Spring Boot and WireMock Vault enabled, plus five browser tests. The temporary Docker and Java smoke test exercised both demo profiles and queried PostgreSQL. See T-090 through T-120 for individual checks.
- Windows passed 113 tests including real Spring Boot and WireMock Vault integration. The Linux runtime check passed 16 tests.
- Actual Docker dependencies were prepared and cleaned up using CLI dummy and real profiles and the web API. Java Main successfully called real Catalog using generated JVM arguments and environment.
- Legacy IntelliJ Debug was verified before moving the demo. Spring XML generation and parsing were verified and real Spring Boot received the equivalent JVM arguments. The new IntelliJ UI path still needs a check.
- Skill checks covered format, links, demo planning, Spring configuration channels, and a scoped first-registration walkthrough with a Gradle path mapping and unresolved configuration. Independent execution and a work monorepo remain pending.

See the [verification history](validation-history.md) for historical environments and procedures. Each work item records its latest evidence.

## 5. Handoff

The [T-850](work-items/T-850.md) agent verification roadmap is implemented for the documented scope of each work item.

Repeat the focused Verifier run in Wing with the reviewed Git link exclusion. Record checkout timing from the actual monorepo. [T-960](work-items/T-960.md#resume-point)
The Wing field report covered the processor module. Set the reviewed JDK in the execution environment then measure the full-suite policy and compare the full and sparse results on the same revisions. [T-980](work-items/T-980.md#wing-field-report-and-next-run)

Both platforms share the local UI. See T-170 for editing and T-180 for the graph. The portable integration fixture verified registration and mixed execution. Verify the same flow with a work monorepo and a real macOS IntelliJ session. [T-110](work-items/T-110.md) · [T-120](work-items/T-120.md)

A fixture can exercise the model while a work monorepo is unavailable. D-01 through D-09 remain in the design. Recheck any running resources at the start of the next session.

## 6. Record the next handoff

Update the work item with deliverables, checks performed, open issues, and the next action. When pausing, record the changed files, failed commands, and reproduction steps. Update this page and the index together.
