"""Loopback-only control surface for the same runtime used by the CLI."""
import json
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import secrets
import threading
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, build_opener
import webbrowser

from .folder_picker import choose_project_folder, choose_registry_file, choose_run_configuration_file, choose_suite_file
from .loopback import LoopbackHTTPServer
from .observation_contract import MAX_OBSERVATION_BYTES, decode_document
from .registry import RegistryError, _parse_json, registry_path, source_project
from .registry_completion import complete_registry
from .registry_editor import MAX_BYTES, RegistryConflict, open_registry, save_registry, validate_registry
from .rendering import _artifact_path, _replace_file, intellij_project_directory, run_configuration_path
from .resolution import selected_variant
from .runtime import (check_requirements, container_status, parse_variants, prepare, project_info,
                      running_containers, select_plan, stop)

ASSETS = Path(__file__).resolve().parent / "web"
REGISTRIES = ASSETS.parent.parent / "registries"
WEB_SELECTION = ASSETS.parent.parent / ".local" / "web-selection.json"
VERIFICATION_RUNS = ASSETS.parent.parent / ".local" / "verification"


def _run_config_options(body):
    path = body.get("runConfigPath", "")
    if not isinstance(path, str) or "\x00" in path:
        raise RegistryError("runConfigPath must be an XML file path")
    return {"run_config_path": path.strip()} if path.strip() else {}


def _selection_path(path):
    checkout = path.parent.parent
    root = checkout.resolve()
    destination = root / path.relative_to(checkout)
    _artifact_path(root, destination)
    return destination


class Control:
    def __init__(self, project, registry, selection_file, restore_selection):
        self.startup_selection = {"project": str(Path(project).resolve()),
                                  "registry": str(registry_path(project, registry)) if registry is not None else ""}
        self.selection = self.startup_selection
        self.selection_file = selection_file
        self.selection_notice = None
        if selection_file is not None and restore_selection:
            try:
                saved = json.loads(_selection_path(selection_file).read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    source, settings = saved.get("project"), saved.get("registry")
                    if (isinstance(source, str) and Path(source).is_absolute() and "\x00" not in source
                            and isinstance(settings, str) and "\x00" not in settings
                            and (not settings or Path(settings).is_absolute())):
                        self.selection = {"project": source, "registry": settings}
            except (OSError, ValueError, RuntimeError):
                pass
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.picker_lock = threading.Lock()
        self.job = {"status": "idle", "events": []}
        self.shutting_down = False
        self.current_selection()

    def current_selection(self):
        with self.lock:
            selected = self.selection
            if selected != self.startup_selection:
                source, settings = selected["project"], selected["registry"]
                try:
                    available = Path(source).is_dir() and registry_path(source, settings or None).is_file()
                except (OSError, RuntimeError):
                    available = False
                if not available:
                    self.selection = self.startup_selection
                    self.selection_notice = "저장된 프로젝트 또는 Registry가 사라져 시작 경로를 사용합니다."
            return self.selection, self.selection_notice

    def _require_running_server(self):
        if self.shutting_down:
            raise RegistryConflict("Injector 서버를 종료하는 중입니다.")

    def request_shutdown(self):
        with self.lock:
            self._require_running_server()
            if self.job["status"] == "running":
                raise RegistryConflict("실행 중인 작업이 끝난 뒤 서버를 종료하세요.")
            if self.picker_lock.locked():
                raise RegistryConflict("파일 또는 폴더 선택 창을 닫은 뒤 서버를 종료하세요.")
            self.shutting_down = True

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.job))

    def load_project(self, body):
        project = body.get("project", "")
        if not isinstance(project, str):
            raise RegistryError("project path must be a string")
        result = project_info(project.strip(), registry=self.registry_for(body),
                              prefer_registry=body.get("preferRegistryProject") is True)
        with self.lock:
            self._require_running_server()
            self.selection = {key: result[key] for key in ("project", "registry")}
            self.selection_notice = None
            if self.selection_file is not None:
                try:
                    _replace_file(_selection_path(self.selection_file),
                                  json.dumps(self.selection, ensure_ascii=False).encode("utf-8"))
                except (OSError, ValueError, RuntimeError):
                    result["remembered"] = False
        return result

    def pick_project(self, body):
        initial = body.get("project", "")
        if not isinstance(initial, str):
            raise RegistryError("project path must be a string")
        kind = body.get("kind", "project")
        if kind not in ("project", "registry", "suite", "run-config"):
            raise RegistryError("unknown picker kind")
        with self.lock:
            self._require_running_server()
            if not self.picker_lock.acquire(blocking=False):
                raise RegistryConflict("선택 창이 이미 열려 있습니다.")
        try:
            if kind == "run-config":
                return {"project": self.pick_run_configuration(body)}
            default = self.selection["project"]
            if kind == "registry":
                default = self.selection["registry"] or str(REGISTRIES if REGISTRIES.is_dir() else REGISTRIES.parent)
            picker = {"project": choose_project_folder, "registry": choose_registry_file, "suite": choose_suite_file}[kind]
            selected = picker(initial.strip() or default)
            if selected is None:
                return {"project": None}
            if kind != "project":
                file = Path(selected)
                if not file.is_file() or file.is_symlink():
                    raise RegistryError("기존 파일을 선택하세요.")
                return {"project": str(file.resolve())}
            folder = Path(selected).resolve()
            if not folder.is_dir():
                raise RegistryError("기존 폴더를 선택하세요.")
            return {"project": str(folder)}
        finally:
            self.picker_lock.release()

    def pick_run_configuration(self, body):
        project, target, profile = (body.get(key) for key in ("project", "target", "profile"))
        if not all(isinstance(value, str) and value.strip() for value in (project, target, profile)):
            raise RegistryError("select an IntelliJ target first")
        root = Path(project).resolve()
        data, _ = select_plan(root, target, profile, variants=body.get("variants"), registry=self.registry_for(body))
        nodes = {node["id"]: node for node in data["nodes"]}
        _, variant = selected_variant(nodes, data["profiles"][profile], target)
        execution = variant["execution"]
        if execution["type"] != "intellij":
            raise RegistryError("select an IntelliJ target first")
        application = intellij_project_directory(root, execution)
        initial = application / ".idea" / "runConfigurations" / f"Injector-{profile}-{target}.xml"
        if current := _run_config_options(body).get("run_config_path", execution.get("runConfigPath")):
            try:
                initial = run_configuration_path(application, current)
            except (RegistryError, OSError, RuntimeError):
                pass
        selected = choose_run_configuration_file(initial)
        if selected is None:
            return None
        path = run_configuration_path(application, selected)
        if path.is_dir() or path.is_symlink():
            raise RegistryError("IntelliJ configuration destination must be an XML file")
        return str(path)

    def registry_for(self, body):
        registry = body.get("registry", self.selection["registry"])
        if not isinstance(registry, str):
            raise RegistryError("registry path must be a string")
        return registry.strip() or None

    def edit_registry(self, action, body):
        project = body.get("project")
        if not isinstance(project, str) or not project.strip():
            raise RegistryError("project path is required")
        filename = body.get("file")
        if filename is not None and not isinstance(filename, str):
            raise RegistryError("registry file must be a string")
        registry = self.registry_for(body)
        if action == "open":
            return open_registry(project, filename, registry=registry)
        text = body.get("text")
        if not isinstance(text, str):
            raise RegistryError("registry text is required")
        if action == "complete":
            edit = body.get("edit")
            if edit is not None and not isinstance(edit, dict):
                raise RegistryError("select a registry completion")
            return complete_registry(project, text, filename, edit, registry=registry)
        if action == "validate":
            return validate_registry(project, text, filename, registry=registry)
        revision = body.get("revision")
        if not isinstance(revision, str):
            raise RegistryError("open the registry before saving")
        with self.lock:
            self._require_running_server()
            if self.job["status"] == "running":
                raise RegistryConflict("wait for the running job before saving")
            return save_registry(project, text, revision, filename, registry=registry)

    def suite_inputs(self, body):
        keys = ("suite", "project", "candidate")
        if not all(isinstance(body.get(key), str) and body[key].strip() and "\x00" not in body[key] for key in keys):
            raise RegistryError("스위트 파일과 기준·후보 워크트리 경로를 입력하세요.")
        return tuple(Path(body[key]).resolve() for key in keys)

    def start(self, action, body):
        registry = self.registry_for(body)
        project = body.get("project", "" if "registry" in body else self.selection["project"])
        if not isinstance(project, str) or (not project.strip() and registry is None):
            raise RegistryError("select a project folder or registry file")
        project = source_project(project.strip(), registry=registry)
        if action == "prepare" and not all(isinstance(body.get(key), str) for key in ("target", "profile")):
            raise RegistryError("target and profile are required")
        run_config_options = _run_config_options(body) if action == "prepare" else {}
        if action == "suite":
            suite_inputs = self.suite_inputs(body)
            destination = VERIFICATION_RUNS / secrets.token_hex(8)
            _artifact_path(ASSETS.parent.parent, destination / "report.json")
        context = {"project": str(Path(project).resolve()),
                   "registry": str(registry_path(project, registry)) if registry is not None else ""}
        if action == "prepare":
            context.update(target=body["target"], profile=body["profile"], variants=body.get("variants", {}))
        elif action == "suite":
            context.update(suite=body["suite"].strip(), candidate=body["candidate"].strip())
        job_id = secrets.token_hex(8)
        with self.lock:
            self._require_running_server()
            if self.job["status"] == "running":
                raise RegistryError("a job is already running")
            self.job = {"id": job_id, "status": "running", "action": action, "context": context, "events": []}

        def emit(event):
            with self.lock:
                self.job["events"].append(event)

        def run():
            try:
                if action == "prepare":
                    result = prepare(project, body["target"], profile=body["profile"], emit=emit,
                                     variants=body.get("variants"), registry=registry, **run_config_options)
                elif action == "suite":
                    from verifier.worktree_suite import SuitePreflightError, verify_suite
                    try:
                        result = verify_suite(*suite_inputs, destination, registry=registry,
                                              emit=lambda case, side: emit({"case": case, "side": side}))
                    except SuitePreflightError as error:
                        result = error.report
                else:
                    result = stop(project, emit, registry=registry)
                with self.lock:
                    self.job.update(status="succeeded", result=result)
            except Exception as error:
                with self.lock:
                    self.job.update(status="failed", error=str(error) if isinstance(error, RegistryError)
                                    else "Local operation failed. Check project files and runtime availability.")

        threading.Thread(target=run, daemon=True).start()
        return job_id


def make_server(project, port=18770, *, registry=None, selection_file=None, restore_selection=True):
    control = Control(project, registry, selection_file, restore_selection)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, status, body, content_type="application/json; charset=utf-8"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def allowed(self, mutation=False):
            port = self.server.server_port
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            host = self.headers.get("Host")
            if host not in hosts:
                self.respond(403, {"error": "local host required"})
                return False
            if mutation and (self.headers.get("Origin") not in {None, f"http://{host}"}
                             or not secrets.compare_digest(self.headers.get("X-Injector-Token", ""), control.token)):
                self.respond(403, {"error": "local control token required"})
                return False
            return True

        def do_GET(self):
            if not self.allowed():
                return
            try:
                url = urlsplit(self.path)
                query = parse_qs(url.query, keep_blank_values=True)
                if url.path == "/api/info" or (url.path == "/api/project" and not query):
                    selection, notice = control.current_selection()
                else:
                    selection, notice = control.selection, None
                registry = query.get("registry", [selection["registry"]])[0].strip() or None
                if url.path == "/api/info":
                    registries = (sorted(str(path / "registry.json") for path in REGISTRIES.iterdir()
                                         if (path / "registry.json").is_file()) if REGISTRIES.is_dir() else [])
                    return self.respond(200, {**selection,
                                              "registries": registries, "token": control.token,
                                              "selectionNotice": notice,
                                              "injectorRoot": str(ASSETS.parent.parent)})
                if url.path == "/api/job":
                    return self.respond(200, control.snapshot())
                if url.path == "/api/project":
                    project = query.get("project", ["" if "registry" in query else selection["project"]])[0]
                    return self.respond(200, project_info(project.strip(), registry=registry,
                                                          prefer_registry=query.get("preferRegistryProject") == ["true"]))
                if url.path in ("/api/plan", "/api/graph"):
                    target = query["target"][0] if url.path == "/api/plan" else query.get("target", [None])[0]
                    variants = parse_variants(query.get("variant", []))
                    _, plan = select_plan(query["project"][0], target, query["profile"][0], variants=variants, registry=registry)
                    return self.respond(200, plan)
                assets = {"/": ("index.html", "text/html; charset=utf-8"),
                          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                          "/graph.js": ("graph.js", "text/javascript; charset=utf-8"),
                          "/style.css": ("style.css", "text/css; charset=utf-8")}
                if url.path in assets:
                    name, content_type = assets[url.path]
                    return self.respond(200, (ASSETS / name).read_bytes(), content_type)
                self.respond(404, {"error": "not found"})
            except (RegistryError, KeyError) as error:
                self.respond(400, {"error": str(error) if isinstance(error, RegistryError) else "missing query parameter"})
            except (ValueError, OSError, RecursionError):
                self.respond(400, {"error": "cannot read project registry or request path"})

        def do_POST(self):
            if not self.allowed(mutation=True):
                return
            editor = self.path in ("/api/registry/open", "/api/registry/validate", "/api/registry/save", "/api/registry/complete")
            comparison = self.path == "/api/observations/compare"
            if not editor and not comparison and self.path not in ("/api/project", "/api/project/pick", "/api/check", "/api/prepare", "/api/stop", "/api/shutdown",
                                                                    "/api/suite/check", "/api/suite/run", "/api/suite/history", "/api/containers"):
                return self.respond(404, {"error": "not found"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                limit = 6 * MAX_BYTES + 16384 if editor else 16384
                if comparison:
                    limit = 4 * MAX_OBSERVATION_BYTES + 1024
                if length <= 0 or length > limit:
                    raise ValueError()
                content = self.rfile.read(length)
                body = _parse_json(content.decode("utf-8"))
                if not isinstance(body, dict):
                    raise ValueError()
                if comparison:
                    from verifier.compare_observations import compare_observations
                    baseline = decode_document(body.get("baseline"), "observation")
                    candidate = decode_document(body.get("candidate"), "observation")
                    report = compare_observations(baseline, candidate)
                    for key in ("baseline", "candidate"):
                        if key in report:
                            report[key] = json.dumps(report[key], ensure_ascii=False, indent=2)
                    return self.respond(200, report)
                action = self.path.rsplit("/", 1)[1]
                if action == "shutdown":
                    control.request_shutdown()
                    try:
                        self.respond(200, {"status": "shutting-down"})
                    except ConnectionError:
                        pass
                    finally:
                        # This request runs in a worker, separate from serve_forever().
                        self.server.shutdown()
                    return
                if action == "pick":
                    return self.respond(200, control.pick_project(body))
                if action == "project":
                    return self.respond(200, control.load_project(body))
                if editor:
                    return self.respond(200, control.edit_registry(action, body))
                if self.path == "/api/suite/check":
                    from verifier.worktree_suite import check_suite
                    inputs = control.suite_inputs(body)
                    return self.respond(200, check_suite(*inputs, registry=control.registry_for(body)))
                if self.path == "/api/suite/history":
                    from verifier.suite_evidence import saved_run, saved_runs
                    project = body.get("project")
                    if not isinstance(project, str) or not project.strip() or "\x00" in project:
                        raise RegistryError("먼저 기준 프로젝트를 불러오세요.")
                    if "run" in body:
                        return self.respond(200, saved_run(VERIFICATION_RUNS, project, body["run"], body.get("case")))
                    return self.respond(200, {"runs": saved_runs(VERIFICATION_RUNS, project)})
                if action == "containers" and body.get("scope") == "all":
                    return self.respond(200, running_containers())
                if action == "containers" and body.get("scope") == "graph":
                    project, profile, target = (body.get(key) for key in ("project", "profile", "target"))
                    if not all(isinstance(value, str) and value.strip() for value in (project, profile)) or not isinstance(target, str):
                        raise RegistryError("project, profile and graph target are required")
                    return self.respond(200, container_status(project, target or None, profile,
                                                               variants=body.get("variants"), registry=control.registry_for(body)))
                if action in ("check", "containers"):
                    keys = ("project", "target", "profile")
                    if not all(isinstance(body.get(key), str) and body[key].strip() for key in keys):
                        raise RegistryError("project, target and profile are required")
                    inspect = container_status if action == "containers" else check_requirements
                    result = inspect(body["project"], body["target"], body["profile"],
                                     variants=body.get("variants"), registry=control.registry_for(body),
                                     **(_run_config_options(body) if action == "check" else {}))
                    return self.respond(200, result)
                job_id = control.start("suite" if self.path == "/api/suite/run" else action, body)
                self.respond(202, {"id": job_id, "status": "running"})
            except RegistryConflict as error:
                self.respond(409, {"error": str(error)})
            except RegistryError as error:
                self.respond(400, {"error": str(error)})
            except UnicodeError:
                self.respond(400, {"error": "registry file must be UTF-8"})
            except (ValueError, RecursionError):
                self.respond(400, {"error": "invalid request or registry text"})
            except OSError:
                self.respond(400, {"error": "cannot read or save the selected registry"})

    return LoopbackHTTPServer(("127.0.0.1", port), Handler)


def serve(project, port=18770, open_browser=False, *, registry=None, restore_selection=True):
    if open_browser and port:
        url = f"http://127.0.0.1:{port}"
        try:
            with build_opener(ProxyHandler({})).open(url + "/api/info", timeout=1) as response:
                info = json.load(response)
            if info.get("injectorRoot") == str(ASSETS.parent.parent):
                if registry is not None and (info.get("project"), info.get("registry")) != (
                        str(Path(project).resolve()), str(registry_path(project, registry))):
                    raise RegistryError("Injector is already running on this port; select the paths in the browser or use another --port")
                webbrowser.open(url)
                return
        except (OSError, ValueError):
            pass
    server = make_server(project, port, registry=registry, selection_file=WEB_SELECTION,
                         restore_selection=restore_selection)
    url = f"http://127.0.0.1:{server.server_port}"
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
