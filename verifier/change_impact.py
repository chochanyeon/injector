"""Explain check recommendations from Git paths and reviewed dependencies."""


def validate_impact(modules, checks, relative, strings):
    if not isinstance(modules, dict):
        raise ValueError("modules must map module IDs to their directories and dependencies")
    paths = set()
    for name, module in modules.items():
        if not name or not isinstance(module, dict):
            raise ValueError("Each module needs an ID and a definition")
        path = relative(module.get("path")).as_posix()
        if path == "." or path in paths:
            raise ValueError(f"{name}: use a distinct module subdirectory")
        paths.add(path)
        module["path"] = path
        depends_on = module.get("dependsOn", [])
        if not isinstance(depends_on, list) or (depends_on and not strings(depends_on)):
            raise ValueError(f"{name}: dependsOn must list module IDs")
        if name in depends_on or set(depends_on) - modules.keys():
            raise ValueError(f"{name}: dependsOn must name other configured modules")
    for check in checks:
        if "modules" in check and (not strings(check["modules"]) or set(check["modules"]) - modules.keys()):
            raise ValueError(f"{check['id']}: modules must list configured module IDs")
        if "paths" in check:
            if not strings(check["paths"]):
                raise ValueError(f"{check['id']}: paths must list files or directories")
            check["paths"] = [relative(path).as_posix() for path in check["paths"]]


def _covers(path, scope):
    return scope == "." or path == scope or path.startswith(scope + "/")


def recommend(paths, modules, checks, required, *, has_base):
    covered_modules = {name for check in checks for name in check.get("modules", [])}
    stack = list(covered_modules)
    while stack:
        for dependency in modules[stack.pop()].get("dependsOn", []):
            if dependency not in covered_modules:
                covered_modules.add(dependency)
                stack.append(dependency)
    direct = {}
    path_matches = {}
    uncovered = []
    for path in sorted(paths):
        owners = [name for name, item in modules.items() if _covers(path, item["path"])]
        owner = max(owners, key=lambda name: len(modules[name]["path"]), default=None)
        if owner is not None:
            direct.setdefault(owner, []).append(path)
        matched = [check["id"] for check in checks if any(_covers(path, scope) for scope in check.get("paths", []))]
        for name in matched:
            path_matches.setdefault(name, []).append(path)
        if owner not in covered_modules and not matched:
            uncovered.append(path)

    consumers = {}
    for name, item in modules.items():
        for dependency in item.get("dependsOn", []):
            consumers.setdefault(dependency, []).append(name)
    affected = {name: [name] for name in direct}
    queue = list(affected)
    for dependency in queue:
        for consumer in consumers.get(dependency, []):
            if consumer not in affected:
                affected[consumer] = [*affected[dependency], consumer]
                queue.append(consumer)

    fallback = ("baseline_unavailable" if not has_base else "no_changed_paths" if not paths
                else "unmapped_paths" if uncovered else None)
    recommendations = []
    for check in checks:
        name = check["id"]
        reasons = []
        if fallback:
            reasons.append({"code": fallback})
        if not (check.get("paths") or check.get("modules")):
            reasons.append({"code": "global_check"})
        if name in required:
            reasons.append({"code": "required_by_claim"})
        if name in path_matches:
            reasons.append({"code": "path_match", "paths": path_matches[name]})
        for module in check.get("modules", []):
            if module in affected:
                chain = affected[module]
                reasons.append({"code": "affected_module", "dependencyChain": chain, "paths": direct[chain[0]]})
        if reasons:
            recommendations.append({"id": name, "reasons": reasons})
    if not recommendations:
        fallback = "no_matching_checks"
        recommendations = [{"id": check["id"], "reasons": [{"code": fallback}]} for check in checks]
    return {"changedPaths": sorted(paths), "affectedModules": sorted(affected), "unmappedPaths": uncovered,
            "fallback": fallback, "recommendedChecks": recommendations}
