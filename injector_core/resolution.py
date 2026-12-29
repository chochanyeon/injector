"""Resolve settings in memory; public descriptions never include values."""
from dataclasses import dataclass, field
import ipaddress
import json
import os
import re
from urllib.parse import quote, urlsplit

import yaml

from .registry import RegistryError, _project_path


@dataclass
class ResolvedSettings:
    node: str
    variant: str
    env: dict = field(repr=False)
    vm_options: list = field(repr=False)
    vm_properties: dict = field(repr=False)
    origins: dict = field(repr=False)
    spring_properties: dict = field(default_factory=dict, repr=False)
    secret_values: set = field(default_factory=set, repr=False)
    secret_keys: dict = field(default_factory=dict, repr=False)
    environment_references: set = field(default_factory=set, repr=False)

    def jvm_arguments(self):
        return [*self.vm_options, *(f"-D{key}={value}" for key, value in self.vm_properties.items())]

    def describe(self):
        return {"node": self.node, "variant": self.variant,
                "env": {key: {"value": "<redacted>", "source": self.origins["env"][key]}
                        for key in self.env},
                "vmProperties": {key: {"value": "<redacted>", "source": self.origins["vmProperties"][key]}
                                 for key in self.vm_properties},
                "springProperties": {key: {"value": "<redacted>", "source": self.origins["springProperties"][key]}
                                     for key in self.spring_properties},
                "vmOptions": [{"index": index, "source": source}
                              for index, source in enumerate(self.origins["vmOptions"])]}


def selected_variant(nodes, profile, node_id):
    name = profile["selections"].get(node_id)
    if node_id not in nodes or name not in nodes[node_id]["variants"]:
        raise RegistryError(f"missing or invalid selection for {node_id}")
    return name, nodes[node_id]["variants"][name]


def _address_value(endpoint, source):
    address = endpoint["addresses"].get(source["context"])
    if address is None:
        raise RegistryError("injection address context is unavailable")
    host = address["host"]
    if host in ("0.0.0.0", "::", "*") or "%" in host:
        raise RegistryError("injection host must be a concrete destination")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", label)
                   for label in host.removesuffix(".").split(".")):
            raise RegistryError("invalid injection hostname") from None
        authority = host
    else:
        authority = f"[{host}]" if ip.version == 6 else host
    component = source["component"]
    if component == "host":
        return host
    if component == "port":
        return str(address["port"])
    scheme = address.get("scheme", "")
    if not re.fullmatch(r"[a-z][a-z0-9+.-]*", scheme):
        raise RegistryError("URL injection requires a valid scheme")
    if endpoint["protocol"] in ("http", "https") and scheme != endpoint["protocol"]:
        raise RegistryError("URL scheme conflicts with endpoint protocol")
    path = address.get("path", "/")
    if any(character in path for character in ("?", "#", "\x00", "\r", "\n")):
        raise RegistryError("endpoint path must not contain query, fragment, or control characters")
    return f"{scheme}://{authority}:{address['port']}{quote(path, safe='/%')}"


def _property_key(key):
    if any(character in key for character in ("=", "\x00", "\n", "\r")):
        raise RegistryError("invalid VM property key")


class MissingEnvironmentReference(RegistryError):
    def __init__(self, variable):
        super().__init__("required environment reference is unavailable")
        self.variable = variable


class SecretFixtureError(RegistryError):
    code = "fixture_path"


def _resolve_value(value, environment, defer, secret_values):
    references = []
    if isinstance(value, dict):
        if set(value) == {"envTemplate"}:
            pattern = r"\$\{([A-Za-z_][A-Za-z0-9_]*)}"
            template = value["envTemplate"]
            matches = list(re.finditer(pattern, template))
            if not matches or "${" in re.sub(pattern, "", template):
                raise RegistryError("envTemplate requires literal text and ${ENV_NAME} references")
            references = [match[1] for match in matches]
            for reference in references:
                if not defer and reference not in environment:
                    raise MissingEnvironmentReference(reference)
                if not defer and environment[reference]:
                    secret_values.add(environment[reference])
            value = template if defer else re.sub(pattern, lambda match: environment[match[1]], template)
            if not defer and value:
                secret_values.add(value)
        elif set(value) == {"fromEnv"}:
            reference = value["fromEnv"]
            if defer:
                return "${" + reference + "}", [reference]
            if reference not in environment:
                raise MissingEnvironmentReference(reference)
            value = environment[reference]
            if value:
                secret_values.add(value)
            references.append(reference)
        else:
            result = {}
            for key, child in value.items():
                result[key], names = _resolve_value(child, environment, defer, secret_values)
                references.extend(names)
            return result, references
    elif isinstance(value, list):
        result = []
        for child in value:
            resolved, names = _resolve_value(child, environment, defer, secret_values)
            result.append(resolved)
            references.extend(names)
        return result, references
    if isinstance(value, str) and "\x00" in value:
        raise RegistryError("setting contains a null character")
    return value, references


def _spring_leaves(value, prefix):
    if isinstance(value, dict) and value:
        return [name for key, child in value.items() for name in _spring_leaves(child, f"{prefix}.{key}")]
    if isinstance(value, list) and value:
        return [name for index, child in enumerate(value) for name in _spring_leaves(child, f"{prefix}[{index}]")]
    return [prefix]


_CHANNELS = {"environment": "env", "vmProperty": "vmProperties", "springProperty": "springProperties"}
_SECRET_NAME = re.compile(r"password|passwd|passphrase|secret|token|credential|(?:api|private|access)[_.-]?key", re.I)


def _scalar(value):
    return value if isinstance(value, str) else json.dumps(value)


def _marked_values(value, path, explicit, marked, inherited=False):
    sensitive = inherited or path in explicit or bool(_SECRET_NAME.search(path))
    if path in explicit:
        marked.add(path)
    if isinstance(value, (dict, list)):
        children = value.items() if isinstance(value, dict) else enumerate(value)
        for key, child in children:
            child_path = f"{path}.{key}" if isinstance(value, dict) else f"{path}[{key}]"
            yield from _marked_values(child, child_path, explicit, marked, sensitive)
    elif sensitive and value is not None:
        yield _scalar(value)


def _file_secret(source, project):
    try:
        path = _project_path(project, source["fromFile"], "logSecrets/fromFile")
        if not path.is_file():
            raise ValueError("not a file")
        with path.open("rb") as stream:
            payload = stream.read(1024 * 1024 + 1)
        if len(payload) > 1024 * 1024:
            raise ValueError("fixture exceeds 1 MiB")
        text = payload.decode("utf-8")
        if "pointer" not in source:
            return text
        value = yaml.safe_load(text)
        for part in source["pointer"].split("/")[1:]:
            key = part.replace("~1", "/").replace("~0", "~")
            if isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]*", key):
                value = value[int(key)]
            elif isinstance(value, dict):
                value = value[key]
            else:
                raise ValueError("invalid pointer")
        if not isinstance(value, (str, bool, int, float)):
            raise ValueError("not a scalar")
        return _scalar(value)
    except (OSError, ValueError, KeyError, IndexError, RecursionError, yaml.YAMLError):
        raise SecretFixtureError("cannot read the declared log secret fixture or scalar pointer") from None


def settings_layers(data, profile_name, node, name):
    node_id = node["id"]
    if context := data.get("_nodeContexts", {}).get(node_id):
        return context["layers"]
    return [
        (data.get("defaults", {}), "defaults"),
        (node["variants"][name], f"nodes/{node_id}/variants/{name}"),
        (node.get("profileOverrides", {}).get(profile_name, {}), f"nodes/{node_id}/profileOverrides/{profile_name}"),
        (data["profiles"][profile_name].get("overrides", {}).get(node_id, {}), f"profiles/{profile_name}/overrides/{node_id}"),
    ]


def validate_injection_keys(node_id, variant, layers):
    seen = {}
    for index, rule in enumerate(variant.get("injections", [])):
        channel, key = _CHANNELS[rule["channel"]], rule["key"]
        if channel != "env":
            _property_key(key)
        origin = seen.get((channel, key)) or next(
            (location for settings, location in reversed(layers) if key in settings.get(channel, {})), None)
        if origin:
            raise RegistryError(f"{node_id}: injection conflicts with an existing {channel} key: {key} ({origin})")
        seen[channel, key] = f"injections/{index}"


def _check_local_policy(policy, env, node_id):
    for key, required in policy.get("envEquals", {}).items():
        if env.get(key) != required:
            raise RegistryError(f"{node_id}/localPolicy: {key} does not match the required local setting")
    for key in policy.get("loopbackEndpoints", []):
        value = env.get(key, "")
        try:
            if "://" in value:
                address = urlsplit(value)
                if (address.scheme not in ("http", "https") or address.username is not None
                        or address.password is not None or address.port == 0 or address.fragment
                        or any(c.isspace() or c == "\\" for c in value)):
                    raise ValueError
                value = address.hostname
            if not ipaddress.ip_address(value).is_loopback:
                raise ValueError
        except ValueError:
            raise RegistryError(f"{node_id}/localPolicy: {key} needs a loopback IP or HTTP URL") from None


def resolve_node(data, profile_name, node_id, environ=None, defer_spring_env=False, *, injection_urls=None,
                 log_secrets_from=None):
    """Accept a validated registry and return actual values plus provenance."""
    if profile_name not in data["profiles"]:
        raise RegistryError(f"unknown profile: {profile_name}")
    if data.get("imports"):
        from .federation import expand_registry
        data = expand_registry(data, profile_name, extra_nodes=(node_id,))
    nodes = {node["id"]: node for node in data["nodes"]}
    profile = data["profiles"][profile_name]
    name, variant = selected_variant(nodes, profile, node_id)
    origins = {"env": {}, "vmProperties": {}, "springProperties": {}, "vmOptions": []}
    maps = {"env": {}, "vmProperties": {}, "springProperties": {}}
    options = []
    layers = settings_layers(data, profile_name, nodes[node_id], name)
    validate_injection_keys(node_id, variant, layers)
    for layer, location in layers:
        for channel in maps:
            for key, value in layer.get(channel, {}).items():
                if channel in ("vmProperties", "springProperties"):
                    _property_key(key)
                maps[channel][key] = value
                origins[channel][key] = f"{location}/{channel}/{key}"
        for index, option in enumerate(layer.get("vmOptions", [])):
            if "\x00" in option:
                raise RegistryError("VM option contains a null character")
            options.append(option)
            origins["vmOptions"].append(f"{location}/vmOptions/{index}")

    for index, rule in enumerate(variant.get("injections", [])):
        channel = _CHANNELS[rule["channel"]]
        key = rule["key"]
        source = rule["source"]
        _, dependency = selected_variant(nodes, profile, source["node"])
        endpoint = dependency["endpoints"].get(source["endpoint"])
        if endpoint is None:
            raise RegistryError("injection endpoint is unavailable")
        address = _address_value(endpoint, source)
        if injection_urls and source["context"] == "host" and source["component"] == "url":
            address = injection_urls.get((node_id, source["node"], source["endpoint"]), address)
        maps[channel][key] = address
        origins[channel][key] = f"nodes/{node_id}/variants/{name}/injections/{index}"

    environment = os.environ if environ is None else environ
    secrets = set()
    secret_keys = {}
    environment_references = set()
    for channel, values in maps.items():
        explicit = set(variant.get("secretKeys", {}).get(channel, ()))
        marked = set()
        protected = set()
        for key, value in values.items():
            values[key], references = _resolve_value(value, environment, defer_spring_env and channel == "springProperties", secrets)
            if references:
                environment_references.update(references)
                origins[channel][key] += " via " + ", ".join(f"environment/{reference}" for reference in references)
            visited = set()
            masks = set(_marked_values(values[key], key, explicit, visited))
            marked.update(visited)
            if references or masks or visited:
                protected.add(key)
            secrets.update(masks)
        if explicit - marked:
            raise RegistryError(f"secretKeys/{channel}: unknown setting {sorted(explicit - marked)[0]}")
        secret_keys[channel] = protected
    if policy := variant.get("localPolicy"):
        _check_local_policy(policy, maps["env"], node_id)
    if log_secrets_from is not None:
        secrets.update(_file_secret(source, log_secrets_from) for source in variant.get("logSecrets", []))
    spring_keys = list(maps["springProperties"])
    leaves = [leaf for key in spring_keys for leaf in _spring_leaves(maps["springProperties"][key], key)]
    if len(leaves) != len(set(leaves)):
        raise RegistryError("overlapping Spring property keys")
    for key in spring_keys:
        if any(other != key and (other.startswith(key + ".") or other.startswith(key + "[")) for other in spring_keys):
            raise RegistryError("overlapping Spring property keys")
        for leaf in _spring_leaves(maps["springProperties"][key], key):
            if leaf in maps["vmProperties"] or leaf.replace(".", "_").replace("-", "").upper() in maps["env"]:
                raise RegistryError("Spring property conflicts with a VM property or environment key")
    return ResolvedSettings(node_id, name, maps["env"], options, maps["vmProperties"], origins, maps["springProperties"],
                            secrets, secret_keys, environment_references)
