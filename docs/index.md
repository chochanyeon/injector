# Work index

**English** · [한국어](index.ko.md)

Last updated December 22, 2026. Each T-ID groups design, development, verification, and the point at which to resume.

## 1. Work items

Follow the order below. T-130, T-131, and T-140 were prioritized after T-040 at the user's request. T-150 followed T-060 to add the browser workflow. Each work item lists its prerequisites.

| Work ID | Work item | Design | Development | Verification |
|---|---|---|---|---|
| [T-000](work-items/T-000.md) | Single-demo POC | Complete for POC | Complete | Complete for documented scope |
| [T-005](work-items/T-005.md) | LLM monorepo onboarding and Spring configuration audit | Complete for discovery | Complete | Format, examples, and scoped walkthrough verified |
| [T-010](work-items/T-010.md) | Application registry schema | Complete | Complete | Schema verified |
| [T-020](work-items/T-020.md) | Registry loading, validation, and project selection | Complete | Complete | Loading and references verified |
| [T-030](work-items/T-030.md) | Endpoint resolution and settings injection | Complete | Complete | Resolution and merge verified |
| [T-040](work-items/T-040.md) | DFS execution planning | Complete | Complete | Planning verified |
| [T-130](work-items/T-130.md) | WireMock-based Vault configuration API mock | Complete for the request contract | Complete | KV v2 demo verified |
| [T-131](work-items/T-131.md) | Service-specific Vault paths and values | Complete | Complete | Two-service demo verified |
| [T-140](work-items/T-140.md) | External Spring YAML and AI-assisted registry maintenance | Complete | Complete for local IntelliJ generation | Verified with Spring Boot |
| [T-050](work-items/T-050.md) | Execution and readiness checks | Complete for initial execution | Complete | Documented scope verified |
| [T-060](work-items/T-060.md) | Target app execution pipeline | Complete for supported runners | Complete | New IDE Debug flow pending |
| [T-150](work-items/T-150.md) | Browser environment preparation | Complete | Complete | Manual browser verification pending |
| [T-070](work-items/T-070.md) | Custom hostnames | Complete for hosts on macOS and Windows | Complete | System changes with elevation pending |
| [T-160](work-items/T-160.md) | macOS and Windows launch support | Complete | Complete | Finder and IDE checks pending |
| [T-170](work-items/T-170.md) | Local registry.json editor | Complete | Complete | macOS picker pending |
| [T-180](work-items/T-180.md) | Registry dependency graph | Complete | Complete | Small viewport and large graph checks pending |
| [T-190](work-items/T-190.md) | Per-app execution and settings files | Complete | Complete | Compatibility, editor, and processes verified |
| [T-200](work-items/T-200.md) | Separate registry storage from source worktrees | Complete | Complete | Native picker and IDE import checks pending |
| [T-210](work-items/T-210.md) | English and Korean documentation | Complete | Complete | Language navigation and links verified |
| [T-220](work-items/T-220.md) | Check registry execution requirements | Complete | Complete | See test results and limits in the work item |
| [T-230](work-items/T-230.md) | Fix execution and validation issues found in review | Complete | Complete | Compose, CLI, and browser regression checks |
| [T-240](work-items/T-240.md) | Remember the selected project and registry | Complete | Complete | Server restart and browser load regression checks |
| [T-080](work-items/T-080.md) | Per-dependency real or mock execution | Complete | Complete | Demo and process scenarios verified |
| [T-090](work-items/T-090.md) | Session, failure, and stop policies | Complete for session ownership | Complete | Windows regression and Docker identity verified |
| [T-100](work-items/T-100.md) | LLM registration draft validation and conversion | Complete for one reviewed profile | Complete | Converter and skill verified |
| [T-110](work-items/T-110.md) | Multi-app integration verification | Complete for the portable fixture | Complete | Windows integration verified |
| [T-120](work-items/T-120.md) | Automatic preparation before IDE execution | Complete for JVM Application configurations | Complete | CLI regression and IDE exit-code contract verified |
| [T-250](work-items/T-250.md) | Bring Injector and Verifier into one repository | Complete | Complete | Source history and Gradle tests verified |
| [T-260](work-items/T-260.md) | Observe and compare one local HTTP dependency | Complete for one edge | Complete | CLI, API and Edge demo verified |
| [T-270](work-items/T-270.md) | Multi-service shop monorepo demo | Complete | Complete | Windows Docker and JVM integration verified |
| [T-280](work-items/T-280.md) | Shop demo Vault and log integration | Complete | Complete | Windows Vault settings and HTTP-to-Kafka log correlation verified |
| [T-290](work-items/T-290.md) | Vault settings for every shop service | Complete | Complete | Six startup reads verified in both profiles |
| [T-300](work-items/T-300.md) | Review fixes for execution and comparison | Complete | Complete | Five regressions and both shop profiles verified |
| [T-310](work-items/T-310.md) | Compare one HTTP scenario across worktrees | Complete | Complete | Live Git worktree comparison verified on Windows |
| [T-320](work-items/T-320.md) | Check registry execution requirements from the CLI | Complete | Complete | Windows CLI and live Compose configuration verified |
| [T-330](work-items/T-330.md) | Compare a correlated HTTP and Kafka trace | Complete | Complete | Live PASS, downstream change and missing consumer verified |
| [T-340](work-items/T-340.md) | Search for dependency evidence during registration | Complete | Complete | Shop, scoped fixture, and installed copy verified |
| [T-350](work-items/T-350.md) | Verify a fix with reproducible checkout evidence | Complete for one scenario | Complete | Windows Docker and JVM fix verification complete |
| [T-360](work-items/T-360.md) | Run a fix and its regression scenarios together | Complete | Complete | Windows process and live shop suite verified |
| [T-370](work-items/T-370.md) | Verify required and forbidden event counts | Complete | Complete | Live Windows suite verified Kafka counts of one and zero |
| [T-380](work-items/T-380.md) | Run registration and verification without manual prompts | Preflight defined | Partial | Shared suite preflight and CLI verified on Windows |
| [T-390](work-items/T-390.md) | Build and run the full test environment | Complete | Complete | All 13 stages passed on Windows. Native macOS run pending |
| [T-400](work-items/T-400.md) | Run and inspect local work in the web dashboard | Complete | Complete | Windows Chrome desktop and narrow layouts verified |
| [T-410](work-items/T-410.md) | Reopen saved verification evidence from the dashboard | Complete | Complete | Complete |
| [T-420](work-items/T-420.md) | Registry editor autocomplete | Complete | Complete | Windows desktop verified |
| [T-430](work-items/T-430.md) | Shut down the web server from the dashboard | Complete | Complete | Windows VBS and Chrome verified |
| [T-440](work-items/T-440.md) | Validate and repair injection rules | Complete | Complete | Windows API and desktop verified |
| [T-450](work-items/T-450.md) | Monitor Docker container readiness | Complete | Complete | Windows Docker and Chrome |
| [T-460](work-items/T-460.md) | Show running Docker services on the dependency graph | Complete | Complete | Windows Docker and Chrome |
| [T-470](work-items/T-470.md) | Show completed shutdown and readiness | Complete | Complete | Windows Docker and Chrome |
| [T-480](work-items/T-480.md) | Write IntelliJ configuration to a selected path | Complete | Complete | Windows CLI and Chrome |
| [T-490](work-items/T-490.md) | Pick an IntelliJ XML destination | Complete | Complete | Windows native dialog and Chrome |
| [T-500](work-items/T-500.md) | Rediscover Docker containers after a restart | Complete | Complete | Windows Docker restart and Chrome |
| [T-510](work-items/T-510.md) | Java dependency upgrade verification | Complete | Not started | Not run |
| [T-520](work-items/T-520.md) | Read-only Java upgrade review skill | Complete | Complete | Windows helper checks and Gradle/Maven dogfood |
| [T-530](work-items/T-530.md) | Gradle-only upgrade review | Complete | Complete | Windows helper tests and two Gradle builds |
| [T-540](work-items/T-540.md) | Podman container engine | Complete | Complete | Partial · Podman CLI simulation and live Windows Docker |
| [T-550](work-items/T-550.md) | Podman default engine | Complete | Complete | Windows Podman build and demo; macOS pending |
| [T-560](work-items/T-560.md) | Registry-based project setup | Complete | Complete | CLI, web, and Windows Podman demo |
| [T-570](work-items/T-570.md) | Cross-registry dependencies and Podman pods | Complete | Complete | Windows cross-registry launch and Kubernetes YAML smoke |
| [T-580](work-items/T-580.md) | Podman-only runtime and registry dogfood fixes | Complete | Complete | Windows Podman, registry planning, and session recovery |
| [T-590](work-items/T-590.md) | Injector and Verifier self-check on Podman | Complete | Complete | Windows Podman integration and regression checks |
| [T-600](work-items/T-600.md) | Local runtime for agent sessions | CLI, logs, reset, and MCP contract | Implemented · [Operating guide](agent-runtime.md) | Windows Podman and MCP verified |
| [T-610](work-items/T-610.md) | Devin session and CLI integration | VM CLI, optional MCP and portable plugin | Implemented · [Devin guide](devin.md) | Windows setup checked, Devin Cloud account verification pending |
| [T-620](work-items/T-620.md) | Sandbox runtime dogfood fixes | Workload ownership, preflight, Spring launch | Implemented · [Runtime guide](agent-runtime.md) | Local Podman and Spring Boot, company registry pending |
| [T-630](work-items/T-630.md) | Sandbox lifecycle and ownership diagnostics | Retry, restart, cancel, inventory and scoped startup | Implemented · [Runtime guide](agent-runtime.md) | Windows Podman and MCP verified, Wing pending |
| [T-640](work-items/T-640.md) | Sandbox health, diagnostics and verification runs | Readiness, output archives, repeatable verification | Implemented · [Runtime guide](agent-runtime.md) | Local Windows and Podman checks, Wing pending |
| [T-650](work-items/T-650.md) | Devin setup, worktree scope, and RESET contract | Generated MCP configuration, broker lifecycle, explicit confirmation | Implemented · [Devin guide](devin.md) | CLI and STDIO checks, Wing pending |
| [T-660](work-items/T-660.md) | Host diagnostics, discovery, and settings evidence | Registry-free host probe, scoped catalog, provenance and secret masks | Implemented · [Runtime guide](agent-runtime.md) | Windows, Podman and STDIO checks, Wing pending |
| [T-670](work-items/T-670.md) | Sandbox integration regression | Native path handling, Compose lifecycle and MCP reconnection | Implemented · [Local test commands](work-items/T-670.md#run-locally) | macOS and Windows suites, Ubuntu Podman and MCP passed |
| [T-680](work-items/T-680.md) | Dual-stack restart port ownership | Live replacement, foreign listener protection and attempt status | Implemented | Live socket regressions and mapped address checks |
| [T-690](work-items/T-690.md) | Sandbox evidence and host diagnostics | Spring evidence by attempt, portable port test and selected Java diagnostics | Implemented | Windows and Ubuntu passed · [Wing and macOS field checks](work-items/T-690.md#resume-point) |
| [T-700](work-items/T-700.md) | MCP interaction and sandbox performance | Compact discovery, bounded waits and fewer repeated reads and subprocesses | Implemented · [Agent workflow](agent-runtime.md#connect-an-mcp-client) | Contract and live STDIO checks |
| [T-710](work-items/T-710.md) | Sandbox port conflict attribution | Verified owners, scoped disclosure and a reuse hint | Implemented | Live process, Podman and STDIO checks |
| [T-720](work-items/T-720.md) | Project check and verify entry points | Shared local and CI commands with evidence | Implemented · [Commands](../README.md#check-and-verify-the-repository) | Local and CI verification |
| [T-730](work-items/T-730.md) | Proactive verification of code changes | Baseline comparison, mutations, faults and repeated tests | Implemented · [Setup and policy](change-verification.md) | [Verification and limits](work-items/T-730.md#verification) |
| [T-740](work-items/T-740.md) | Verification verdict reliability | Stable assertion reproduction and complete evidence | Implemented | [Test results](work-items/T-740.md#verification) |
| [T-750](work-items/T-750.md) | Evidence applicability | Checkout, policy, scenario inputs and optional source archive | Implemented | [Test results](work-items/T-750.md#verification) |
| [T-760](work-items/T-760.md) | Evidence per behavior claim | Policy bindings, missing checks and incomplete runs | Implemented | [Test results](work-items/T-760.md#verification) |
| [T-770](work-items/T-770.md) | Impact-based check selection | Git changes and reviewed module dependencies | Implemented | [Test results](work-items/T-770.md#verification) |
| [T-780](work-items/T-780.md) | Verification policy onboarding | Read-only Gradle discovery and onboarding skill | Implemented | [Test results](work-items/T-780.md#verification) |
| [T-790](work-items/T-790.md) | Completion gate | Current evidence for the required policy or claim | Implemented | [Test results](work-items/T-790.md#verification) |
| [T-800](work-items/T-800.md) | Repeated verification efficiency | Reused Git metadata and compact progress | Implemented | [Test results](work-items/T-800.md#verification) |
| [T-810](work-items/T-810.md) | Readiness and evidence | Podman status, report coverage and verdicts | Implemented | [Test results](work-items/T-810.md#verification) |
| [T-820](work-items/T-820.md) | Recovery and evidence consistency | Session recovery, editor conflicts and verification decisions | Implemented | [Test results](work-items/T-820.md#verification) |
| [T-830](work-items/T-830.md) | Recover Verifier runs | Scoped history, task baseline and cancellation | Implemented | [Test results](work-items/T-830.md#verification) |
| [T-840](work-items/T-840.md) | Stable comparison inputs | Sandbox baseline snapshots and JUnit report consistency | Implemented | [Test results](work-items/T-840.md#verification) |
| [T-850](work-items/T-850.md) | Agent verification roadmap | Complete | Implemented for the documented scopes | [Procedure](work-items/T-850.md#verification) |
| [T-860](work-items/T-860.md) | Preserve passing JUnit tests | Complete · 1a/8 | Implemented | [Test results](work-items/T-860.md#verification) |
| [T-865](work-items/T-865.md) | Detect weaker test assertions | Complete · 1b/8 | Implemented | [Windows PIT, CLI and MCP](work-items/T-865.md#verification) |
| [T-870](work-items/T-870.md) | Architecture rules | Complete · 2/8 | Implemented | [Windows ArchUnit, CLI and MCP](work-items/T-870.md#verification) |
| [T-880](work-items/T-880.md) | Service compatibility | Complete · 3/8 | Implemented for one reviewed HTTP edge | [Windows oasdiff, live pairs, CLI and MCP](work-items/T-880.md#verification) |
| [T-890](work-items/T-890.md) | SQL and outbound call counts | Complete · 4/8 | Implemented | [Concurrent and Podman checks](work-items/T-890.md#verification) |
| [T-900](work-items/T-900.md) | Generate and minimize counterexamples | Complete · 5/8 | Implemented | [jqwik and replay verification](work-items/T-900.md#verification) |
| [T-910](work-items/T-910.md) | Database migration verification | Complete · 6/8 | PostgreSQL implemented | [Flyway and Podman verification](work-items/T-910.md#verification) |
| [T-920](work-items/T-920.md) | Concurrency and consistency | Complete · 7/8 | Inventory invariant implemented | [Live concurrent HTTP checks](work-items/T-920.md#verification) |
| [T-930](work-items/T-930.md) | Reduce failing changes | Complete · 8/8 | File subsets and Git bisect implemented | [Reduction verification](work-items/T-930.md#verification) |
| [T-940](work-items/T-940.md) | Verifier dogfooding fixes | Verified · Wing rollout pending | Demo, monorepo discovery, broker freshness, MCP onboarding and run timings | [Verification](work-items/T-940.md#verification) |
| [T-950](work-items/T-950.md) | Verifier approval and operation | Verified | Execution inputs, scoped policy drafts, run deadlines and history | [Verification](work-items/T-950.md#verification) |
| [T-960](work-items/T-960.md) | Monorepo snapshots and registry entry points | Complete | Reviewed Git link exclusions and process path preflight | [Verification](work-items/T-960.md#verification) |
| [T-970](work-items/T-970.md) | Sparse Verifier checkouts | Complete | Per-check cones, excluded changes and checkout timing | [Verification](work-items/T-970.md#verification) |
| [T-980](work-items/T-980.md) | Sparse checkout compatibility | Verified | Git preflight, snapshot integrity and Gradle runtime guidance | [Verification](work-items/T-980.md#verification) |
| [T-990](work-items/T-990.md) | Plan diagnostics and failed checkout retention | Verified | Selected execution inputs and opt-in build workspace retention | [Verification](work-items/T-990.md#verification) |
| [T-1000](work-items/T-1000.md) | Broker recovery and IDE handoff | Verified | Lifetime lock, startup diagnostics and IDE next action | [Verification](work-items/T-1000.md#verification) |
| [T-1010](work-items/T-1010.md) | Selective verification and actionable status | Verified | Usage criteria, plan scope warnings and compact check results | [Verification](work-items/T-1010.md#verification) |
| [T-1020](work-items/T-1020.md) | Headless Gradle launch scaffolding | Verified | Registration, exact boot archive, CI readiness and build cancellation | [Verification](work-items/T-1020.md#verification) |
| [T-1030](work-items/T-1030.md) | Sandbox recovery and pre-boot diagnostics | Implemented | Session archive, Spring placeholder scan and stale web selection fallback | [Verification](work-items/T-1030.md#verification) |
| [T-1040](work-items/T-1040.md) | Public parcel quote dogfood project | Verified | Gradle headless startup, HTTP contract and JUnit evidence | [Verification](work-items/T-1040.md#verification) |
| [T-1050](work-items/T-1050.md) | Illustrated Injector walkthrough | First run and worked examples | README and separate command reference | [Verification](work-items/T-1050.md#verification) |
| [T-1060](work-items/T-1060.md) | README-only parcel walkthrough | First run and repeatability | Demo runner and manual instructions | [Verification](work-items/T-1060.md#verification) |
| [T-1070](work-items/T-1070.md) | Gradle Boot build before Compose | Complete | Preflight, build ordering, restart and failure handling | [Verification](work-items/T-1070.md#verification) |
| [T-1080](work-items/T-1080.md) | Agent discovery and diagnosis | Complete | Target choices, compact status, tail logs and scoped evidence | [Verification](work-items/T-1080.md#verification) |
| [T-1090](work-items/T-1090.md) | Verification checkout consistency | Verified | Imported services use the matching snapshot and out-of-scope projects block the comparison. | [Verification](work-items/T-1090.md#verification) |
| [T-1100](work-items/T-1100.md) | JUnit execution evidence | Verified | Validate reported totals and disabled or skipped test cases. Reject incomplete evidence. | [Verification](work-items/T-1100.md#verification) |
| [T-1110](work-items/T-1110.md) | Restart recovery | Verified | Use the active graph for recovery after a failed launch attempt. | [Verification](work-items/T-1110.md#verification) |
| [T-1120](work-items/T-1120.md) | Port validation | Verified | Validate Compose host and target port pairs and detect overlapping host claims. | [Verification](work-items/T-1120.md#verification) |
| [T-1130](work-items/T-1130.md) | MCP input and worker health | Verified | Resolve default inputs consistently and detect loss of the verification worker. | [Verification](work-items/T-1130.md#verification) |
| [T-1140](work-items/T-1140.md) | Verification scope evidence | Verified | Expose excluded changes in compact and gate responses. | [Verification](work-items/T-1140.md#verification) |
| [T-1150](work-items/T-1150.md) | Registration and skill synchronization | Verified | Keep the source root in generated registries and refresh the installed registration guide. | [Verification](work-items/T-1150.md#verification) |
| [T-1160](work-items/T-1160.md) | Runtime module responsibilities | Verified | Separate tested cohesive responsibilities while keeping existing entry points usable. | [Verification](work-items/T-1160.md#verification) |
| [T-1170](work-items/T-1170.md) | Single-call startup and verification | Complete | Complete | [Verification](work-items/T-1170.md#verification) |
| [T-1180](work-items/T-1180.md) | Faster masked log search | Complete | Complete | [Verification](work-items/T-1180.md#verification) |
| [T-1190](work-items/T-1190.md) | Dependency diagnosis and startup timings | Complete | Complete | [Verification](work-items/T-1190.md#verification) |
| [T-1200](work-items/T-1200.md) | Independent sandbox integration checks | Complete | Complete | [Verification](work-items/T-1200.md#verification) |
| [T-1210](work-items/T-1210.md) | Parallel sandbox startup | Complete | Complete | [Verification](work-items/T-1210.md#verification) |
| [T-1220](work-items/T-1220.md) | Warm sandbox reuse | Complete | Complete | [Verification](work-items/T-1220.md#verification) |
| [T-1230](work-items/T-1230.md) | Offline data snapshots | Complete | Complete | [Verification](work-items/T-1230.md#verification) |
| [T-1240](work-items/T-1240.md) | Independent Podman projects and launch planning | Complete | Complete | [Verification](work-items/T-1240.md#verification) |
| [T-1250](work-items/T-1250.md) | Durable snapshot operations | Complete | Complete | [Verification](work-items/T-1250.md#verification) |
| [T-1260](work-items/T-1260.md) | Safe snapshot admission and scratch replacement | Complete | Complete | [Verification](work-items/T-1260.md#verification) |
| [T-1270](work-items/T-1270.md) | Resilient log collection | Complete | Complete | [Verification](work-items/T-1270.md#verification) |
| [T-1280](work-items/T-1280.md) | Sandbox storage inventory and log retention | Complete | Complete | [Verification](work-items/T-1280.md#verification) |
| [T-1290](work-items/T-1290.md) | Durable sandbox cleanup | Complete | Complete | [Verification](work-items/T-1290.md#verification) |
| [T-1300](work-items/T-1300.md) | Preserve node identity during startup failure and rollback | Complete | Complete | [Verification](work-items/T-1300.md#verification) |
| [T-1310](work-items/T-1310.md) | Process cleanup and concurrent session state | Complete | Complete | [Verification](work-items/T-1310.md#verification) |
| [T-1320](work-items/T-1320.md) | Recheck sandbox verification evidence | Complete | Complete | [Verification](work-items/T-1320.md#verification) |
| [T-1330](work-items/T-1330.md) | Bound latest verification lookup cost | Complete | Complete | [Verification](work-items/T-1330.md#verification) |
| [T-1340](work-items/T-1340.md) | Keep data jobs tied to their launch attempt | Complete | Complete | [Verification](work-items/T-1340.md#verification) |
| [T-1350](work-items/T-1350.md) | Preserve readiness evidence in volume recovery tests | Complete | Complete | [Verification](work-items/T-1350.md#verification) |
| [T-1360](work-items/T-1360.md) | Stage Gradle Boot JARs with configuration on demand | Complete | Complete | [Verification](work-items/T-1360.md#verification) |
| [T-1370](work-items/T-1370.md) | Check Spring configuration and snapshot storage before launch | Complete | Complete | [Verification](work-items/T-1370.md#verification) |
| [T-1380](work-items/T-1380.md) | Run warm variant changes and migration rehearsals | Complete | Complete | [Verification](work-items/T-1380.md#verification) |
| [T-1390](work-items/T-1390.md) | Use stable process identities on Linux | Complete | Complete | [Verification](work-items/T-1390.md#verification) |
| [T-1400](work-items/T-1400.md) | Kafka observation and scenario drafts | Complete | Implemented | [Verification](work-items/T-1400.md#verification) |
| [T-1410](work-items/T-1410.md) | Manual HTTP scenario recording | Complete | Complete | [Verification](work-items/T-1410.md#verification) |
| [T-1420](work-items/T-1420.md) | Cross-platform recording and replay review | Complete | Complete | [Verification](work-items/T-1420.md#verification) |
| [T-1430](work-items/T-1430.md) | Prevent misleading passes during replay | Complete | Complete | [Verification](work-items/T-1430.md#verification) |
| [T-1440](work-items/T-1440.md) | Detect changed dependency inputs on warm restart | Complete | Complete | [Verification](work-items/T-1440.md#verification) |
| [T-1450](work-items/T-1450.md) | Replay ordered HTTP interactions | Complete | Complete | [Verification](work-items/T-1450.md#verification) |
| [T-1460](work-items/T-1460.md) | Correlate Kafka publication and consumption by business ID | Complete | Complete | [Verification](work-items/T-1460.md#verification) |
| [T-1470](work-items/T-1470.md) | Check region-specific Spring imports and snapshot readiness before launch | Complete | Complete | [Verification](work-items/T-1470.md#verification) |
| [T-1480](work-items/T-1480.md) | Switch a target or group member in a warm session | Complete | Complete | [Verification](work-items/T-1480.md#verification) |
| [T-1490](work-items/T-1490.md) | Report VDC migration keys by source scope | Complete | Complete | [Verification](work-items/T-1490.md#verification) |
| [T-1500](work-items/T-1500.md) | Prepare declared fixtures and check Spring property defaults | Complete | Complete | [Verification](work-items/T-1500.md#verification) |
| [T-1510](work-items/T-1510.md) | Detect broker source edits and resolve exact Spring additional files | Complete | Complete | [Verification](work-items/T-1510.md#verification) |
| [T-1520](work-items/T-1520.md) | Run a local etcd member and recover per-session service data | Complete | Complete | [Verification](work-items/T-1520.md#verification) |
| [T-1530](work-items/T-1530.md) | Reconcile sandbox reads across MCP and CLI | Complete | Complete | [Verification](work-items/T-1530.md#verification) |
| [T-1540](work-items/T-1540.md) | Guard local overrides and verify a gateway with a Redis-backed upstream | Complete | Complete | [Verification](work-items/T-1540.md#verification) |

Completion applies to the scope documented in each row. Drafts define scope and acceptance criteria. Detailed designs follow.

## 2. Work item format

Each `work-items/T-xxx.md` includes:

1. **Design** explains the problem, scope, requirements, options, rationale, and acceptance criteria.
2. **Development** lists changed files, implementation details, and remaining work.
3. **Verification** separates plans from actual commands, environments, results, and limitations.
4. **Resume point** records open issues and the next action.

Keep decisions and evidence under the same T-ID. Link larger supporting documents from the work item when needed.

## 3. Resume development

For a migration rehearsal, use the variant switch, group restart and matrix commands in [T-1380](work-items/T-1380.md). Start with the preflight in [T-1370](work-items/T-1370.md).

Resume with [data job replay](work-items/T-1340.md), [latest verification lookup](work-items/T-1330.md) and [verification evidence](work-items/T-1320.md). Run the live subset and check the [agent workflow](agent-runtime.md) for parallel startup, reuse, snapshots and durable jobs. See [T-850](work-items/T-850.md) for the broader verification roadmap.

Verify the local agent workflow on macOS. Exercise start, restart, cancel, diagnostics, Verifier and RESET in a registered work monorepo. [T-630](work-items/T-630.md) · [Existing agent workflow](work-items/T-380.md)

1. Check `git status --short --branch` and recent commits. Identify the context of any uncommitted changes.
2. Choose a T-ID and read it from design through the resume point. Consult the shared references as needed.
3. Confirm prerequisites and acceptance criteria. Follow the latest user instructions.
4. Install dependencies with `python -m pip install -r requirements.txt`. Run `python -m unittest discover -s tests -v` and any work-specific checks. The Windows baseline passed 113 tests with the Vault URL and Spring JAR and JDK configured.
5. Write decisions, implementation, evidence, and next steps in the work item. Update this index and the project status.
6. Commit, push, and verify the remote. Record the resume point before pausing.

Recheck live containers, IntelliJ, and the locally installed skill. Unit tests run without Podman or IntelliJ.

## 4. Shared references

- [Design](design.md) for shared R-IDs, D-IDs, and architecture.
- [Project status](status.md) for the current implementation, limits, and handoff.
- [Verification history](validation-history.md) for earlier T-000 and T-005 procedures.
- [README](../README.md) for the current workflow.
- [Registration skill](../skills/injector-register-monorepo/SKILL.md) for monorepo onboarding, Spring configuration discovery, and registry maintenance.

## 5. Status and change rules

Track design as draft, in progress, or complete. Track development as not started, in progress, partial, or complete. Track verification as not run, in progress, failed, partial, or complete. Candidate items have an open scope or start date. Record what was actually verified and the limits of each result.

Keep T-IDs stable. Add a work item and an index row together. Record rationale and impact when changing the design. Database seeding, topic initialization, non-HTTP mocks, forced outbound blocking, and support for all languages and IDEs remain open.

English is the default document path. Update the corresponding Korean `*.ko.md` file when changing shared documentation.
