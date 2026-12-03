"""Locate source evidence or check a read-only Java upgrade review report."""

import argparse
import json
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys


SOURCE_SUFFIXES = {".java", ".kt", ".kts", ".groovy", ".scala", ".gradle", ".toml",
                   ".xml", ".yml", ".yaml", ".json", ".properties", ".lockfile", ".config"}


def project_path(root, name):
    if not isinstance(name, str) or not name or "\\" in name:
        raise ValueError(f"expected a repository-relative POSIX path: {name!r}")
    path = Path(name)
    if path.is_absolute() or PureWindowsPath(name).drive or ".." in path.parts:
        raise ValueError(f"expected a repository-relative POSIX path: {name!r}")
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"path points outside the repository: {name!r}")
    return resolved


def scoped_files(root, scopes):
    for scope in scopes:
        if not project_path(root, scope).exists():
            raise ValueError(f"scope does not exist: {scope}")
    git = subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "--literal-pathspecs",
         "-C", str(root), "ls-files", "-z", "--cached",
         "--others", "--exclude-standard", "--", *scopes],
        check=True, capture_output=True,
    )
    return sorted(set(git.stdout.decode("utf-8").split("\0")) - {""})


def locate(root, scopes, files, terms, limit):
    if limit < 1 or any(not term.strip() or "\n" in term or "\r" in term for term in terms):
        raise ValueError("provide nonempty, single-line literals and a positive limit")
    records = {term: {"literal": term, "count": 0, "locations": []} for term in terms}
    skipped = []
    scanned = 0
    filtered = 0
    for name in files:
        if Path(name).suffix not in SOURCE_SUFFIXES:
            filtered += 1
            continue
        try:
            lines = project_path(root, name).read_text(encoding="utf-8-sig").splitlines()
        except (OSError, ValueError) as error:
            skipped.append({"path": name, "reason": type(error).__name__})
            continue
        scanned += 1
        for number, line in enumerate(lines, 1):
            for term, record in records.items():
                if term in line:
                    record["count"] += 1
                    if len(record["locations"]) < limit:
                        record["locations"].append({"path": name, "line": number, "literal": term})
    return {"scopes": scopes, "filesScanned": scanned, "filesFiltered": filtered, "skipped": skipped,
            "matches": [{**record, "truncated": record["count"] > limit}
                        for record in records.values()]}


def catalog_matches(data, catalog, coordinate, plugin_id):
    section = "plugins" if plugin_id else "libraries"
    matches = []
    entries = data.get(section, {})
    versions = data.get("versions", {})
    bundles = data.get("bundles", {})
    if not all(isinstance(table, dict) for table in (entries, versions, bundles)):
        raise ValueError(f"invalid version catalog section in {catalog}")
    for alias, entry in entries.items():
        if isinstance(entry, str):
            identifier, _, version = entry.rpartition(":")
            if not plugin_id and entry.count(":") == 1:
                identifier, version = entry, None
        elif isinstance(entry, dict):
            if plugin_id:
                identifier = entry.get("id")
            elif "module" in entry:
                identifier = entry["module"]
            else:
                identifier = f"{entry.get('group')}:{entry.get('name')}"
            version = entry.get("version")
        else:
            raise ValueError(f"invalid version catalog alias {alias!r} in {catalog}")
        if identifier != (plugin_id or coordinate):
            continue
        reference = version.get("ref") if isinstance(version, dict) else None
        if reference is not None and not isinstance(reference, str):
            raise ValueError(f"invalid version.ref for {alias!r} in {catalog}")
        accessor = re.sub(r"[-_.]", ".", alias)
        if plugin_id:
            accessor = f"plugins.{accessor}"
        matches.append({"catalog": catalog, "section": section, "alias": alias,
                        "accessor": accessor, "versionRef": reference,
                        "versionDeclaration": versions.get(reference) if reference else version})
    if not plugin_id:
        library_aliases = {re.sub(r"[-_.]", ".", match["alias"]) for match in matches}
        for alias, members in bundles.items():
            if not isinstance(members, list) or not all(isinstance(member, str) for member in members):
                raise ValueError(f"invalid version catalog bundle {alias!r} in {catalog}")
            if library_aliases.intersection(re.sub(r"[-_.]", ".", member) for member in members):
                matches.append({"catalog": catalog, "section": "bundles", "alias": alias,
                                "accessor": "bundles." + re.sub(r"[-_.]", ".", alias), "members": members})
    return matches


def lock_matches(root, paths, coordinate):
    matches = []
    for name in paths:
        for number, line in enumerate(project_path(root, name).read_text(encoding="utf-8-sig").splitlines(), 1):
            module, separator, configurations = line.partition("=")
            if module.startswith(coordinate + ":") and separator:
                matches.append({"path": name, "line": number, "literal": module,
                                "version": module[len(coordinate) + 1:],
                                "configurations": [item.strip() for item in configurations.split(",")]})
    return matches


GRADLE_REVIEW_LEADS = ("platform", "enforcedPlatform", "constraints", "resolutionStrategy", "dependencySubstitution",
                       "includeBuild", "pluginManagement", "versionCatalogs", "defaultLibrariesExtensionName",
                       "dependencyLocking", "dependencyManagement", "toolchain")


def gradle_evidence(root, build, scopes, coordinate, plugin_id, catalogs, custom_locks, limit):
    build_path = project_path(root, build)
    build_files = [
        (build_path / item).relative_to(root).as_posix() for item in
        ("settings.gradle", "settings.gradle.kts", "build.gradle", "build.gradle.kts",
         "gradle/wrapper/gradle-wrapper.properties") if (build_path / item).is_file()
    ]
    if not any(name.endswith((".gradle", ".gradle.kts")) for name in build_files):
        raise ValueError("--build must name a Gradle build directory")
    if coordinate and not re.fullmatch(r"[^:\s]+:[^:\s]+", coordinate):
        raise ValueError("--coordinate requires group:artifact")

    catalog_names = {}
    default_catalog = build_path / "gradle/libs.versions.toml"
    if default_catalog.is_file():
        catalog_names["libs"] = default_catalog.relative_to(root).as_posix()
    for item in catalogs:
        name, separator, path = item.partition("=")
        if not separator or not name.isidentifier() or not path:
            raise ValueError("--catalog requires a Gradle extension name and path, such as tools=gradle/tools.toml")
        catalog_names = {key: value for key, value in catalog_names.items() if value != path}
        catalog_names[name] = path

    search_terms = [coordinate or plugin_id]
    declarations = []
    if catalog_names:
        try:
            import tomllib
        except ModuleNotFoundError as error:
            raise ValueError("catalog inspection requires Python 3.11 or later") from error
        for name, path in sorted(catalog_names.items()):
            contents = project_path(root, path).read_text(encoding="utf-8-sig")
            for entry in catalog_matches(tomllib.loads(contents), path, coordinate, plugin_id):
                accessor = f"{name}.{entry['accessor']}"
                declarations.append({**entry, "accessor": accessor})
                search_terms.append(accessor)

    search_scopes = list(dict.fromkeys([*scopes, *build_files]))
    files = scoped_files(root, search_scopes)
    search = locate(root, search_scopes, files, [*search_terms, *GRADLE_REVIEW_LEADS, "distributionUrl"], limit)
    lock_files = sorted(set(custom_locks) | {path for path in files
                                             if Path(path).name == "gradle.lockfile"})
    metadata_path = build_path / "gradle/verification-metadata.xml"
    metadata_name = metadata_path.relative_to(root).as_posix() if metadata_path.is_file() else None
    return {"build": build, "coordinate": coordinate, "pluginId": plugin_id, "catalogs": catalog_names,
            "catalogDeclarations": declarations, "lockFiles": lock_files,
            "lockedVersions": lock_matches(root, lock_files, coordinate) if coordinate else [],
            "verificationMetadata": metadata_name,
            "sourceCandidates": search,
            "resolutionEvidence": "static inputs; recorded locks are configuration-scoped"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def array(record, key, required=False):
    values = record.get(key)
    require(isinstance(values, list) and (bool(values) or not required), f"invalid {key} array")
    return values


def fields(record, *keys):
    require(isinstance(record, dict), f"expected an object with {', '.join(keys)}")
    for key in keys:
        require(isinstance(record.get(key), str) and record[key].strip(), f"missing {key}")


def check(root, report):
    require(isinstance(report, dict) and type(report.get("schemaVersion")) is int
            and report["schemaVersion"] == 1, "expected report schemaVersion 1")
    fields(report, "reviewedRevision")
    scopes = [project_path(root, name) for name in array(report, "scopes", required=True)]
    require(all(path.exists() for path in scopes), "one or more report scopes do not exist")
    sources = {}
    for source in array(report, "sources"):
        fields(source, "id", "kind", "reference", "detail")
        require(source["id"] not in sources, f"duplicate source {source['id']}")
        sources[source["id"]] = source["kind"]

    files = {}

    def check_locations(record, required=False):
        for location in array(record, "locations", required=required):
            fields(location, "path", "literal")
            path = project_path(root, location["path"])
            require(any(path.is_relative_to(scope) for scope in scopes),
                    f"location outside report scopes: {location['path']}")
            if path not in files:
                files[path] = path.read_text(encoding="utf-8-sig").splitlines()
            line = location.get("line")
            require(type(line) is int and 1 <= line <= len(files[path]),
                    f"invalid line for {location['path']}: {line!r}")
            require(location["literal"] in files[path][line - 1],
                    f"literal no longer matches {location['path']}:{line}")

    def check_sources(record, required=False):
        ids = array(record, "sourceIds", required=required)
        require(all(isinstance(item, str) and item in sources for item in ids),
                "sourceIds includes an unknown reference")
        return {sources[item] for item in ids}

    targets = array(report, "targets", required=True)
    target_ids = set()
    incomplete = set()
    for target in targets:
        fields(target, "id", "coordinate", "baseline", "candidate", "versionBasis", "coverage", "coverageNote")
        require(target["id"] not in target_ids, f"duplicate target {target['id']}")
        target_ids.add(target["id"])
        basis = target["versionBasis"]
        require(basis in {"declared", "resolved", "unconfirmed"}, "invalid versionBasis")
        require(target["coverage"] in {"complete", "partial", "unavailable"}, "invalid coverage")
        check_locations(target, required=basis == "declared")
        kinds = check_sources(target)
        require(basis != "resolved" or "dependency-graph" in kinds,
                "resolved versionBasis needs a dependency-graph source")
        require(target["coverage"] != "complete" or bool(kinds & {"release", "migration"}),
                "complete coverage needs a release or migration source")
        if basis == "unconfirmed" or target["coverage"] != "complete":
            incomplete.add(target["id"])

    def check_targets(record):
        ids = array(record, "targetIds", required=True)
        require(all(isinstance(item, str) and item in target_ids for item in ids),
                "targetIds includes an unknown target")
        return set(ids)

    findings = array(report, "findings")
    for finding in findings:
        fields(finding, "title", "priority", "applicability", "action")
        require(finding["priority"] in {"high", "normal", "low"}, "invalid priority")
        applies = finding["applicability"]
        require(applies in {"observed", "possible", "not-applicable"}, "invalid applicability")
        check_targets(finding)
        check_locations(finding, required=applies == "observed")
        check_sources(finding, required=True)

    gaps = array(report, "gaps")
    explained_gaps = set()
    for gap in gaps:
        fields(gap, "missing", "impact", "next")
        explained_gaps.update(check_targets(gap))
    require(incomplete <= explained_gaps, "incomplete coverage or unconfirmed versions require a gap per target")
    return {"schemaVersion": 1, "valid": True, "targets": len(targets),
            "sources": len(sources), "findings": len(findings), "gaps": len(gaps),
            "sourceFilesChecked": len(files)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    locate_parser = commands.add_parser("locate")
    locate_parser.add_argument("--scope", action="append", required=True)
    locate_parser.add_argument("--literal", action="append", required=True)
    locate_parser.add_argument("--limit", type=int, default=50)
    check_parser = commands.add_parser("check")
    check_parser.add_argument("report", type=Path)
    gradle_parser = commands.add_parser("gradle")
    gradle_parser.add_argument("--build", default=".")
    gradle_parser.add_argument("--scope", action="append", required=True)
    target = gradle_parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--coordinate")
    target.add_argument("--plugin-id")
    gradle_parser.add_argument("--catalog", action="append", default=[])
    gradle_parser.add_argument("--lock", action="append", default=[])
    gradle_parser.add_argument("--limit", type=int, default=25)
    for command in (locate_parser, check_parser, gradle_parser):
        command.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    try:
        root = args.root.resolve(strict=True)
        if args.command == "locate":
            result = locate(root, args.scope, scoped_files(root, args.scope), args.literal, args.limit)
        elif args.command == "gradle":
            result = gradle_evidence(root, args.build, args.scope, args.coordinate, args.plugin_id,
                                     args.catalog, args.lock, args.limit)
        else:
            result = check(root, json.loads(args.report.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(json.dumps({"error": str(error)}))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
