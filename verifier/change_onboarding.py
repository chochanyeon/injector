"""Draft a Gradle verification policy from source evidence without running builds."""
import os
from pathlib import Path, PurePosixPath

from .change_verification import VerificationError, _paths, _relative, git


def draft_policy(project, build_root=None):
    project = project.resolve(strict=True)
    if project != Path(os.fsdecode(git(project, "rev-parse", "--show-toplevel").strip())).resolve():
        raise VerificationError("Select a Git checkout root")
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
        raise VerificationError("Select a build root with a Gradle wrapper")
    if root is None and len(roots) == 1:
        root = str(directories[0])
    report = {"schemaVersion": 1, "state": "review_required", "project": str(project),
              "buildRoots": sorted(map(str, roots)), "buildRoot": root}
    if root is None:
        report["reason"] = "Select a Gradle build root" if roots else "No Gradle wrapper found"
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
