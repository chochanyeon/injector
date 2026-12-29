"""Check source-tree Spring Boot config data without launching the JVM."""
from itertools import islice
from pathlib import Path
import re

import yaml

from .registry import RegistryError, _project_path
from .spring_values import scan


_FILE_TYPES = (".yml", ".yaml", ".properties")
_BRACES = re.compile(r"\$\{|}")
_PLACEHOLDER_NAME = re.compile(r"\$\{([A-Za-z0-9_.-]+)(?=[:}])")
_PROFILES = re.compile(r"[\w.@+\-]+(?:\s*,\s*[\w.@+\-]+)*")
_MAX_BYTES = 2 * 1024 * 1024


def _flatten(value, key=""):
    if isinstance(value, dict):
        for name, child in value.items():
            yield from _flatten(child, f"{key}.{name}" if key else str(name))
    elif isinstance(value, list) and key != "spring.config.import":
        for index, child in enumerate(value):
            yield from _flatten(child, f"{key}[{index}]")
    else:
        yield key, value


def _environment_key(key):
    return key.replace(".", "_").replace("-", "").upper()


def _lookup(key, supplied, environment, values, local=None):
    for mapping, keys in ((supplied, (key,)), (environment, (key, _environment_key(key),
                           key.replace(".", "_").replace("-", "_").upper())), (local or {}, (key,)), (values, (key,))):
        for name in keys:
            if name in mapping and mapping[name] is not None:
                return mapping[name]
    return None


def _expand(location, lookup):
    unresolved = set()

    def substitute(text, depth=0):
        if depth > 16 or len(text) > 8192 or "$(" in text or "\\${" in text:
            return None
        offset = 0
        while (start := text.find("${", offset)) >= 0:
            nesting = 1
            for brace in _BRACES.finditer(text, start + 2):
                nesting += 1 if brace[0] == "${" else -1
                if nesting == 0:
                    break
            else:
                return None
            key, separator, default = text[start + 2:brace.start()].partition(":")
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", key):
                return None
            value = lookup(key)
            if value is None and not separator:
                unresolved.add(key)
                return None
            replacement = substitute(str(default if value is None else value), depth + 1)
            if replacement is None:
                return None
            text = text[:start] + replacement + text[brace.end():]
            offset = start + len(replacement)
            if len(text) > 8192:
                return None
        return text

    return substitute(location), sorted(unresolved)


def _documents(path):
    with path.open("rb") as stream:
        content = stream.read(_MAX_BYTES + 1)
    if len(content) > _MAX_BYTES:
        raise ValueError("config too large")
    if path.suffix == ".properties":
        document = {}
        for line in content.decode("iso-8859-1").splitlines():
            line = line.strip()
            if not line:
                continue
            if line in ("#---", "!---"):
                yield document
                document = {}
            elif not line.startswith(("#", "!")):
                match = re.fullmatch(r"([^\s:=\\]+)(?:\s*[:=]\s*|\s+)?(.*)", line)
                if not match or "\\" in line:
                    raise ValueError("unsupported properties escape")
                document[match[1]] = match[2]
        yield document
        return
    for document in yaml.safe_load_all(content):
        if document is not None:
            if not isinstance(document, dict):
                raise ValueError("invalid Spring YAML document")
            entries = list(islice(_flatten(document), 20001))
            if len(entries) > 20000:
                raise ValueError("too many configuration properties")
            yield dict(entries)


def _module(project, execution, working):
    if boot := execution.get("gradleBootJar"):
        build = _project_path(project, boot["buildRoot"], "Gradle buildRoot")
        return build.joinpath(*boot["task"].split(":")[1:-1])
    return working or project


def inspect(project, variant, working, settings, environment, command, compose_service, *, sources_override=None,
            vdc=None, source_cache=None):
    execution = variant["execution"]
    options = variant.get("springConfig", {})
    runner = execution["type"]
    if not options and runner != "intellij" and "gradleBootJar" not in execution and (
            runner != "process" or Path(command[0]).stem.lower() != "java"):
        return None
    if runner not in ("compose", "process", "intellij"):
        raise RegistryError("springConfig requires a Compose, process or IntelliJ variant")
    module = _module(project, execution, working)
    working = working or _project_path(project, execution.get("workingDirectory", "."), "Spring working directory")
    roots = ([_project_path(project, item, "Spring resource root").resolve() for item in options["resourceRoots"]]
             if options else [(module / "src/main/resources").resolve()])
    if options and any(not root.is_relative_to(project) or not root.is_dir() for root in roots):
        raise RegistryError("Spring resourceRoots must be existing directories inside the checkout")
    roots = [root for root in roots if root.is_relative_to(project) and root.is_dir()]
    if not roots and not sources_override:
        return None
    sources = sources_override or options.get("sources", [])
    if not sources:
        sources = [candidate.relative_to(project).as_posix() for candidate in (module / "src/main/java", module / "src/main/kotlin")
                   if candidate.is_dir()]
    if runner == "compose":
        container = (compose_service or {}).get("environment") or {}
        if isinstance(container, list):
            container = dict((item.split("=", 1) + [None])[:2] for item in container)
        environment = {**container, **settings.env}
    if vdc is not None:
        environment = {**environment, "_COUPANG_VDC": vdc}
    supplied = dict(_flatten(settings.spring_properties))
    for option in [*settings.jvm_arguments(), *(command[1:] if runner == "process" else [])]:
        prefix = "-D" if option.startswith("-D") else "--"
        if option.startswith(prefix) and "=" in option:
            key, value = option[len(prefix):].split("=", 1)
            supplied[key] = value
    values, seen, issues, imports = {}, set(), [], []
    if vdc is not None and supplied.get("_COUPANG_VDC", vdc) != vdc:
        issues.append({"code": "spring_vdc_overridden", "property": "_COUPANG_VDC"})
    profiles, deferred, base_imports = [], [], {}

    def lookup(key, local=None):
        return _lookup(key, supplied, environment, values, local)

    def apply_document(document, path, index):
        name = path.relative_to(project).as_posix()
        activation = document.get("spring.config.activate.on-profile")
        if document.get("spring.config.activate.on-cloud-platform") or "spring.profiles" in document:
            issues.append({"code": "spring_activation_unverified", "source": name, "document": index})
            return
        if activation is not None:
            if not profiles:
                deferred.append((document, path, index))
                return
            if not isinstance(activation, str) or not _PROFILES.fullmatch(activation.strip()):
                issues.append({"code": "spring_activation_unverified", "source": name, "document": index})
                return
            if not set(map(str.strip, activation.split(","))).intersection(profiles):
                return
        values.update(document)
        if any(re.match(r"spring\.profiles\.(?:include|group)(?:$|[.\[])", prop) for prop in document):
            issues.append({"code": "spring_activation_unverified", "source": name, "document": index})
        if "spring.config.import" in document:
            resolve_imports(document["spring.config.import"], path, index, document)

    def visit(path, *, optional=False):
        path = path.resolve()
        if not path.is_relative_to(project):
            return "unverified"
        name = path.relative_to(project).as_posix()
        if path in seen:
            return "found"
        if not path.is_file():
            return "optional-missing" if optional else "missing"
        if len(seen) >= 256:
            return "unverified"
        seen.add(path)
        try:
            for index, document in enumerate(_documents(path), 1):
                apply_document(document, path, index)
        except (OSError, ValueError, yaml.YAMLError, RecursionError):
            issues.append({"code": "spring_config_unreadable", "source": name})
        return "found"

    additional_locations = []

    def resolve_imports(locations, source, index, local=None, *, additional=False):
        if not isinstance(locations, list):
            locations = locations.split(",") if isinstance(locations, str) else [locations]
        for number, raw in enumerate(locations, 1):
            entry = {"source": source.relative_to(project).as_posix() if source else None,
                     "document": index, "index": number}
            if additional:
                additional_locations.append(entry)
            else:
                imports.append(entry)
            if not isinstance(raw, str) or not raw.strip():
                entry["status"] = "unverified"
                continue
            raw = raw.strip()
            optional = raw.startswith("optional:")
            if "$(" in raw:
                issues.append({"code": "spring_import_placeholder_syntax", "source": entry["source"],
                               "document": index, "index": number, "hint": "Use ${KEY:default} for Spring imports."})
            if placeholders := sorted(set(_PLACEHOLDER_NAME.findall(raw))):
                entry["placeholders"] = placeholders
            location, missing = _expand(raw.removeprefix("optional:"), lambda key: lookup(key, local))
            entry["optional"] = optional
            if location is None:
                entry["status"] = "unresolved" if missing else "unverified"
                if missing:
                    entry["missingPlaceholders"] = missing
                continue
            if location.startswith("optional:"):
                optional = entry["optional"] = True
                location = location.removeprefix("optional:")
            if lookup("spring.config.on-not-found", local) == "ignore":
                optional = entry["optional"] = True
            which, colon, tail = location.partition(":")
            if additional and (which != "classpath" or not colon or ".." in Path(tail).parts
                               or any(char in tail for char in ";:$]\\")):
                entry["status"] = "unverified"
                continue
            if any(char in location for char in "*?[\x00") or (colon and which not in ("classpath", "file")):
                entry["status"] = "unverified"
                continue
            if which == "classpath" and colon:
                candidates = [root / tail.lstrip("/") for root in roots]
            elif which == "file" and colon:
                if runner == "compose":
                    entry["status"] = "unverified"
                    continue
                candidates = [working / tail]
            else:
                candidates = [(source.parent if source else working) / location]
            if candidates[0].suffix not in _FILE_TYPES:
                entry["status"] = "unverified"
                continue
            if additional:
                safe = [path for root, path in zip(roots, candidates) if path.resolve().is_relative_to(root)]
            else:
                safe = [path for path in candidates if path.resolve().is_relative_to(project)]
            if not safe:
                entry["status"] = "unverified"
                continue
            match = next((path for path in safe if path.is_file()), safe[0])
            entry["status"] = visit(match, optional=optional)
            if entry["status"] in ("missing", "optional-missing"):
                # Only display a computed path if the operator can reconstruct it from the
                # source and explicitly selected region. Other placeholders can be secrets.
                visible = "${" not in raw
                if not visible and vdc and "_COUPANG_VDC" in entry.get("placeholders", []):
                    reviewed, _ = _expand(raw.removeprefix("optional:"),
                                          lambda key: vdc if key == "_COUPANG_VDC" else None)
                    visible = reviewed == location
                if visible:
                    entry["file"] = match.relative_to(project).as_posix()
            if entry["status"] == "found":
                entry["file"] = match.resolve().relative_to(project).as_posix()
                if additional:
                    continue
                if profiles:
                    visit_profile_imports(match)
                else:
                    base_imports.setdefault(match, None)

    def visit_profile_imports(path):
        for profile in profiles:
            if not path.stem.endswith(f"-{profile}"):
                visit(path.with_name(f"{path.stem}-{profile}{path.suffix}"), optional=True)

    def selected_profiles(local, default):
        value = lookup("spring.profiles.active", local) or lookup("spring.profiles.default", local) or default
        if isinstance(value, str) and _PROFILES.fullmatch(value.strip()):
            return list(map(str.strip, value.split(",")))
        return []

    search = [path for root in roots for path in (root, root / "config")]
    if runner != "compose":
        search.extend((working, working / "config"))
    replaces_defaults = any(lookup(key) for key in ("spring.config.name", "spring.config.location"))
    for key in ("spring.config.name", "spring.config.location", "spring.application.json"):
        if lookup(key):
            issues.append({"code": "spring_config_source_unverified", "property": key})
    search = [] if replaces_defaults else list(dict.fromkeys(search))
    for path in search:
        for suffix in _FILE_TYPES:
            visit(path / f"application{suffix}", optional=True)
    profiles.extend(selected_profiles(None, "default"))
    if not profiles:
        issues.append({"code": "spring_activation_unverified"})
    if profiles:
        for path in base_imports:
            visit_profile_imports(path)
        for document, source, index in deferred:
            apply_document(document, source, index)
    for profile in profiles:
        for path in search:
            for suffix in _FILE_TYPES:
                visit(path / f"application-{profile}{suffix}", optional=True)
    if (location := _lookup("spring.config.import", supplied, environment, {})) is not None:
        resolve_imports(location, None, 0)
    additional = _lookup("spring.config.additional-location", supplied, environment, {})
    if additional:
        resolve_imports(additional, None, 0, additional=True)
    # Property sources contribute defaults for bean injection, after Config Data has loaded.
    property_sources = []
    defaults = {}

    def load_property_source(source, line, location, optional):
        entry = {"source": source.relative_to(project).as_posix(), "line": line,
                 "optional": optional, "status": "unverified"}
        property_sources.append(entry)
        if location is None:
            return
        expanded, _ = _expand(location, lookup)
        if not expanded or not expanded.startswith("classpath:"):
            return
        resource = expanded.removeprefix("classpath:").lstrip("/")
        if (not resource.endswith(".properties") or any(char in resource for char in "*?[]\\$:")
                or ".." in Path(resource).parts):
            return
        if "$" not in location:
            entry["resource"] = resource
        candidates = list(roots)
        for parent in source.parents:
            if parent == project:
                break
            if parent.name == "main" and parent.parent.name == "src":
                candidates.append(parent / "resources")
                break
        try:
            for root in dict.fromkeys(candidates):
                path = (root / resource).resolve()
                if not path.is_relative_to(root) or not path.is_relative_to(project):
                    return
                if path.is_file():
                    if "$" not in location:
                        entry["path"] = path.relative_to(project).as_posix()
                    documents = list(_documents(path))
                    for document in documents:
                        defaults.update(document)
                    entry["status"] = "found"
                    return
            entry["status"] = "optional-missing" if optional else "missing"
        except (OSError, ValueError, RuntimeError):
            return

    def value_lookup(key):
        value = lookup(key)
        return defaults.get(key) if value is None else value

    def missing_value(hit):
        value = value_lookup(hit["key"])
        if value is None:
            return not hit["hasDefault"]
        if isinstance(value, str) and "${" in value:
            resolved, missing = _expand(value, value_lookup)
            if resolved is None and not missing:
                issues.append({"code": "spring_value_unverified", "property": hit["key"]})
            return bool(missing)
        return False

    references = scan(project, sources, select=missing_value, cache=source_cache,
                      on_property_source=load_property_source) if sources else None
    if vdc is not None:
        if not seen and not any(item["status"] == "found" for item in property_sources):
            issues.append({"code": "spring_config_files_missing"})
        if not references or not references["filesScanned"]:
            issues.append({"code": "spring_sources_missing"})
    if references:
        issues.extend(references["issues"])
    locations = imports + additional_locations
    missing = [item for item in locations if item["status"] in ("missing", "unresolved") and not item["optional"]]
    missing.extend(item for item in property_sources if item["status"] == "missing")
    partial = bool(issues or any(item["status"] in ("unverified", "unresolved") for item in locations + property_sources))
    strict = options.get("requireValueKeys", False) or vdc is not None
    blocked = bool(missing or strict and (partial or not references or references["referenceCount"]))
    return {"status": "blocked" if blocked else "partial" if partial else "checked", "imports": imports,
            "issues": issues, "configFiles": sorted(path.relative_to(project).as_posix() for path in seen),
            "additionalLocations": additional_locations, "propertySources": property_sources,
            "missingValueReferences": references}
