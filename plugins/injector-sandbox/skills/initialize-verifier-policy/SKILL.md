---
name: initialize-verifier-policy
description: Draft or review a Verifier change policy when onboarding a Gradle checkout or when a project has no approved verification policy.
---

# Initialize a change verification policy

1. From the Injector checkout, run `python injector.py verify-change init --project PROJECT`. If more than one Gradle build is returned, use `--build-root DIRECTORY` to select the build relevant to the task. Read `testSources` and `review`.
2. Compare the draft against reviewed Gradle settings, included modules, source sets, and CI test tasks. Check custom XML paths and give each required module its own report pattern. Inspect existing PIT tasks and runtime fixtures when the task needs those checks.
3. Use source and project configuration evidence to propose `modules` and `dependsOn` only where the relationship is confirmed. Bind a claim only when its required tests or scenarios actually assert that behavior.
4. Save the reviewed `draftPolicy` under the project's approved policy path. Run `verify-change plan --project PROJECT --policy POLICY` with a comparison baseline when needed. Run the policy and inspect its reports for the intended modules.
