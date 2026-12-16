# Parcel quote dogfood project

**English** · [한국어](README.ko.md) · [Injector](../../../README.md)

The Gradle build maps `:gateway` to `apps/gateway` and `:pricing` to `libs/pricing`. The Spring Boot gateway requests a synthetic token from one managed Python process and uses it to obtain a rate from another. Injector passes the token endpoint through the environment, the carrier endpoint through generated Spring YAML, and the region through a JVM property. All three workloads bind to loopback.

Use Injector's Python environment, Git, and a JDK. Set `JAVA_HOME`, which the Verifier policy records as an execution input. The Gradle wrapper downloads the distribution and dependencies on the first run. [Spring Boot system requirements](https://docs.spring.io/spring-boot/4.0/system-requirements.html)

## Create a disposable baseline and candidate

From the Injector checkout, choose a new directory for each run.

```text
python examples/demo/parcel-quote/seed.py --output .local/parcel-demo
```

The script converts the reviewed registration and creates a small Git checkout. The baseline commit omits the handling fee at exactly three packages. The working tree restores the fixed expression and serves as the candidate. The script prints the project path, baseline commit, registry, policy, and scenario.

## Boot and observe the candidate

```text
python injector.py sandbox check --project .local/parcel-demo --registry .local/parcel-demo/registry.json --target gateway --variant gateway=headless --scenario .local/parcel-demo/quote-scenario.json --spring-source apps/gateway/src/main
python injector.py sandbox start --project .local/parcel-demo --registry .local/parcel-demo/registry.json --target gateway --variant gateway=headless --scenario .local/parcel-demo/quote-scenario.json
```

Check the `springValues` entries for the token URL, carrier URL and region. The three nodes use TCP ports 19841–19843. Start reports a session ID. Use that ID with `sandbox status --wait-ms 10000` until the session reaches `ready`. The `gateway` node builds `:gateway:bootJar` and starts the archive in the custom `build/distribution` location.

```text
python injector.py sandbox verify --session SESSION_ID
python injector.py sandbox verifications --session SESSION_ID --run RUN_ID --wait-ms 10000
python injector.py sandbox reset --session SESSION_ID --confirm
```

Take the run ID from `sandbox verify`. The scenario checks that the gateway returns HTTP 200, a total of 1,400 cents, and the configured region. The recording includes the observed carrier rate of 1,200 cents. A request to `/quote?zone=regional&packages=0` returns HTTP 400. Use RESET after the checks to release the three ports.

## Prove the fix

Use the `base` SHA printed by the seed command.

```text
python injector.py verify-change run --project .local/parcel-demo --policy .local/parcel-demo/change-policy.json --base BASE_SHA --claim-id handling-threshold
python injector.py verify-change gate RUN_ID --project .local/parcel-demo --policy .local/parcel-demo/change-policy.json --base BASE_SHA --claim-id handling-threshold
```

Verifier runs the named JUnit case twice on each side. The reviewed assertion fails at 1,200 cents on the baseline and passes at 1,400 cents on the candidate. The command reports `evidencePath` for the XML and build logs. For ordinary iteration on pricing, run the focused `:pricing:test` task. [Dogfood findings](../../../docs/work-items/T-1040.md)
