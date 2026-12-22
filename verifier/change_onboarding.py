"""Draft a Gradle verification policy from source evidence without running builds."""
import os
from pathlib import Path, PurePosixPath
import re
import shutil

from injector_core.runtime import _java_version

from .change_budget import VerificationError
from .change_checkout import _git_toplevel, _paths, _relative, git


def _gradle_runtime(build):
    home = os.environ.get("JAVA_HOME")
    java = str(Path(home) / "bin" / ("java.exe" if os.name == "nt" else "java")) if home else shutil.which("java")
    properties = build / "gradle/wrapper/gradle-wrapper.properties"
    version = None
    if properties.is_file():
        match = re.search(r"(?m)^\s*distributionUrl\s*=.*?/gradle-([\w.-]+)-(?:bin|all)\.zip\s*$",
                          properties.read_text(encoding="latin-1"))
        version = match[1] if match else None
    return {"wrapperVersion": version, "javaSource": "JAVA_HOME" if home else "PATH",
            "javaExecutable": java, "javaMajor": _java_version(java) if java else None}


def _gradle_task(project, build, module):
    if module == build:
        return ":test"
    name = ":".join(module.relative_to(build).parts)
    for filename in ("settings.gradle", "settings.gradle.kts"):
        path = project / build / filename
        if not path.is_file():
            continue
        settings = path.read_text(encoding="utf-8-sig")
        if re.search(r"\b(?:projectDir|includeFlat|apply)\b", settings):
            return None
        for literal in re.finditer(r"^[ \t]*include(?:[ \t]*\(([^()]*)\)|[ \t]+([^\r\n]*?))"
                                   r"[ \t]*;?[ \t]*(?://[^\r\n]*)?$", settings, re.MULTILINE):
            arguments = literal[1] if literal[1] is not None else literal[2]
            entries = arguments.strip().removesuffix(",").split(",")
            names = []
            for entry in entries:
                value = re.fullmatch(r"""\s*(['"])(:?[\w:.-]+)\1\s*""", entry)
                if value is None:
                    break
                names.append(value[2].lstrip(":"))
            else:
                if name in names:
                    return f":{name}:test"
    return None


def draft_policy(project, build_root=None, *, task=None):
    requested = project.resolve(strict=True)
    project = _git_toplevel(requested)
    focus = PurePosixPath(requested.relative_to(project).as_posix())
    files = _paths(git(project, "ls-files", "--cached", "--others", "--exclude-standard", "-z"))
    wrappers = {"gradlew": "posix", "gradlew.bat": "windows"}
    roots = {}
    for name in sorted(files):
        path = PurePosixPath(name)
        platform = wrappers.get(path.name)
        if platform and (project / name).is_file():
            roots.setdefault(path.parent, {})[platform] = name
    directories = sorted(roots, key=lambda path: (-len(path.parts), str(path)))
    root = _relative(build_root).as_posix() if build_root else None
    if root is not None and PurePosixPath(root) not in roots:
        raise VerificationError(f"Select --build-root relative to '{project}' with a Gradle wrapper")
    if root is not None:
        matches = [PurePosixPath(root)]
    elif focus in roots and focus != PurePosixPath("."):
        matches = [focus]
    elif focus != PurePosixPath("."):
        nested = [path for path in directories if path.is_relative_to(focus)]
        enclosing = next((path for path in directories if focus.is_relative_to(path)), None)
        matches = nested or ([enclosing] if enclosing is not None else [])
    else:
        matches = directories
    if len(matches) == 1:
        root = str(matches[0])
    report = {"schemaVersion": 1, "state": "review_required", "project": str(project),
              "requestedProject": str(requested), "buildRoots": sorted(map(str, matches))[:8],
              "buildRootCount": len(matches), "buildRoot": root}
    if root is None:
        report["reason"] = ("Use --build-root relative to the Git checkout or pass a service directory as --project"
                            if roots else "No Gradle wrapper found")
        return report

    selected = PurePosixPath(root)
    scoped = focus != selected and focus.is_relative_to(selected)
    tests = {}
    for name in sorted(files):
        path = PurePosixPath(name)
        if path.suffix not in {".java", ".kt", ".groovy", ".scala"} or not path.is_relative_to(selected):
            continue
        owner = next(directory for directory in directories if path.is_relative_to(directory))
        if owner != selected:
            continue
        match = next((index for index in range(len(selected.parts), len(path.parts) - 2)
                      if path.parts[index:index + 2] == ("src", "test")), None)
        if match is not None and (project / name).is_file():
            module = PurePosixPath(*path.parts[:match])
            if scoped and not (module.is_relative_to(focus) or focus.is_relative_to(module) and path.is_relative_to(focus)):
                continue
            tests.setdefault(str(module), []).append(name)
    report["testSources"] = [{"directory": directory, "count": len(paths), "examples": paths[:3]}
                             for directory, paths in sorted(tests.items())]
    if not tests:
        report["reason"] = "No conventional test sources found in the selected scope"
        return report

    if task is not None and (not scoped or not re.fullmatch(r"(?::[\w.-]+)+", task)):
        raise VerificationError("Use --task with a qualified Gradle task and a service directory inside the build")
    if scoped and len(tests) != 1:
        report["reason"] = "Select one service directory to draft a scoped Gradle policy"
        return report
    if scoped:
        module = PurePosixPath(next(iter(tests)))
        task = task or _gradle_task(project, selected, module)
        if task is None:
            report["reason"] = "Confirm the service's Gradle task and pass its qualified name with --task"
            return report
    else:
        task = "test"
    report["testTask"] = task
    options = ["-p", root] if root != "." else []
    command = {}
    for platform, wrapper in roots[selected].items():
        executable = f"./{wrapper}" if platform == "posix" else wrapper
        command[platform] = [executable, *options, task, "--no-daemon", "--rerun-tasks", "--no-build-cache"]
    report["draftPolicy"] = {"schemaVersion": 1, "checks": [{
        "id": "gradle-tests", "kind": "test", "command": command, "timeoutSeconds": 600,
        "reports": [(PurePosixPath(path) / "build/test-results/test/TEST-*.xml").as_posix() for path in sorted(tests)],
    }]}
    report["gradleRuntime"] = _gradle_runtime(project / selected)
    report["review"] = ["Confirm test tasks and XML locations for the listed modules.",
                        "Verify the reported Java matches the project's requirements. Set JAVA_HOME in the shell "
                        "or broker and include it in environmentInputs when the policy requires a pinned JDK.",
                        "Review module dependencies before enabling affected selection.",
                        "Bind behavior claims only after checking what the tests assert."]
    return report
