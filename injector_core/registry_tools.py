"""Prepare portable local fixtures and convert legacy published port mappings."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import shutil

from . import runtime
from .registry import (RegistryError, _parse_json, _project_path, _read_node_file, _read_registry,
                       node_file_path, parse_registry, registry_path, source_project)


def scaffold(manifest, project, *, apply=False):
    path = Path(manifest).resolve(strict=True)
    root = Path(project).resolve(strict=True)
    document = _parse_json(path.read_text(encoding="utf-8"))
    if (not root.is_dir() or not isinstance(document, dict) or set(document) != {"schemaVersion", "files"}
            or document["schemaVersion"] != 1 or not isinstance(document["files"], list) or not document["files"]):
        raise RegistryError("fixture manifest requires schemaVersion 1 and a nonempty files array")
    files = {}
    for entry in document["files"]:
        if (not isinstance(entry, dict) or set(entry) != {"path", "template"}
                or not all(isinstance(value, str) and value for value in entry.values())):
            raise RegistryError("each fixture needs a relative path and template")
        destination = _project_path(root, entry["path"], "fixture path")
        template = _project_path(path.parent, entry["template"], "fixture template")
        runtime._artifact_path(root, destination)
        resolved = destination.resolve()
        if (resolved in files or not template.is_file()
                or destination.exists() and not destination.is_file()
                or any(parent.exists() and not parent.is_dir() for parent in destination.parents)):
            raise RegistryError("fixture destination is repeated or unavailable, or its template is missing")
        files[resolved] = template
    for destination in files:
        if any(parent in files for parent in destination.parents):
            raise RegistryError("a fixture path is also used as a directory")
    results = []
    for destination, template in files.items():
        status = "existing" if destination.is_file() else "missing"
        if apply and status == "missing":
            runtime._artifact_path(root, destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with template.open("rb") as source:
                try:
                    target = destination.open("xb")
                except FileExistsError:
                    status = "existing"
                else:
                    try:
                        with target:
                            shutil.copyfileobj(source, target)
                    except OSError:
                        destination.unlink(missing_ok=True)
                        raise
                    status = "created"
        results.append({"path": destination.relative_to(root).as_posix(), "status": status})
    return {"status": "complete" if apply else "preview", "files": results}


def migrate_ports(registry, target, *, profile=None, project=None, variants=(), output=None):
    root = source_project(project, registry=registry)
    path = registry_path(root, registry)
    data, plan = runtime.select_plan(root, target, profile, registry=path, variants=runtime.parse_variants(variants))
    candidates = {}
    runtime._preflight(data, plan, root, target, path, port_migrations=candidates)
    original = _parse_json(_read_registry(path))
    original.setdefault("nodes", []).extend(
        _parse_json(_read_node_file(node_file_path(path, name))) for name in original.pop("nodeFiles", []))
    nodes = {node["id"]: node for node in original["nodes"]}
    report = {"status": "preview", "updates": [], "issues": []}
    by_node = defaultdict(list)
    for (node, endpoint), ports in candidates.items():
        by_node[node].append((endpoint, ports))
    changed = {}
    for step in plan["steps"]:
        node, choice = step["node"], step["variant"]
        for endpoint, ports in by_node[node]:
            if node not in nodes or len(ports) != 1:
                report["issues"].append({"node": node, "variant": choice, "endpoint": endpoint,
                                         "code": "imported_port" if node not in nodes else "unresolved_port",
                                         "candidatePorts": ports})
                continue
            value = nodes[node]["variants"][choice]["endpoints"][endpoint]
            former = value["bind"]["port"]
            value["bind"]["port"] = ports[0]
            container = value["addresses"].get("container")
            if container and container["port"] == former:
                container["port"] = ports[0]
            changed[node, endpoint] = value
            report["updates"].append({"node": node, "variant": choice, "endpoint": endpoint,
                                      "from": former, "to": ports[0]})
        if step["runner"] == "alias" and node in nodes:
            variant = nodes[node]["variants"][choice]
            for endpoint, binding in variant["execution"]["targets"].items():
                if provider := changed.get((binding["node"], binding["endpoint"])):
                    variant["endpoints"][endpoint]["bind"] = provider["bind"].copy()
                    variant["endpoints"][endpoint]["addresses"] = provider["addresses"].copy()
                    changed[node, endpoint] = variant["endpoints"][endpoint]
                    report["updates"].append({"node": node, "variant": choice, "endpoint": endpoint,
                                              "to": provider["bind"]["port"]})
    if report["issues"]:
        report["status"] = "blocked"
    elif output:
        destination = Path(output).absolute()
        if destination.parent.resolve() != path.parent:
            raise RegistryError("write the converted registry beside the input to preserve relative paths")
        content = json.dumps(original, indent=2, ensure_ascii=False) + "\n"
        parse_registry(content, root, destination, plan["profile"])
        with destination.open("x", encoding="utf-8") as stream:
            stream.write(content)
        report.update(status="converted", output=str(destination))
    return report


def main(argv):
    parser = argparse.ArgumentParser(prog="injector.py registry-tools", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    fixture = sub.add_parser("scaffold")
    fixture.add_argument("manifest")
    fixture.add_argument("--project", required=True)
    fixture.add_argument("--apply", action="store_true")
    ports = sub.add_parser("migrate-ports")
    ports.add_argument("target")
    ports.add_argument("--registry", required=True)
    ports.add_argument("--project")
    ports.add_argument("--profile")
    ports.add_argument("--variant", action="append", default=[])
    ports.add_argument("--output", help="new sibling registry file")
    options = vars(parser.parse_args(argv))
    command = options.pop("command")
    try:
        if command == "migrate-ports":
            options["variants"] = options.pop("variant")
        result = scaffold(**options) if command == "scaffold" else migrate_ports(**options)
    except (OSError, ValueError) as error:
        result = {"status": "error", "error": {"code": "registry_tool_failed", "message": str(error)}}
    print(json.dumps(result, ensure_ascii=True))
    return int(result["status"] in ("error", "blocked"))
