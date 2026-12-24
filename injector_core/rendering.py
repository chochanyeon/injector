"""Generate local Spring configuration and an IntelliJ Application config."""
from dataclasses import dataclass, field
from hashlib import sha256
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET

import yaml

from .registry import RegistryError, _project_path, partitioned_runtime_directory, registry_path, runtime_directory
from .resolution import ResolvedSettings, _spring_leaves, resolve_node, selected_variant


SPRING_LOCATION = "spring.config.additional-location"


def validate_spring_config(settings, environment, arguments=()):
    if not settings.spring_properties:
        return
    managed = (SPRING_LOCATION, "spring.application.json")
    active = {argument.split("=", 1)[0] for argument in arguments}

    def shadows(key):
        env_key = key.replace(".", "_").upper()
        return (key in settings.vm_properties or env_key.replace("-", "") in environment
                or env_key.replace("-", "_") in environment or "-D" + key in active or "--" + key in active)

    if any(shadows(key) for key in managed):
        raise RegistryError("generated Spring YAML conflicts with an existing location or application JSON setting")
    spring_names = [name for key, value in settings.spring_properties.items() for name in _spring_leaves(value, key)]
    if any(name.startswith("spring.config.") or name in ("spring.profiles.active", "spring.profiles.default", "spring.profiles.include")
           for name in spring_names):
        raise RegistryError("Spring bootstrap settings must use VM properties or environment")
    injected = (key for key in settings.spring_properties if "/injections/" in settings.origins["springProperties"][key])
    if any("-D" + key in active or "--" + key in active for key in spring_names) or any(shadows(key) for key in injected):
        raise RegistryError("generated Spring YAML conflicts with a command argument or injected environment property")


def spring_yaml(settings):
    return yaml.safe_dump(settings.spring_properties, allow_unicode=True, sort_keys=False).encode("utf-8")


@dataclass
class RenderedConfig:
    yaml_path: Path | None
    run_path: Path
    run_name: str
    run_in_project: bool
    settings: ResolvedSettings = field(repr=False)
    fingerprint: str = field(repr=False)
    spring_fingerprint: str | None = field(repr=False)

    def describe(self):
        return {"springConfig": str(self.yaml_path) if self.yaml_path else None, "runConfiguration": str(self.run_path),
                "settings": self.settings.describe()}


def _artifact_path(root, path):
    resolved = path.resolve()
    # Windows can retain the extended path prefix if the file was created
    # or replaced between realpath's two lookups. Recheck containment.
    if os.name == "nt" and not resolved.is_relative_to(root) and resolved.drive.startswith("\\\\?\\"):
        resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise RegistryError("generated configuration path escapes the project")
    for part in (path, *path.parents):
        if part == root:
            break
        if part.is_symlink():
            raise RegistryError("generated configuration path must not be a symbolic link")


def render_node(data, project, profile_name, node_id, environ=None, *, allow_plain=False, registry=None):
    """Create owned artifacts only; never change source YAML or launch an app."""
    result, write = plan_render(data, project, profile_name, node_id, environ, allow_plain=allow_plain, registry=registry)
    write()
    return result


def _replace_file(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            os.replace(temporary, path)
        finally:
            handle.close()
            temporary.unlink(missing_ok=True)


def _existing_run_configuration(path):
    if path.is_symlink():
        raise RegistryError("IntelliJ configuration destination must not be a symbolic link")
    if not path.exists():
        return None, None
    if not path.is_file():
        raise RegistryError("IntelliJ configuration destination must be an XML file")
    try:
        content = path.read_bytes()
        root = ET.fromstring(content)
    except (ET.ParseError, OSError) as error:
        raise RegistryError("cannot read the existing IntelliJ configuration XML") from error
    if (root.tag != "component" or root.get("name") != "ProjectRunConfigurationManager"
            or len(root) != 1 or root[0].tag != "configuration" or not root[0].get("name")):
        raise RegistryError("selected XML must contain a single IntelliJ run configuration")
    return root[0].get("name"), sha256(content).digest()


def intellij_project_directory(root, execution):
    application = _project_path(root, execution["projectPath"], "IntelliJ projectPath").resolve()
    if not application.is_dir():
        raise RegistryError("IntelliJ projectPath must be an existing directory inside the project")
    return application


def run_configuration_path(application, value):
    requested = Path(value)
    if requested.suffix.lower() != ".xml" or (requested.anchor and not requested.is_absolute()):
        raise RegistryError("select an absolute or project-relative IntelliJ XML file path")
    destination = application / requested
    return destination.parent.resolve() / destination.name


def plan_render(data, project, profile_name, node_id, environ=None, *, allow_plain=False, registry=None,
                run_config_path=None, storage_directory=None):
    """Validate and serialize the artifacts before touching an existing configuration."""
    settings = resolve_node(data, profile_name, node_id, environ, defer_spring_env=True)
    nodes = {node["id"]: node for node in data["nodes"]}
    _, variant = selected_variant(nodes, data["profiles"][profile_name], node_id)
    execution = variant["execution"]
    if execution["type"] != "intellij":
        raise RegistryError("Spring rendering currently requires an IntelliJ execution definition")
    if not settings.spring_properties and not allow_plain:
        raise RegistryError("Spring rendering requires springProperties")
    if any(" via environment/" in source for channel in ("env", "vmProperties")
           for source in settings.origins[channel].values()):
        raise RegistryError("render cannot persist environment references in env or VM properties; use runtime injection")
    validate_spring_config(settings, settings.env)

    root = Path(project).resolve()
    application = intellij_project_directory(root, execution)
    working_directory = "$PROJECT_DIR$"
    if "workingDirectory" in execution:
        working = _project_path(root, execution["workingDirectory"], "IntelliJ workingDirectory").resolve()
        if not working.is_dir():
            raise RegistryError("IntelliJ workingDirectory must be an existing directory inside the checkout")
        if working != application:
            working_directory += "/" + Path(os.path.relpath(working, application)).as_posix()
    if storage_directory is None and run_config_path is None and "runConfigPath" in execution:
        run_config_path = _project_path(application, execution["runConfigPath"], "IntelliJ runConfigPath")
        _artifact_path(application, run_config_path)
    path = registry_path(root, registry)
    directory = (storage_directory if storage_directory is not None else
                 partitioned_runtime_directory(root, path) if registry is not None else runtime_directory(root))
    storage = storage_directory if storage_directory is not None else path.parent
    yaml_path = directory / profile_name / node_id / "spring-overrides.yml"
    run_folder = directory / ".run" if registry is not None or storage_directory is not None else application / ".run"
    run_name = f"Injector-{profile_name}-{node_id}"
    existing_revision = None
    if run_config_path is None:
        run_path = run_folder / f"{run_name}.run.xml"
    else:
        run_path = run_configuration_path(application, run_config_path)
        existing_name, existing_revision = _existing_run_configuration(run_path)
        run_name = existing_name or run_name
    _artifact_path(storage, yaml_path)
    if run_config_path is None:
        _artifact_path(storage, run_path)
    if settings.spring_properties:
        settings.vm_properties[SPRING_LOCATION] = yaml_path.as_uri()
        settings.origins["vmProperties"][SPRING_LOCATION] = "generated/spring-overrides.yml"
    else:
        yaml_path = None

    component = ET.Element("component", name="ProjectRunConfigurationManager")
    run = ET.SubElement(component, "configuration", default="false", name=run_name,
                        type="Application", factoryName="Application")
    ET.SubElement(run, "option", name="MAIN_CLASS_NAME", value=execution["mainClass"])
    ET.SubElement(run, "module", name=execution["module"])
    arguments = " ".join('"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'
                         for value in settings.jvm_arguments())
    ET.SubElement(run, "option", name="VM_PARAMETERS", value=arguments)
    ET.SubElement(run, "option", name="WORKING_DIRECTORY", value=working_directory)
    envs = ET.SubElement(run, "envs")
    for key, value in settings.env.items():
        ET.SubElement(envs, "env", name=key, value=value)
    method = ET.SubElement(run, "method", v="2")
    ET.SubElement(method, "option", name="Make", enabled="true")
    ET.indent(component)
    xml = ET.tostring(component, encoding="utf-8", xml_declaration=True)
    content = spring_yaml(settings)

    def write():
        try:
            if run_config_path is None:
                _artifact_path(storage, run_path)
            if yaml_path:
                _artifact_path(storage, yaml_path)
                previous = yaml_path.read_bytes() if yaml_path.exists() else None
                _replace_file(yaml_path, content)
            try:
                if run_config_path is not None and (run_path.parent.resolve() != run_path.parent
                        or _existing_run_configuration(run_path)[1] != existing_revision):
                    raise RegistryError("the selected IntelliJ configuration changed during preparation")
                _replace_file(run_path, xml)
            except (OSError, RegistryError):
                if yaml_path:
                    if previous is None:
                        yaml_path.unlink()
                    else:
                        _replace_file(yaml_path, previous)
                raise
        except OSError as error:
            raise RegistryError("cannot write the generated IntelliJ XML or Spring YAML") from error

    payload = xml + b"\0" + content
    if "runConfigPath" in execution:
        payload += b"\0" + str(run_path).encode("utf-8")
    fingerprint = sha256(payload).hexdigest()
    return RenderedConfig(yaml_path, run_path, run_name, run_path.is_relative_to(application), settings, fingerprint,
                          sha256(content).hexdigest() if yaml_path else None), write
