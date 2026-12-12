"""Read and validate runtime registrations without launching resources."""
from hashlib import sha256
import json
import os
from pathlib import Path, PureWindowsPath
import re

from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas/registry-v1.schema.json"
SCHEMA_PATHS = {"1.0": SCHEMA_PATH, "1.1": SCHEMA_PATH.with_name("registry-v1.1.schema.json")}


class RegistryError(ValueError):
    """Invalid registration, with diagnostics that omit configuration values."""


class SourceProjectError(RegistryError):
    """The registry's source checkout path is invalid or unavailable."""


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RegistryError("duplicate JSON property")
        result[key] = value
    return result


def _constant(_value):
    raise RegistryError("non-JSON numeric constant")


def _project_path(root, value, field):
    relative = Path(value.replace("\\", "/"))
    if relative.is_absolute() or PureWindowsPath(value).drive:
        raise RegistryError(f"{field}: expected a project-relative path")
    if not (root / relative).resolve().is_relative_to(root):
        raise RegistryError(f"{field}: path escapes the project root")
    return root / relative


def node_file_path(registry, filename):
    root = registry.parent
    field = f"nodeFiles/{filename}"
    try:
        path = _project_path(root, filename, field).resolve()
    except RegistryError:
        raise
    except (OSError, ValueError, RuntimeError) as error:
        raise RegistryError(f"{field}: invalid node file path") from error
    if path == registry or path.suffix.lower() != ".json":
        raise RegistryError(f"{field}: expected a separate JSON file")
    return path


def _alias_address(data, node, address, context):
    host = address["host"].rstrip(".").lower()
    if context == "host":
        owner = data.get("_nodeContexts", {}).get(node, data)
        host = next((entry["address"] for entry in owner.get("nameMappings", [])
                     if entry["hostname"].rstrip(".").lower() == host), host)
    return host, address["port"], address.get("scheme")


def _validate_alias(data, nodes, selections, node, variant, profile):
    for key, reference in variant["execution"]["targets"].items():
        provider = reference["node"]
        if provider in data.get("imports", {}):
            continue
        provider_variant = nodes[provider]["variants"].get(selections.get(provider))
        field = f"profiles/{profile}/{node}: alias endpoint {key}"
        if not provider_variant or provider_variant["execution"]["type"] not in ("process", "compose"):
            raise RegistryError(f"{field} needs a selected process or Compose provider")
        endpoint = variant["endpoints"][key]
        backing = provider_variant["endpoints"].get(reference["endpoint"])
        if (not backing or endpoint["protocol"] != backing["protocol"] or endpoint["bind"] != backing["bind"]
                or any(context not in backing["addresses"] or
                       _alias_address(data, node, address, context) !=
                       _alias_address(data, provider, backing["addresses"][context], context)
                       for context, address in endpoint["addresses"].items())):
            raise RegistryError(f"{field} must use its provider's bind and addresses")


def _validate_references(data, root, profile):
    from .resolution import settings_layers, validate_injection_keys

    nodes = {}
    for node in data["nodes"]:
        if node["id"] in nodes:
            raise RegistryError(f"duplicate node ID: {node['id']}")
        nodes[node["id"]] = node

    imports = data.get("imports", {})
    if shared := nodes.keys() & imports.keys():
        raise RegistryError("import aliases conflict with local nodes: " + ", ".join(sorted(shared)))

    for node in nodes.values():
        context = data.get("_nodeContexts", {}).get(node["id"])
        project = Path(context["project"]) if context else root
        for name in node.get("profileOverrides", {}):
            if name not in data["profiles"]:
                raise RegistryError(f"nodes/{node['id']}/profileOverrides: unknown profile {name}")
        for name, variant in node["variants"].items():
            field = f"nodes/{node['id']}/variants/{name}"
            execution = variant["execution"]
            path_field = {"process": "workingDirectory", "intellij": "projectPath",
                          "compose": "file"}.get(execution["type"])
            if path_field:
                working = _project_path(project, execution[path_field], f"{field}/execution/{path_field}")
                if execution["type"] == "intellij" and "workingDirectory" in execution:
                    _project_path(project, execution["workingDirectory"], f"{field}/execution/workingDirectory")
                if "runConfigPath" in execution:
                    run_file = _project_path(working.resolve(), execution["runConfigPath"], f"{field}/execution/runConfigPath")
                    if run_file.suffix.lower() != ".xml":
                        raise RegistryError(f"{field}/execution/runConfigPath: expected an IntelliJ XML path")
            for dependency in variant["dependencies"]:
                if dependency not in nodes and dependency not in imports:
                    raise RegistryError(f"{field}: unknown dependency {dependency}")
            if execution["type"] == "alias":
                if execution["targets"].keys() != variant["endpoints"].keys():
                    raise RegistryError(f"{field}: alias targets must map every declared endpoint")
                if any(target["node"] not in variant["dependencies"] for target in execution["targets"].values()):
                    raise RegistryError(f"{field}: alias targets must be declared dependencies")
            for rule in variant.get("injections", []):
                if rule["source"]["node"] not in variant["dependencies"]:
                    raise RegistryError(f"{field}: injection source must be a declared dependency")
                if rule["channel"] == "environment" and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", rule["key"]):
                    raise RegistryError(f"{field}: invalid environment injection key")
            readiness = variant["readiness"]
            if execution["type"] == "group":
                if not variant["dependencies"] or variant["endpoints"] or readiness["type"] != "dependencies":
                    raise RegistryError(f"{field}: groups need dependencies, empty endpoints and dependencies readiness")
            elif readiness["type"] == "dependencies":
                if execution["type"] != "alias":
                    raise RegistryError(f"{field}: dependencies readiness requires alias or group execution")
            elif readiness["type"] == "compose":
                if execution["type"] != "compose":
                    raise RegistryError(f"{field}: Compose readiness requires Compose execution")
            else:
                endpoint = variant["endpoints"].get(readiness["endpoint"])
                if endpoint is None:
                    raise RegistryError(f"{field}: unknown readiness endpoint")
                if readiness["type"] == "http" and endpoint["protocol"] not in ("http", "https"):
                    raise RegistryError(f"{field}: HTTP readiness requires an HTTP endpoint")

    profiles = data["profiles"]
    if "defaultProfile" in data and data["defaultProfile"] not in profiles:
        raise RegistryError("defaultProfile: unknown profile")
    if profile is not None and profile not in profiles:
        raise RegistryError(f"unknown profile: {profile}")
    for name in ([profile] if profile is not None else profiles):
        selected = profiles[name]
        selections = selected["selections"]
        for node_id, variant_name in selections.items():
            if node_id not in nodes:
                raise RegistryError(f"profiles/{name}: unknown selected node {node_id}")
            if variant_name not in nodes[node_id]["variants"]:
                raise RegistryError(f"profiles/{name}: unknown variant for {node_id}")
        for node_id in selected.get("overrides", {}):
            if node_id not in nodes:
                raise RegistryError(f"profiles/{name}: unknown override node {node_id}")
        for target in selected["targets"]:
            if target not in nodes or nodes[target]["kind"] != "application":
                raise RegistryError(f"profiles/{name}: target must name an application")

        pending = list(selected["targets"])
        visited = set()
        while pending:
            node_id = pending.pop()
            if node_id in imports:
                continue
            if node_id in visited:
                continue
            visited.add(node_id)
            if node_id not in selections:
                raise RegistryError(f"profiles/{name}: missing selection for {node_id}")
            variant = nodes[node_id]["variants"][selections[node_id]]
            if variant["execution"]["type"] == "alias":
                _validate_alias(data, nodes, selections, node_id, variant, name)
            if variant.get("injections"):
                try:
                    validate_injection_keys(node_id, variant, settings_layers(data, name, nodes[node_id], selections[node_id]))
                except RegistryError as error:
                    raise RegistryError(f"profiles/{name}: {error}") from error
            pending.extend(variant["dependencies"])
            for discovery in variant.get("discoveryDependencies", []):
                target = discovery["node"]
                if target in imports or "endpoint" not in discovery:
                    continue
                target_variant = nodes[target]["variants"].get(selections.get(target))
                if target_variant is None or discovery["endpoint"] not in target_variant["endpoints"]:
                    raise RegistryError(f"profiles/{name}/{node_id}: unknown discovery endpoint on {target}")
            for rule in variant.get("injections", []):
                source = rule["source"]
                target = source["node"]
                if target in imports:
                    continue
                if target not in selections:
                    raise RegistryError(f"profiles/{name}: missing selection for {target}")
                target_variant = nodes[target]["variants"][selections[target]]
                endpoint = target_variant["endpoints"].get(source["endpoint"])
                if endpoint is None:
                    raise RegistryError(f"profiles/{name}/{node_id}: unknown injection endpoint")
                if source["context"] not in endpoint["addresses"]:
                    raise RegistryError(f"profiles/{name}/{node_id}: unknown address context")


def registry_path(project, registry=None):
    if registry is None:
        return Path(project).resolve() / "registry.json"
    path = Path(registry)
    if path.is_dir():
        return path.resolve() / "registry.json"
    return path.parent.resolve() / path.name


def imported_registry_path(owner, alias, definition):
    value = definition["registry"]
    path = Path(value.replace("\\", "/"))
    if not value.strip() or "\x00" in value or (PureWindowsPath(value).drive and not path.is_absolute()):
        raise RegistryError(f"imports/{alias}: expected a registry file path")
    return registry_path(None, owner.parent / path).resolve()


def partitioned_runtime_directory(project, path):
    identity = os.path.normcase(str(Path(project).resolve()))
    name = os.path.normcase(path.name)
    if name != "registry.json":
        identity += "\x00" + name
    worktree = sha256(identity.encode("utf-8")).hexdigest()[:24]
    return path.parent / ".local" / "injector" / worktree


def runtime_directory(project, registry=None):
    root = Path(project).resolve()
    path = registry_path(root, registry)
    if path == registry_path(root):
        return root / ".local" / "injector"
    return partitioned_runtime_directory(root, path)


def _read_registry(path):
    if not path.is_file():
        raise RegistryError(f"cannot read registry file {path.name}")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        raise RegistryError(f"cannot read registry file {path.name}") from error
    except UnicodeError as error:
        raise RegistryError("registry file must be UTF-8") from error


def source_project(project=None, *, registry=None, prefer_registry=False):
    """Resolve the registry's source folder unless the caller explicitly overrides it."""
    explicit = Path(project).resolve() if project else None
    if registry is None or (explicit is not None and not prefer_registry):
        return explicit if explicit is not None else Path.cwd()
    path = registry_path(None, registry)
    data = _parse_json(_read_registry(path))
    if not isinstance(data, dict) or "projectRoot" not in data:
        return explicit if explicit is not None else path.parent
    value = data["projectRoot"]
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise SourceProjectError("projectRoot: expected a source folder path")
    configured = Path(value.replace("\\", "/"))
    if PureWindowsPath(value).drive and not configured.is_absolute():
        raise SourceProjectError("projectRoot: use a native absolute path or a path relative to the registry")
    root = (path.parent / configured).resolve()
    if not root.is_dir():
        raise SourceProjectError("projectRoot: source project folder does not exist; select a checkout to override it")
    return root


def registry_profile(data, profile=None):
    profiles = data["profiles"]
    if profile is None:
        profile = data.get("defaultProfile") or (next(iter(profiles)) if len(profiles) == 1 else None)
    if profile not in profiles:
        raise RegistryError("select an existing profile or mode")
    return profile


def load_registry(project, profile=None, *, registry=None):
    """Read the registry from storage and resolve execution paths against the source."""
    root = source_project(project, registry=registry)
    if registry is not None and not root.is_dir():
        raise RegistryError("source project folder does not exist")
    path = registry_path(root, registry)
    return parse_registry(_read_registry(path), root, path, profile)


def _parse_json(text):
    try:
        return json.loads(text, object_pairs_hook=_object, parse_constant=_constant)
    except json.JSONDecodeError as error:
        raise RegistryError(f"invalid JSON at line {error.lineno}, column {error.colno}") from error
    except RecursionError as error:
        raise RegistryError("registry JSON is nested too deeply") from error
    except RegistryError:
        raise
    except ValueError as error:
        raise RegistryError("invalid JSON number") from error


def declared_node_files(text):
    """List referenced files even if a node draft or the root schema is invalid."""
    try:
        data = _parse_json(text)
    except RegistryError:
        return []
    files = data.get("nodeFiles") if isinstance(data, dict) else None
    if not isinstance(files, list):
        return []
    return list(dict.fromkeys(name for name in files if isinstance(name, str) and name))


def _check_schema(errors):
    error = best_match(errors)
    if error is not None:
        pointer = "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1")
                                  for part in error.absolute_path)
        raise RegistryError(f"{pointer}: schema {error.validator} check failed")


def _read_node_file(path):
    try:
        if not path.is_file():
            raise OSError()
        return path.read_text(encoding="utf-8")
    except OSError as error:
        raise RegistryError("cannot read node file") from error
    except UnicodeError as error:
        raise RegistryError("node file must be UTF-8") from error


def _registry_document(text):
    data = _parse_json(text)
    version = data.get("schemaVersion") if isinstance(data, dict) else None
    if not isinstance(version, str) or version not in SCHEMA_PATHS:
        raise RegistryError("missing or unsupported schemaVersion")
    validator = Draft202012Validator(json.loads(SCHEMA_PATHS[version].read_text(encoding="utf-8")))
    _check_schema(validator.iter_errors(data))
    return data, validator


def registry_references(path):
    """Resolve declared inputs without loading a checkout or selecting a profile."""
    data, _ = _registry_document(_read_registry(path))
    nodes = [node_file_path(path, name) for name in data.get("nodeFiles", [])]
    imports = [imported_registry_path(path, alias, entry) for alias, entry in data.get("imports", {}).items()]
    return nodes, imports


def parse_registry(text, root, registry, profile=None, *, node_draft=None):
    """Assemble and validate the registry, optionally using an in-memory node draft."""
    data, validator = _registry_document(text)
    files = data.get("nodeFiles", [])
    if node_draft is not None and node_draft[0] not in files:
        raise RegistryError("node file is not declared in the registry")
    nodes = data.setdefault("nodes", [])
    seen_paths = set()
    for filename in files:
        path = node_file_path(registry, filename)
        if path in seen_paths:
            raise RegistryError(f"nodeFiles/{filename}: duplicate node file")
        seen_paths.add(path)
        is_draft = node_draft is not None and filename == node_draft[0]
        try:
            node = _parse_json(node_draft[1] if is_draft else _read_node_file(path))
            _check_schema(validator.descend(node, validator.schema["$defs"]["node"]))
        except RegistryError as error:
            if is_draft:
                raise
            raise RegistryError(f"{filename}: {error}") from error
        nodes.append(node)
    for node in nodes:
        for variant in node["variants"].values():
            if discovery := variant.get("discoveryDependencies"):
                variant["dependencies"] = list(dict.fromkeys([*variant["dependencies"],
                                                              *(entry["node"] for entry in discovery)]))
    if data.get("nameMappings"):
        from .hostnames import name_mappings
        name_mappings(data)
    if data.get("imports"):
        data["_registrySource"] = {"registry": str(registry), "project": str(root)}
    _validate_references(data, root, profile)
    return data
