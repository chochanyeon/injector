# Runtime registry maintenance guide

**English** · [한국어](runtime-registry-guide.ko.md)

Use this guide when asked to write or update a reviewed registry. Use the draft protocol and findings first when required inputs remain unknown. Static checks can follow file edits without launching the application.

## 1. Check the current contract

Distinguish the Injector repository from the target source. Inspect Injector's work index, `schemas/registry-v1.schema.json`, and `schemas/registry-v1.1.schema.json`. Use `examples/registry/registry.json`, `examples/spring-config/registry.json`, and `examples/demo/registry.json` for tested examples. Consult `injector_core/registry.py`, `resolution.py`, and `rendering.py` when behavior depends on implementation.

The default path is Injector's Git-ignored `registries/<repo-id>/registry.json`. Store one app or infrastructure node per file under `nodes/` and list relative paths such as `nodes/catalog.json` in `nodeFiles`. Keep the same registry for other worktrees and change `--project`. Each node contains `id`, `kind`, and `variants`. Existing inline nodes may stay or migrate incrementally. IDs must be unique.

Keep targets and variant selections in `profiles`. Put app values in its variants and `profileOverrides.<profile>`. Existing root `profiles.<profile>.overrides.<node>` is applied last. Compare final values and JVM flag order when migrating. Resolve execution paths and Compose files against the source directory.

For registry-only loading, set `projectRoot` to a confirmed checkout using a path relative to the registry file or a host-native absolute path. Set `defaultProfile` when the operator has a routine profile among several. An IntelliJ variant can declare `execution.runConfigPath` relative to its `projectPath` when the repository's IDE configuration location is known.

Use schema 1.1 for Spring YAML or declarative fixtures. Preserve existing IDs, profiles, and user-confirmed values. Record the change reason and evidence in the registry folder's `onboarding/findings.md`.

For required local files, set `execution.fixtureManifest` relative to the declaring registry. Store sample templates beside the manifest and specify destinations relative to the app checkout. Preview paths with `registry-tools scaffold`. `sandbox start` creates only missing files.

For every local Redis cluster, put both <cluster>.ips and <cluster>.variables.json in the reviewed manifest. Start from [the paired example](../../../examples/local-auth/fixtures.json). Confirm address syntax and required JSON keys from the loader. Keep unknown fields open for review. Use a dedicated local variant with localPolicy.envEquals for stage, region, profile and refresh toggles, and loopbackEndpoints for injected URLs and Redis hosts. Trace the effective configuration source for the gateway and upstream independently. Record the review in onboarding/findings.md.

For missing `@Value` keys include dependency modules declaring `@PropertySource` in `springConfig.sources`. Review paths and unverified declarations in the `sandbox check` report's `propertySources` before requesting user inputs. [Agent guide](../../../docs/agent-runtime.md)

Set IntelliJ `projectPath` to the directory opened by the IDE. When IntelliJ opens the full monorepo, use its root and distinguish services by module. Confirm per-app project roots from the actual workflow.

For an existing Gradle Boot registry, copy the reviewed IntelliJ variant to `headless` and use an execution object like `{"type": "process", "workingDirectory": "apps/orders", "gradleBootJar": {"buildRoot": "apps", "task": ":orders:bootJar"}}` in schema 1.1. The build root is relative to the source checkout. The runtime reads the archive produced by the selected task. [CI launch](../../../docs/agent-runtime.md#boot-a-gradle-application-in-ci)

A Compose variant can declare the same `gradleBootJar` in `execution`. Check the service build context and Dockerfile archive input. Injector prepares the original task output with host Gradle before starting the service.

## 2. Trace the app's configuration readers

Locate modules and launch definitions with `rg --files`. Choose injection by the consumer.

| Evidence | Registry placement |
|---|---|
| JVM flags such as `-Xmx`, `-XX`, and `-javaagent` | `vmOptions` argument array |
| `System.getProperty` or a wrapper | Named `vmProperties` |
| `System.getenv` or a required variable | `env` |
| Spring Environment, `@Value`, or `@ConfigurationProperties` | Schema 1.1 `springProperties` or the environment expected by a placeholder |
| Direct YAML or properties parsing | Verify the specific input path |
| Vault client | Verify path and response keys, then model a service-specific mock if requested |

Use the [Spring configuration checklist](spring-configuration-audit.md) for profile, import, launch, and source checks.

## 3. Place Spring settings

This is a settings fragment. Use the runtime schema for the surrounding node.

```json
{
  "vmOptions": ["-Xmx512m"],
  "vmProperties": {
    "spring.profiles.active": "local",
    "company.runtime.mode": "local"
  },
  "springProperties": {
    "server.port": 18090,
    "clients.payment.timeout": 3000,
    "app.labels": ["local", "isolated"],
    "app.password": {"fromEnv": "LOCAL_APP_PASSWORD"}
  }
}
```

- Use property names as top-level Spring keys and preserve JSON scalar, list, and map types. Use dotted keys for leaf overrides.
- Merge defaults, variant, node profile overrides, and root profile overrides in that order. Later values replace whole keys. The applicable Spring Boot version controls binding between source and generated settings.
- Check for environment and VM settings that shadow Spring keys. Injector detects exact VM names and standard environment transformations. It does not evaluate all binding aliases, inherited values, or program arguments.
- Keep JVM property readers in `vmProperties`. For dependency addresses, use schema 1.1 `injections` with `springProperty` and node, endpoint, context, and component.
- Render writes separate YAML and adds `spring.config.additional-location`. Preserve source YAML and investigate any existing additional location. Put `spring.config.*` bootstrap settings and profile selection in JVM properties or environment.
- Use `fromEnv` for secrets. Generated YAML has `${ENV_NAME}`; the app environment supplies the value. Keep real credentials out of registry files, diagnostics, and commits.

YAML rendering currently supports IntelliJ targets. Compose YAML and container path translation remain outside support. Injector rejects secret environment or JVM properties that would be persisted to XML. Record unsupported inputs as findings.

`prepare <app-id> --registry <registry-folder>` prepares dependencies and generates Debug settings when the registry supplies the source and profile. Pass `--project` and `--profile` to select other values. The registration workflow uses static verification. Open the UI with `Start-Injector.vbs`, `Start-Injector.command`, or `serve --open` and select the registry.

Dependencies use process, Compose, or external runners. An IntelliJ dependency needs a process or Compose variant for automatic startup. Compose environment settings are merged, and JVM options are defined in its service command. Process JVM options require `java`. Use a dedicated Compose project name and check host port conflicts. `--mode dummy/real` are profile aliases.

For local state follow the [recovery example](../../../examples/demo/monorepo/README.md#local-state-recovery). Inspect both image Config.Volumes and the actual write paths. Give each data directory its own Compose volume key and omit name, external and container_name. Compare sandbox check with the captured volume list after stopping.

## 4. Update with evidence

1. Confirm the app ID, profile, variant, and existing user-approved settings.
2. Record file and line, consumer, profile, local purpose, and channel in findings. Keep raw secrets out.
3. Register app and infrastructure nodes and endpoints and link them by ID. Reuse shared database or broker IDs.
4. Write confirmed local settings. Keep unknowns as questions without guessed ports, main classes, or null required values.
5. Review the diff and verify existing settings and affected shared dependencies.

## 5. Verify and report

Substitute real paths and IDs. Validate checks structure, plan computes the order, and check resolves declared settings and inspects runner requirements for the selected app. Those three commands leave runtime state and source files untouched. Resolve reads environment references and reports redacted provenance. Render generates files without starting the app.

```text
python <Injector>/injector.py validate --project <target> --registry <registry-folder>
python <Injector>/injector.py plan <app-id> --project <target> --registry <registry-folder> --profile <profile>
python <Injector>/injector.py check <app-id> --project <target> --registry <registry-folder> --profile <profile>
python <Injector>/injector.py resolve --project <target> --registry <registry-folder> --profile <profile> --node <node>
python <Injector>/injector.py render --project <target> --registry <registry-folder> --profile <profile> --node <node>
```

With external storage, outputs go under `.local/injector/<worktree-id>/` in the registry directory. Import the generated configuration into IntelliJ for Debug. Regeneration replaces generated files.

Report changed apps and profiles, performed checks, unknown inputs, unsupported readers, and whether the app was started. Use real source evidence from the project provided.

`validate` and `plan` can pass even when a required `fromEnv` variable is unavailable. If `resolve` reports a missing reference without naming it, inspect the selected node's effective settings and list the applicable reference names and source locations. Where authorized, check presence in the intended launch environment without printing values. The current shell and the IntelliJ launch may have different environments. Ask who supplies any remaining variable and record the blocked scope.
