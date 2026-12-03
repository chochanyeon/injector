---
name: java-upgrade-review
description: Review Gradle dependency, plugin, BOM, or JVM framework upgrades using official release evidence and repository sources. Use for read-only Gradle upgrade planning, version provenance, or source-impact review.
---

# Review a Gradle upgrade

**English** · [한국어](SKILL.ko.md)

Return prioritized review items tied to upstream changes and repository locations. Read the target checkout and approved artifacts. Keep the review read-only. Use Git, text search and the evidence helper. Leave Gradle execution, recipes, services, tests, and package changes outside this workflow.

1. **Find the owning Gradle build and consumers.** Identify the coordinate or plugin ID, baseline and candidate, build roots, and consuming projects. Read `settings.gradle(.kts)` for project directories and composite builds. Use the `gradle` helper for each owning build. Trace aliases, bundles, included convention builds, plugin management, BOMs, constraints and selection rules. Check the wrapper, Gradle process JVM and project Java toolchain independently. [Gradle review guide](references/evidence.md#trace-gradle-version-provenance)
2. **Label each version by evidence and configuration.** Record requested versions and rich constraints as written. Distinguish a recorded lock from a selected version in an existing Gradle report. Record the source revision or provenance, project path, configuration and reason when available. Review separate classpaths for plugins and annotation processors. If evidence is missing, name the specific project, configuration and artifact needed.
3. **Follow publisher evidence across the upgrade.** Use provided update PRs to find official releases, migration guides and compatibility requirements. Review applicable release lines and patches, including publication dates when branches overlap. For a BOM, prioritize managed changes used by the scoped projects. Keep private sources and coordinates local.
4. **Connect upstream changes to the checkout.** Look for affected APIs, configuration, defaults, Gradle and plugin compatibility, and build-time or runtime contracts. Use the [tool evidence guide](references/evidence.md#tool-outputs-to-reuse). Inspect context for literal matches and verify affected consumer projects. Classify a confirmed source usage, a possible impact, and an evidence-backed exclusion independently.
5. **Produce the review.** Lead with actionable changes and include the owning project and configuration when relevant, source anchor, publisher or tool evidence, and next check. Use the [report contract](references/evidence.md#report-contract) and validate saved JSON. Record unavailable evidence without issuing a runtime verdict.

Run the helper with Git and Python. Catalog parsing uses Python 3.11+ and `tomllib`. For a custom or renamed catalog, pass `--catalog tools=gradle/tools.toml`. Use `--plugin-id` in place of `--coordinate` to review a plugin. Repeat `--scope` for consumers and convention logic. For non-Git source, inspect files directly and use `check` on the resulting report.

```text
python scripts/review_evidence.py gradle --root /path/to/repo --build . --scope app --scope build-logic --coordinate com.fasterxml.jackson.core:jackson-databind
python scripts/review_evidence.py check --root /path/to/repo /path/to/review.json
```
