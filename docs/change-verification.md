# Verify code changes

**English** · [한국어](change-verification.ko.md)

## When to use Verifier

Start routine changes with the project's targeted tests. Use Verifier when the user requests it, repository policy requires it, or the task needs additional evidence such as a baseline/candidate comparison or a registered multi-service reproduction. Run full-policy or expensive checks such as PIT when requested or required. Team policy for required checks belongs in CI.

Install the [Injector plugin](devin.md) and enable its `verify-code-changes` skill. For other agents, add the same selection criteria to the target repository's `AGENTS.md`. When an agent uses Verifier, ask it to report the relevant claim or check results, missing evidence and the run ID.

Create a reviewed verification policy for the target checkout. Start with the [Gradle example](../verifier/change-policy.example.json). Use the target's wrapper, test tasks, and existing PIT configuration with XML output. Bind the MCP entry to an approved checkout and policy. The project should use reviewed source, commands, and fixtures. Tests run with the executing account's permissions.

```sh
python3 /path/to/injector/scripts/devin_setup.py --change-only
python3 /path/to/injector/scripts/devin_setup.py --change-only --check --project /path/to/project --change-policy /path/to/policy.json
python3 /path/to/injector/scripts/devin_setup.py --change-only --mcp-config --project /path/to/project --change-policy /path/to/policy.json
```

Run `verify-change doctor --project PROJECT --policy POLICY` or call `change_doctor(project)` to discover checks and claims before choosing a baseline. The setup check above includes this result in `changeDiagnostics`. It inspects the Git checkout, unresolved index conflicts, policy, platform commands and scenario files without launching a build. A ready result covers only these prerequisites. Verify task names, actual runtime dependencies and test results through the planned run.

Use the generated STDIO entry on the machine running the agent. If an Injector sandbox MCP already serves that checkout, pass `--change-policy` with its normal setup flags to add `change_*` tools to the same server. On Windows, when the MCP client owns a Job Object, start `injector.py sandbox broker start` once from the session shell before connecting. Refresh a running broker after updating Injector. If using `INJECTOR_VERIFIER_DATA`, set the same value for the broker, CLI, and MCP.

In Codex CLI, register the entry with `codex mcp add verifier -- <command> <args...>`, substituting the generated absolute executable and argument list. Put the skill in the agent's skill directory or use the repository instruction above. [Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli#configure-with-the-cli)

## Policy

For a Gradle monorepo, start with `python injector.py verify-change init --project SERVICE_DIRECTORY`. The command prefers a wrapper in the service directory, then wrappers below it, then the nearest enclosing build. If several builds match, `buildRootCount` gives the total and `buildRoots` shows up to eight choices. Pass a checkout-relative path with `--build-root` to select a build. Inside an enclosing build, the draft covers one service's reports and proposes a qualified Gradle task from a conventional literal settings declaration. For custom mappings, confirm the task and pass it with `--task`, for example `--task :orders:test`. To draft a whole build, select the checkout or build directory. The result's `project` is the Git root for `doctor`, `run` and MCP. Review the source sets, test tasks and XML paths before saving the draft. The plugin's `initialize-verifier-policy` skill guides the review and helps add PIT, service scenarios and explicit dependencies.

Each check sets a unique `id` and a `kind`. For command-based checks, declare platform argument arrays under `command.posix` and `command.windows`, checkout-relative XML report patterns under `reports`, and an optional `timeoutSeconds`. Use a clean report location. For repeated Gradle tests, disable cached outcomes and force re-execution.

`init` reports `gradleRuntime` with the conventional wrapper distribution version and the launcher Java selected by `JAVA_HOME` or PATH. It reads the wrapper properties and probes Java directly. Compare those versions against the project's supported toolchain before running the draft. If the check requires a pinned JDK, set `JAVA_HOME` in the shell or broker that starts the worker and add it to the check's `environmentInputs` alongside other required inputs. [Gradle Java compatibility](https://docs.gradle.org/current/userguide/compatibility.html#java_runtime)

The worker fingerprints its Python runtime and inherited environment for each check, excluding shell bookkeeping variables. A check can set `environmentInputs` to a nonempty list of the relevant variable names. Named inputs must be present. Include any environment identifiers for externally provisioned JDKs, services or configuration versions that affect the result. Reports store keyed digests and keep the comparison key in the run directory. Review commands separately for what they print to the logs.

`plan` and `change_plan` return `missing_execution_input` issues for the selected checks and keep the state `planned`. `doctor` checks the policy and the worker blocks if its execution environment still lacks a required variable. Windows MCP planning uses the broker's environment when it is running.

Start a large checkout with one reviewed module task selected by `change_run(checks=[...])` or `verify-change run --check CHECK_ID`. Read `change_evidence` or the full CLI `status` for `candidateSnapshotSeconds` and each check's `timing` fields `checkoutCount`, `checkoutSeconds` and `elapsedSeconds`. Checks without a sparse scope materialize a full Git tree on each attempt. Use the timings to set the per-attempt Gradle timeout and estimate a broader run. For checks that support `repeat`, inspect the outcomes of each repetition before using the result in a completion gate.

For a large monorepo, a reviewed check can declare `"sparseCheckout": ["services/wing", "libs/shared", "gradle", "build-logic"]`. Git cone mode also includes files directly in the root and ancestor directories. Include the Gradle wrapper, shared modules, included builds, and project directories expected by the settings file. `paths` and `modules` control check selection. `sparseCheckout` controls which inputs are materialized.

Sparse verification requires Git 2.35 or newer. `doctor`, planning and execution check the Git selected by PATH. If `sparse_git_unsupported` appears, put a supported Git first in the execution shell's PATH or refresh the Windows broker from that environment. Snapshots check cone mode and tracked root files before applying candidate edits. Re-run sparse evidence produced before this check was introduced before using it for approval. [Git 2.35 release notes](https://github.com/git/git/blob/v2.35.0/Documentation/RelNotes/2.35.0.txt#L70-L71)

Both revisions use the same scope. Git links outside the cone are omitted automatically. Git links in the cone require the existing `excludeGitlinks` review. Declared test files, OpenAPI documents and resolvable launch files outside the scope block planning. Full reports show `checkoutMode` as `full`, `sparse`, or `mixed`. Each sparse result records its directories and `outsideSparseCheckout`, including a count and up to 50 changed paths excluded from the comparison. The full candidate fingerprint still covers changes outside the cone. `checkoutCoverage` reports changed files included by any selected checkout and files excluded by all selected checkouts. Compact status shows per-check omissions and a scope warning. The policy or claim gate reports its selected scope. Review excluded paths and run additional relevant checks. This describes materialized paths.

Sparse checkout reduces file writes in the isolated worktree. It uses the source repository’s local Git objects. The reviewed scope must cover the build dependencies. Refresh the Windows broker after updating its MCP entry. [T-970](work-items/T-970.md)

If `plan` or `doctor` reports `unreviewed_gitlink`, inspect its `path` and confirm the check does not read that submodule or stray Git link. Add the exact checkout-relative path to the affected check in the reviewed policy, for example `"excludeGitlinks": ["apps/mobile/.dart-tools/flutter"]`. Verifier omits that Git link from isolated checkouts and lists the paths by check and commit in `omittedGitlinks`. Ordinary files remain in scope. Required submodule contents are unsupported and staged Git link changes block admission. After updating Injector on Windows, refresh the broker before running an MCP check. [T-960](work-items/T-960.md)

For registry-based checks, use the Git root as `--project` and express each local process `workingDirectory` relative to it. A registry stored under `examples/demo/inventory-race` still uses the selected checkout to resolve its process paths. If the script lives under that directory, set `workingDirectory` to `examples/demo/inventory-race` in the registry used by the policy. Plan and doctor check the selected process paths and direct Python entry files. A tracked or unignored file can enter the snapshot. Execution preflight uses the actual isolated checkout. [T-960](work-items/T-960.md)

Set the policy's top-level `runTimeoutSeconds` to budget the whole run from candidate snapshot onward. The default is 3600 seconds and the supported range is 1 to 86400. When it expires, Verifier interrupts managed commands, schedules no further checks, retains collected evidence and reports `reasonCode: run_timeout`. An active service operation can finish its cleanup after the deadline.

Each report pattern must match fresh XML containing at least one executed JUnit test or PIT mutation. A pattern with only skipped tests or empty reports makes the check inconclusive. Overlapping patterns count each file once. Declare a separate pattern for each required module. A wildcard shared by several modules can match while one module is missing.

Regression fixtures must record the assertion type and message in the JUnit `failure` element. The expected message is matched against the `message` attribute.

For a policy using `Class#method`, the Gradle JUnit XML spelling `Class#method()` also matches. Verifier requires exactly one matching case and retains the report spelling in `reportedTest` when it differs. Parameterized or display names can be selected by their exact XML spelling.

| Kind | Evidence |
| --- | --- |
| `test` | JUnit XML. JUnit retry failure markers and mixed results across repeated runs show instability. |
| `test-preservation` | Run the same command once in each fresh checkout. Every passing baseline JUnit case must pass on the candidate. New cases are allowed. |
| `regression` | Copy the declared `testFiles` to the baseline. Run the named `Class#method` on each side twice by default, with `repeat` configurable from 2 to 10. The baseline must consistently report an assertion failure whose XML `message` contains `failureContains`, and the candidate must consistently pass. |
| `mutation` | PIT `mutations.xml` reports surviving and uncovered mutations as gaps. Execution errors and timeouts leave the check inconclusive. Configure scope in the project's PIT task. |
| `mutation-preservation` | Run PIT on the same candidate code with reviewed baseline tests and candidate tests. A previously killed mutant that survives or loses coverage fails the check. |
| `architecture` | Run reviewed ArchUnit JUnit rules using a copy of an external violation store. Detect new dependencies or cycles and report the number of old violations removed from the copy. |
| `resilience` | JUnit XML and the byte counters for the affected Toxiproxy link. Configure `fault` with `controlPort`, `proxy`, `type` (`latency` or `timeout`), `milliseconds`, and optional `stream`. Launch the dedicated loopback test proxy with `-proxy-metrics` and route the app's dependency traffic through it. The runner removes the named fault after the command. [Toxiproxy metrics](https://github.com/Shopify/toxiproxy/blob/v2.12.0/METRICS.md) |
| `scenario` | Existing paired Verifier suite. Set `suite` and `registry` to reviewed policy-relative or absolute files. Use a registry that supports a checkout override and the existing Podman prerequisites. The active checkout finishes cleanup before cancellation takes effect. |
| `service-compatibility` | Validate and compare provider OpenAPI documents with oasdiff. Run one reviewed HTTP scenario with all four baseline and candidate consumer/provider combinations. |
| `counterexample` | Run a reviewed property. Archive its bounded counterexample and replay it against both revisions when the property finds a matching assertion failure. [T-900](work-items/T-900.md) |
| `migration` | Upgrade populated data on a disposable PostgreSQL volume, compare versioned summaries and run old and new clients on the upgraded database. [T-910](work-items/T-910.md) |
| `concurrency` | Race reviewed inventory requests and verify successful orders, stock and unique event counts. [T-920](work-items/T-920.md) |

To enable preservation for a stable suite, set its reviewed `kind` to `test-preservation`, keep the command and report patterns, and omit `repeat`. Pass the task's `--base` (MCP `base`) to the run and gate. Budget for two builds with a separate timeout per build. A failing or unusable baseline is inconclusive. The comparison counts passing instances by checkout-relative report directory, class and test name. Check `lostCount` and up to 50 `lostTests` entries. Review renames, moved reports and dynamic names as possible losses. The check cannot detect a removed assertion under the same name. [T-860](work-items/T-860.md)

For `mutation-preservation`, list the exact reviewed test and test support paths under `testFiles`. Include added and removed files that affect the selected tests. Put the files that define PIT targets, mutators, build inputs and test filters under `scopeFiles`. Both builds use the candidate snapshot. Verifier restores the listed test files from `--base` on the baseline side and checks that the scope files match the base. Review the scope files and their dependencies before relying on the comparison. For planned scope or behavior changes that make the comparison unusable, use a separately reviewed baseline or require a focused regression check. [T-865](work-items/T-865.md)

Use stable PIT report directories and a fresh command such as `gradlew test pitest --no-build-cache --rerun-tasks` with PIT history disabled. The check runs twice per side by default with a separate timeout for each execution. Set `repeat` from 2 to 10. A pass requires matching nonempty mutant inventories, stable results and at least one kill by the reviewed tests. Existing survivors can remain. Check `lostCount` and `lostMutants` for regressions and `missingCount` and `addedCount` when scopes differ.

For `architecture`, point `violationStore` to a reviewed ArchUnit text store outside the candidate Git checkout. An absolute path or a path relative to the policy is accepted. Include `stored.rules` and its rule files in one directory. Configure the command to run the reviewed JUnit tests wrapping their rules in `FreezingArchRule`. Use a fresh JUnit report pattern for the dedicated test class. Verifier passes the copied store path as `VERIFIER_ARCHUNIT_STORE` and checks that its rule index and file inventory stay fixed and that ArchUnit only removes previously reviewed violations. A missing store blocks the run. A change to the reviewed store makes prior results inapplicable. [ArchUnit guide](https://www.archunit.org/userguide/html/000_Index.html#_freezing_arch_rules)

For Gradle, forward the store path to the JVM that runs the dedicated tests. The example also supports initial recording from a reviewed checkout via `-ParchunitRecordStore=ABSOLUTE_PATH`. Create the external directory before recording and force fresh execution with `--no-build-cache --rerun-tasks`.

```groovy
test {
    useJUnitPlatform()
    doFirst {
        def copy = System.getenv('VERIFIER_ARCHUNIT_STORE')
        def store = copy ?: providers.gradleProperty('archunitRecordStore').orNull
        if (!store) throw new GradleException('Provide an ArchUnit violation store')
        systemProperty 'archunit.freeze.store.default.path', store
        systemProperty 'archunit.freeze.store.default.allowStoreCreation', copy ? 'false' : 'true'
        systemProperty 'archunit.freeze.store.default.allowStoreUpdate', 'true'
        systemProperty 'archunit.freeze.refreeze', 'false'
    }
}
```

Read `architectureFailures` for rule messages and class pairs. `resolvedViolations` counts removals from the store copy. Compare `reviewed-store` and `evaluated-store` beside the JUnit XML in the check's evidence directory before approving an updated store. [T-870](work-items/T-870.md)

For `service-compatibility`, put `oasdiff` on `PATH` and pass the reviewed `--base` to the run and gate. Version 1.43.0 was verified. Set `registry` and the version 1 HTTP `scenario` relative to the policy or use absolute paths. Choose `profile` and the direct `consumer` of the scenario's provider. Set `openapi` to a checkout-relative JSON or YAML document available in both revisions. Set `expect.status` to the successful consumer response status. `expect.fields` optionally lists expected values for pointers declared in the scenario's `targetFields`.

Planning reports `serviceEdges` with upstream consumers of the provider. Each check exercises its selected edge. Both endpoints use local process variants under the same reviewed registry. The provider runs from its selected checkout and the other nodes use the consumer checkout. For each pairing, Verifier requires a complete observation, successful provider responses, and the expected consumer response. Missing schemas or unavailable pairings prevent approval. The report binds the pairings to revisions and the candidate fingerprint, and saves the OpenAPI validation, comparison and HTTP evidence. Add existing Pact verification as a required `test` check in the same claim when the project has Pact contracts. [T-880](work-items/T-880.md)

An optional policy `claims` array declares behaviors with an `id`, `description`, and `requiredChecks` list. Use `--claim-id` in CLI or `claim_id` in MCP to run the required checks for one behavior. When a run selects only some of those checks, the claim remains inconclusive until all required evidence is available. A text-only `--claim` is recorded as unmapped. The report also shows `policyVerdict` and `missingPolicyChecks` for the whole policy.

To scope checks, declare a policy `modules` object. For example, `"orders": {"path": "services/orders", "dependsOn": ["shared"]}` defines a consumer of the configured `shared` module. Checks can list `modules` or checkout-relative `paths`. Each path matches a file or an entire directory. A check without either field applies globally.

The plan reports changed paths and why each check was recommended. Use `--affected --base BASE_COMMIT` in CLI or `affected=true` with `base` in MCP for a focused run. The selector considers committed and working-tree edits, including deletions, and follows the reviewed dependencies from a changed module to its consumers. Global and selected-claim requirements remain included. When selection falls back to the full policy, `warnings` contains `affected_fallback_full_policy` with a `reasonCode` such as `baseline_unavailable` or `unmapped_paths`. Review `checks` before starting. Supply the task's baseline or select explicit checks when appropriate.

## Local and CI

```sh
python3 /path/to/injector/injector.py verify-change run --project /path/to/project --policy /path/to/policy.json --base BASE_COMMIT
```

Replace `BASE_COMMIT` with the task baseline or the PR merge base. When omitted, comparison checks use the merge base with the configured upstream. Use `plan` to see selected checks, or repeat `--check CHECK_ID` for focused execution. CI can use the same command and upload the run directory listed in `evidencePath`. Use a reviewed policy version for the merge check.

If planning reports `comparison_base_required`, pass the task's baseline explicitly. For a clean checkout that already matches its tracking branch, use an earlier commit. At handoff, use `change_evidence` or CLI `status` to check applicability. A different HEAD, working tree, policy, recorded scenario configuration or execution fingerprint leaves the current verdict inconclusive. Full and compact status retain the historical result in `recordedVerdict` and the corresponding `recordedChecksVerdict`, `recordedPolicyVerdict` and `recordedClaimVerdict` fields when available. Runs before evidence version 9 require a fresh run for approval. Scenario configuration includes the suite, its cases and registries, and registered node files. Imported projects inside the selected source checkout use the matching directory in each disposable snapshot. The plan and selected check evidence record source project paths relative to the checkout. Suite evidence records the resolved source projects for both revisions. Imports outside this source tree block verification until their repository has a separate verification scope. Run again after external infrastructure changes unless their identity is already tracked by a declared input.

After a disconnect, call `change_list(project=...)` or run the command below to recover a lost ID. The list matches both checkout and policy paths, orders reports by modification time, and skips unreadable records. The default limit is 10. Increase it up to 50 when `hasMore` is true. Match the baseline, checks and claim to the task. Use `change_status` for live state because `recordedState` reflects the last saved report.

```sh
python3 /path/to/injector/injector.py verify-change list --project /path/to/project --policy /path/to/policy.json --limit 10
```

The first list or prune operation indexes existing records. Later queries use the selected checkout and policy index. Run `verify-change prune --project PROJECT --policy POLICY --older-than-days 30` to preview old terminal runs. Add `--confirm` to remove their evidence directories after reviewing the IDs. Queued and running records are excluded. Choose the retention age for the project.

On Windows, if the broker and MCP disagree on storage, set the same absolute `INJECTOR_VERIFIER_DATA` in both environments and run `python injector.py sandbox broker refresh` from the configured shell. Refresh an older broker after upgrading.

Before completion, pass the saved run ID to `change_gate` or run the following in the same checkout. The default gate requires current evidence for the entire policy. Use `--claim-id` or MCP `claim_id` only when checking a single behavior. Pass `--base` or MCP `base` to require the task's original comparison commit. A missing or different recorded baseline returns `needs_attention`. CI can use the command's exit code and retain the original run as evidence.

```sh
python3 /path/to/injector/injector.py verify-change gate RUN_ID --project /path/to/project --policy /path/to/policy.json --base BASE_COMMIT
```

The gate checks the run ID, ordered results, attempts supporting successful checks, suite cases, required claims and the policy summary. A damaged or inconsistent record returns `blocked`. Preserve the report for diagnosis and run again. These checks assume trusted local storage and do not authenticate the origin of the evidence.

Poll with MCP `change_status(compact=true)` or CLI `status --compact` to see `activeCheck`, completed counts, failure diagnostics in `checkResults`, and up to ten run issues with their total count. Use `change_evidence(run_id, check_id=...)` or CLI `status RUN_ID --check-id CHECK_ID` for one check’s evidence. The reply includes the run verdict, currentness and selected result. A selected check without a completed result has `result: null`. Check currentness before relying on recorded evidence.

The CLI's optional `--save-inputs` keeps a ZIP of the uncommitted candidate files. For a local reproduction, check out the recorded `head`, extract the files and apply `candidateInputs.deleted`. Keep this source archive local unless it is approved for sharing.

For debugging, opt in with `verify-change run --keep-failed-checkouts` or `change_run(keep_failed_checkouts=true)`. Each unsuccessful check lists its existing workspace paths and revisions in `retainedCheckouts`, relative to the run's `evidencePath`. The directories stay at their original paths with any build output left by the workload. A paired or repeated check can retain several full checkouts. Select a specific check to limit disk use, and keep these workspaces local. Ordinary runs, successful checks and cancelled checks clean their current workspaces. Use `prune` to remove old retained evidence.

Use `verify-change reduce` with a reviewed regression check to reduce an existing assertion failure to a file subset or first bad commit. The reduction archive includes the selected test files so the same assertion can be replayed. [T-930](work-items/T-930.md)

The runner snapshots tracked changes and unignored new files into disposable checkouts. Resolve index conflicts first. Modified symlinks are unsupported. Reports identify the source commit, candidate fingerprint, policy hash, selected checks, observations, and logs. By default, these files live under the Injector checkout's `.local/cv/`. The CLI exits with 0 for supported evidence, 1 for incomplete or unsuccessful verification, or 2 for a setup or planning error. For a full CI gate, omit `--check`, `--claim-id` and `--affected`.
