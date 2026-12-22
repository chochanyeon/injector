"""Materialize selected registry imports as one graph with source-local settings."""

from copy import deepcopy
from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess

from .registry import (RegistryError, _validate_references, imported_registry_path, load_registry,
                       registry_profile, source_project)
from .resolution import selected_variant, settings_layers


@dataclass
class _Registry:
    path: Path
    project: Path
    data: dict
    nodes: dict = field(init=False)

    def __post_init__(self):
        self.nodes = {node["id"]: node for node in self.data["nodes"]}


def _worktree_identity(project):
    """Match the same repository and relative source root across Git worktrees."""
    try:
        result = subprocess.run(["git", "-C", str(project), "rev-parse", "--path-format=absolute",
                                 "--show-toplevel", "--git-common-dir"], capture_output=True, timeout=5,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if result.returncode == 0:
            root, common = (Path(os.fsdecode(line)).resolve() for line in result.stdout.splitlines())
            return common, project.relative_to(root)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def expand_registry(data, profile, *, extra_nodes=(), checkout_source=None):
    if not data.get("imports"):
        return data

    origin = data["_registrySource"]
    root = _Registry(Path(origin["registry"]).resolve(), Path(origin["project"]), data)
    registries = {root.path: root}
    nodes, selections, contexts = {}, {}, {}
    visited, active = {}, {}
    registered_source = None
    checked_registered_source = False

    def load_import(owner, alias, definition):
        nonlocal registered_source, checked_registered_source
        path = imported_registry_path(owner.path, alias, definition)
        if path not in registries:
            project = source_project(registry=path)
            if checkout_source is not None:
                if project.is_relative_to(root.project):
                    pass
                elif project.is_relative_to(checkout_source):
                    project = root.project / project.relative_to(checkout_source)
                else:
                    if not checked_registered_source:
                        checked_registered_source = True
                        if data.get("projectRoot"):
                            configured = source_project(registry=root.path)
                            identity = _worktree_identity(checkout_source)
                            if identity is not None and identity == _worktree_identity(configured):
                                registered_source = configured
                    if registered_source is None or not project.is_relative_to(registered_source):
                        raise RegistryError(f"import {alias}: source project {project} is outside the verification checkout; "
                                            "verify this repository separately")
                    project = root.project / project.relative_to(registered_source)
                if not project.is_dir() or not project.resolve().is_relative_to(root.project):
                    raise RegistryError(f"import {alias}: source project is missing from the verification checkout: {project}")
            registries[path] = _Registry(path, project, load_registry(project, registry=path))
        return registries[path]

    def visit(owner, profile_name, name, prefix="", alias=None):
        if definition := owner.data.get("imports", {}).get(name):
            reference = prefix + name
            try:
                imported = load_import(owner, name, definition)
                imported_profile = registry_profile(imported.data, definition.get("profile"))
                target = imported.nodes.get(definition["target"])
                if target is None:
                    raise RegistryError("import target must name a node in the referenced registry")
            except (RegistryError, OSError) as error:
                raise RegistryError(f"import {reference}: {error}") from error
            return visit(imported, imported_profile, definition["target"], reference + ".", reference)

        if owner is root:
            prefix, alias = "", None
        identity = (owner.path, name)
        node_id = alias or prefix + name
        if identity in active:
            chain = list(active)
            labels = [active[key] for key in chain[chain.index(identity):]]
            raise RegistryError("dependency cycle: " + " -> ".join([*labels, active[identity]]))
        if identity in visited:
            previous_profile, previous_id = visited[identity]
            if previous_profile != profile_name:
                raise RegistryError(f"{node_id}: the same registry node is selected through different profiles")
            return previous_id

        selected = owner.data["profiles"][profile_name]
        variant_name, original = selected_variant(owner.nodes, selected, name)
        active[identity] = node_id
        dependencies = {dependency: visit(owner, profile_name, dependency, prefix)
                        for dependency in original["dependencies"]}
        variant = deepcopy(original)
        variant["dependencies"] = list(dict.fromkeys(dependencies.values()))
        for injection in variant.get("injections", []):
            source = injection["source"]
            source["node"] = dependencies[source["node"]]
        for discovery in variant.get("discoveryDependencies", []):
            discovery["node"] = dependencies[discovery["node"]]
        for target in variant["execution"].get("targets", {}).values():
            target["node"] = dependencies[target["node"]]

        node = owner.nodes[name]
        nodes[node_id] = {"id": node_id, "kind": node["kind"], "variants": {variant_name: variant}}
        selections[node_id] = variant_name
        contexts[node_id] = {"project": str(owner.project), "registry": str(owner.path),
                             "nameMappings": owner.data.get("nameMappings", []),
                             "layers": settings_layers(owner.data, profile_name, node, variant_name)}
        active.pop(identity)
        visited[identity] = (profile_name, node_id)
        return node_id

    try:
        for node in extra_nodes:
            visit(root, profile, node)
        targets = [visit(root, profile, target) for target in data["profiles"][profile]["targets"]]
    except RecursionError as error:
        raise RegistryError("registry dependencies are nested too deeply") from error
    expanded = {"schemaVersion": data["schemaVersion"], "nodes": list(nodes.values()),
                "profiles": {profile: {"targets": targets, "selections": selections}}, "_nodeContexts": contexts}
    _validate_references(expanded, root.project, profile)
    return expanded
