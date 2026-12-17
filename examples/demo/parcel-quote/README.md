# Parcel quote dogfood project

**English** · [한국어](README.ko.md) · [Injector](../../../README.md)

The Gradle build maps `:gateway` to `apps/gateway` and `:pricing` to `libs/pricing`. The Spring Boot gateway requests a synthetic token from one managed Python process and uses it to obtain a rate from another. Injector passes the token endpoint through the environment, the carrier endpoint through generated Spring YAML, and the region through a JVM property. All three workloads bind to loopback.

## Run the whole demo

Activate the [Python environment](../../../README.md#quick-start). You'll need Git, JDK 17+ and free TCP ports 19841–19843. Run all commands from the Injector repository root. The first run downloads Gradle and its dependencies. [Spring Boot system requirements](https://docs.spring.io/spring-boot/4.0/system-requirements.html)

```sh
python examples/demo/parcel-quote/seed.py --verify
```

Each run creates a fresh checkout under `.local/parcel-dogfood/`. Progress goes to stderr and the successful JSON result goes to stdout. Look for `httpVerdict` of `PASS`, an observed `baseCents` of 1200 and `totalCents` of 1400. A `cleanup` value of `reset` means the three processes have been cleaned up. The fix should have `verdict` of `supported` and `currentness` of `current`. Inspect the source at `project`, the HTTP record at `observation` and JUnit evidence at `evidencePath`. **If this succeeds, you can skip the manual steps below.**

### Troubleshooting

- When `JAVA_HOME` is unset, `--verify` uses the home reported by Java on PATH for this invocation. If the wrong JDK is selected or you see `missing_execution_input`, set the variable as shown below. Adjust the Windows path to match your installation.
- For `port_in_use`, identify the owner of the reported port. If a previous run was forcibly interrupted, use its printed session ID with the status and cleanup commands below.
- If startup fails, read the build and application logs with `python injector.py sandbox logs --session SESSION_ID --node gateway`. An `INCONCLUSIVE` result means the evidence is insufficient.

```sh
# macOS
export JAVA_HOME="$(/usr/libexec/java_home -v 17)"
```

```powershell
# Windows PowerShell
$env:JAVA_HOME = 'C:\Program Files\Java\jdk-25.0.3'
```

## Create a disposable baseline and candidate

The remaining sections walk through the demo manually. First set `JAVA_HOME` as shown above. The manual verification policy requires this input. Run the seed command once. If you already created the checkout, skip this command and use the original `base`. If you choose a new directory, update every path below.

```text
python examples/demo/parcel-quote/seed.py --output .local/parcel-demo
```

The script converts the reviewed registration and creates a small Git checkout. The baseline commit omits the handling fee at exactly three packages. The working tree restores the fixed expression and serves as the candidate. The script prints the project path, baseline commit, registry, policy, and scenario.

## Boot and observe the candidate

```text
python injector.py sandbox check --project .local/parcel-demo --registry .local/parcel-demo/registry.json --target gateway --variant gateway=headless --scenario .local/parcel-demo/quote-scenario.json --spring-source apps/gateway/src/main
python injector.py sandbox start --project .local/parcel-demo --registry .local/parcel-demo/registry.json --target gateway --variant gateway=headless --scenario .local/parcel-demo/quote-scenario.json
```

Check `springValues` for the token URL, carrier URL and region. A `ready` response from `check` covers preflight only. Replace `SESSION_ID` with the `sessionId` from `start`. Repeat the status command while the state is `queued` or `starting`. Wait for `ready` before sending a request. The gateway builds `:gateway:bootJar` and launches the archive under `build/distribution`.

```text
python injector.py sandbox status --session SESSION_ID --wait-ms 10000
```

```text
python injector.py sandbox verify --session SESSION_ID
python injector.py sandbox verifications --session SESSION_ID --run HTTP_RUN_ID --wait-ms 10000
```

Use the `runId` from `sandbox verify` for `HTTP_RUN_ID`. While the result is `queued` or `running`, repeat only the lookup. Expect `complete` and `PASS`. The scenario checks the carrier call and the gateway's HTTP 200, total of 1,400 cents and configured region. A separate request to `/quote?zone=regional&packages=0` returns HTTP 400. Reset the session after inspecting the result, even if the check failed.

```text
python injector.py sandbox reset --session SESSION_ID --confirm
```

## Prove the fix

Use the seed command's `base` for `BASE_SHA`. If you haven't added commits, recover it with `git -C .local/parcel-demo rev-parse HEAD`. Replace `CHANGE_RUN_ID` with the `runId` from the preceding `verify-change run`.

```text
python injector.py verify-change run --project .local/parcel-demo --policy .local/parcel-demo/change-policy.json --base BASE_SHA --claim-id handling-threshold
python injector.py verify-change gate CHANGE_RUN_ID --project .local/parcel-demo --policy .local/parcel-demo/change-policy.json --base BASE_SHA --claim-id handling-threshold
```

Verifier runs the named JUnit case twice on each side. The reviewed assertion fails at 1,200 cents on the baseline and passes at 1,400 cents on the candidate. The command reports `evidencePath` for the XML and build logs. For ordinary iteration on pricing, run the focused `:pricing:test` task. [Dogfood findings](../../../docs/work-items/T-1040.md)
