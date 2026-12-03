"""Locate source evidence or check a read-only Java upgrade review report."""

import argparse
import json
from pathlib import Path, PureWindowsPath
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


def locate(root, scopes, terms, limit):
    for scope in scopes:
        if not project_path(root, scope).exists():
            raise ValueError(f"scope does not exist: {scope}")
    if limit < 1 or any(not term.strip() or "\n" in term or "\r" in term for term in terms):
        raise ValueError("provide nonempty, single-line literals and a positive limit")
    git = subprocess.run(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "--literal-pathspecs",
         "-C", str(root), "ls-files", "-z", "--cached",
         "--others", "--exclude-standard", "--", *scopes],
        check=True, capture_output=True,
    )
    records = {term: {"literal": term, "count": 0, "locations": []} for term in terms}
    skipped = []
    scanned = 0
    filtered = 0
    for name in sorted(set(git.stdout.decode("utf-8").split("\0")) - {""}):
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
    for command in (locate_parser, check_parser):
        command.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    try:
        root = args.root.resolve(strict=True)
        if args.command == "locate":
            result = locate(root, args.scope, args.literal, args.limit)
        else:
            result = check(root, json.loads(args.report.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(json.dumps({"error": str(error)}))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
