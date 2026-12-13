"""Draft a Gradle verification policy from source evidence without running builds."""
from pathlib import PurePosixPath

from .change_verification import VerificationError, _git_toplevel, _paths, _relative, git


def draft_policy(project, build_root=None):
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
            tests.setdefault(str(module), []).append(name)
    report["testSources"] = [{"directory": directory, "count": len(paths), "examples": paths[:3]}
                             for directory, paths in sorted(tests.items())]
    if not tests:
        report["reason"] = "No conventional test sources found for this build"
        return report

    options = ["-p", root] if root != "." else []
    command = {}
    for platform, wrapper in roots[selected].items():
        executable = f"./{wrapper}" if platform == "posix" else wrapper
        command[platform] = [executable, *options, "test", "--no-daemon", "--rerun-tasks", "--no-build-cache"]
    report["draftPolicy"] = {"schemaVersion": 1, "checks": [{
        "id": "gradle-tests", "kind": "test", "command": command, "timeoutSeconds": 600,
        "reports": [(PurePosixPath(path) / "build/test-results/test/TEST-*.xml").as_posix() for path in sorted(tests)],
    }]}
    report["review"] = ["Confirm test tasks and XML locations for the listed modules.",
                        "Review module dependencies before enabling affected selection.",
                        "Bind behavior claims only after checking what the tests assert."]
    return report
