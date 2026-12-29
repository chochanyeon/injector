"""Find literal Spring placeholder references before a JVM launch."""
import os
from collections import Counter
from pathlib import Path
import re

from .registry import RegistryError, _project_path


_SOURCE_TYPES = {".java", ".kt"}
_SKIP_DIRS = {".git", ".gradle", ".idea", ".local", "build", "node_modules", "out", "target"}
_TOKEN = re.compile(
    r'''//[^\n]*|/\*.*?\*/|""".*?"""'''
    r'''|@(?:org\.springframework\.context\.annotation\.)?PropertySource\s*\((?P<args>(?:"(?:\\.|[^"\\])*"|[^()"])*?)\)'''
    r'''|@(?:\w+:)?(?:org\.springframework\.beans\.factory\.annotation\.)?Value\s*\(\s*'''
    r'''(?:value\s*=\s*)?(?P<value>"(?:\\.|[^"\\])*")'''
    r'''|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*' ''', re.DOTALL | re.VERBOSE,
)
_KEY = re.compile(r"\$\{([A-Za-z0-9_.-]+)([}:])")
_BRACE = re.compile(r"\$\{|}")
_READ_LIMIT = 1024 * 1024
_OUTPUT_LIMIT = 200
_CATEGORIES = ("vdc-kr-default", "required", "other-default")


def _references(source, *, inventory=False, declarations=None):
    for token in _TOKEN.finditer(source):
        if declarations is not None and token["args"] is not None:
            line = source.count("\n", 0, token.start()) + 1
            declarations.extend(_property_sources(token["args"], line))
        value = token["value"]
        if value is None:
            continue
        depth = 0
        hit = default_at = None
        for brace in _BRACE.finditer(value):
            if brace[0] == "}":
                depth = max(0, depth - 1)
                if depth == 0 and hit is not None:
                    if inventory:
                        fallback = value[default_at:brace.start()] if default_at is not None else None
                        hit["category"] = ("required" if fallback is None else "vdc-kr-default"
                                           if fallback == "VDC_KR" else "other-default")
                    yield hit
                    hit = default_at = None
                continue
            if depth == 0 and (key := _KEY.match(value, brace.start())):
                line = source.count("\n", 0, token.start("value") + brace.start()) + 1
                hit = {"line": line, "key": key[1], "hasDefault": key[2] == ":"}
                default_at = key.end() if key[2] == ":" else None
            depth += 1


def _property_sources(args, line):
    optional = bool(re.search(r'\bignoreResourceNotFound\s*=\s*true\b', args))
    value = re.search(r'(?:^|,)\s*(?:value\s*=\s*)?((?:[{[]\s*)?"(?:\\.|[^"\\])*"'
                      r'(?:\s*,\s*"(?:\\.|[^"\\])*")*\s*,?\s*[}\]]?)\s*(?=,|$)', args)
    if not value or re.search(r'\b(?:encoding|factory)\s*=', args):
        yield line, None, optional
        return
    for item in re.findall(r'"((?:\\.|[^"\\])*)"', value[1]):
        yield line, item.replace(r'\$', '$'), optional


def scan(project, sources, *, select=None, inventory=False, cache=None, on_property_source=None):
    root = Path(project).resolve()
    scopes = [_project_path(root, source, "Spring source path").resolve() for source in sources]
    if not scopes or any(not (path.is_dir() or path.is_file() and path.suffix in _SOURCE_TYPES) for path in scopes):
        raise RegistryError("Select existing Java or Kotlin source files or directories inside the checkout")
    files, issues, matches = set(), [], []
    count = 0
    categories = Counter()
    keys_by_scope = {}
    pending = []

    def read(path, scope_keys):
        if path.suffix not in _SOURCE_TYPES or path in files or path.is_symlink() or not path.is_file():
            return
        files.add(path)
        name = path.relative_to(root).as_posix()
        cache_key = (path, inventory, on_property_source is not None)
        if cache is not None and cache_key in cache:
            hits, declarations = cache[cache_key]
        else:
            with path.open("rb") as stream:
                content = stream.read(_READ_LIMIT + 1)
            hits, declarations = None, []
            if len(content) <= _READ_LIMIT:
                hits = _references(content.decode("utf-8-sig", errors="replace"), inventory=inventory,
                                   declarations=declarations if on_property_source else None)
                if cache is not None or on_property_source:
                    hits = list(hits)
            if cache is not None:
                cache[cache_key] = hits, declarations
        if hits is None:
            issues.append({"code": "source_too_large", "path": name})
            return
        if on_property_source:
            for declaration in declarations:
                on_property_source(path, *declaration)
            pending.append((name, hits, scope_keys))
        else:
            collect(name, hits, scope_keys)

    def collect(name, hits, scope_keys):
        nonlocal count
        for hit in hits:
            if select is not None and not select(hit):
                continue
            count += 1
            if inventory:
                categories[hit["category"]] += 1
                scope_keys[hit["category"]][hit["key"]] += 1
            if len(matches) < _OUTPUT_LIMIT:
                matches.append({"path": name, **hit})

    def walk_error(error):
        raise error

    for scope in scopes:
        scope_keys = None
        if inventory:
            scope_keys = keys_by_scope.setdefault(scope.relative_to(root).as_posix(), {
                name: Counter() for name in _CATEGORIES
            })
        if scope.is_file():
            read(scope, scope_keys)
        else:
            for path, directories, names in os.walk(scope, onerror=walk_error):
                directory = Path(path)
                directories[:] = sorted(name for name in directories if name not in _SKIP_DIRS
                                        and (name != "test" or directory.name != "src")
                                        and (directory / name).resolve() == directory / name)
                for name in sorted(names):
                    read(directory / name, scope_keys)
    for name, hits, scope_keys in pending:
        collect(name, hits, scope_keys)
    result = {"scopes": [path.relative_to(root).as_posix() for path in scopes], "filesScanned": len(files),
              "references": matches, "referenceCount": count, "issues": issues, "truncated": count > len(matches)}
    if inventory:
        result["counts"] = {name: categories[name] for name in _CATEGORIES}
        result["keysByScope"] = keys_by_scope
    return result
