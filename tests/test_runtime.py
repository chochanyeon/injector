from http.client import BadStatusLine
import json
import os
from pathlib import Path, PureWindowsPath
import shlex
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import psutil

from injector_core import runtime
from injector_core.registry import RegistryError, partitioned_runtime_directory, runtime_directory
from injector_core.runtime import (_directory, _podman, _lock, check_requirements, container_status,
                                   ide_tool, prepare, recover, running_containers, select_plan, stop)


def free_port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


def process_variant(port, dependencies=(), delay=0):
    script = ("import http.server,os,socket,time; "
              f"time.sleep({delay}); "
              "socket.getfqdn=lambda host:host; "
              "handler=http.server.BaseHTTPRequestHandler; "
              "handler.do_GET=lambda s:(s.send_response(200),s.end_headers(),"
              "s.wfile.write(os.environ.get('PROBE_VALUE','ready').encode())); "
              f"http.server.HTTPServer(('127.0.0.1',{port}),handler).serve_forever()")
    return {'execution': {'type': 'process', 'command': [sys.executable, '-c', script], 'workingDirectory': '.'},
            'dependencies': list(dependencies),
            'endpoints': {'http': {'protocol': 'http', 'bind': {'host': '127.0.0.1', 'port': port},
                                   'addresses': {'host': {'host': '127.0.0.1', 'port': port, 'scheme': 'http'}}}},
            'readiness': {'type': 'http', 'endpoint': 'http', 'path': '/', 'timeoutSeconds': 3}}


def fixture(root):
    dep = process_variant(free_port(), delay=0.2)
    main = process_variant(free_port(), ['dependency'])
    main['env'] = {'PROBE_VALUE': 'injected value'}
    data = {'schemaVersion': '1.0', 'nodes': [
        {'id': 'main', 'kind': 'application', 'variants': {'local': main}},
        {'id': 'dependency', 'kind': 'infrastructure', 'variants': {'local': dep}}],
        'profiles': {'dummy': {'targets': ['main'], 'selections': {'main': 'local', 'dependency': 'local'}}}}
    write_registry(root, data)
    return data


def write_registry(root, data):
    (root / 'registry.json').write_text(json.dumps(data), encoding='utf-8')


class RuntimeTests(unittest.TestCase):
    def test_linux_process_identity_survives_clock_change_and_rejects_pid_reuse(self):
        from injector_core import process_identity, sandbox

        pid = 4242
        process = Mock(pid=pid)
        process.create_time.return_value = 1000
        process.status.return_value = psutil.STATUS_RUNNING
        with (patch.object(process_identity.sys, "platform", "linux"),
              patch.object(process_identity.psutil, "Process", return_value=process),
              patch.object(process_identity, "_boot_id", return_value="boot-a"),
              patch.object(Path, "read_bytes", return_value=b"4242 (an app) name) " + b"S " + b"0 " * 18 + b"38 0") as stat):
            record = process_identity.record_process(pid, "created")
            self.assertEqual(record["linuxStart"], "boot-a:38")
            process.create_time.return_value = 1001
            self.assertIs(runtime._owned_process(record), process)
            worker = {"worker": {**record, "createdAt": record["created"]}}
            self.assertTrue(sandbox._worker_alive(worker))
            stat.return_value = stat.return_value.replace(b"38 0", b"39 0")
            process.create_time.return_value = 1000
            self.assertFalse(sandbox._worker_alive(worker))
            with self.assertRaisesRegex(RegistryError, "process identity changed"):
                runtime._owned_process(record)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.data = fixture(self.root)

    def tearDown(self):
        stop(self.root)
        self.temporary.cleanup()

    def test_bulk_compose_ownership_uses_one_project_scan_and_rejects_foreign_services(self):
        prepared = []
        for service in ("db", "cache", "api"):
            variant = {"execution": {"type": "compose", "projectName": "test", "service": service}}
            prepared.append((service, variant, None, None, self.root, {}))
        container = {"Config": {"Labels": {"com.docker.compose.project": "test", "com.docker.compose.service": "cache",
                                           "io.injector.session": "mine"}}}
        with (patch.object(runtime, "_podman_identity", return_value="engine"),
              patch.object(runtime, "_containers", return_value=["id"]) as scan,
              patch.object(runtime, "_podman_inspect", return_value=[container]) as inspect):
            self.assertEqual(runtime._compose_conflicts(prepared, {"id": "mine"}, self.root, bulk=True), "engine")
            scan.assert_called_once_with("com.docker.compose.project=test")
            inspect.assert_called_once_with(["id"])
            with self.assertRaisesRegex(RegistryError, "outside this session"):
                runtime._compose_conflicts(prepared, {"id": "other"}, self.root, bulk=True)

    def test_parallel_mutation_keys_protect_shared_projects_and_image_builds(self):
        from injector_core.startup import mutation_keys

        executions = {
            "first": {"type": "compose", "projectName": "one"},
            "second": {"type": "compose", "projectName": "two"},
            "shared": {"type": "compose", "projectName": "one"},
            "builder": {"type": "compose", "projectName": "build"},
            "reader": {"type": "compose", "projectName": "read"},
            "java": {"type": "process", "gradleBootJar": {"task": ":bootJar"}},
        }
        configs = {node: {"service": {"image": "busybox"}} for node in ("first", "second", "shared")}
        configs["builder"] = {"service": {"image": "local:test", "build": "."}}
        configs["reader"] = {"service": {"image": "local:test"}}
        keys = mutation_keys([(node, {"execution": execution}) for node, execution in executions.items()], configs)
        self.assertFalse(set(keys["first"]) & set(keys["second"]))
        self.assertEqual(set(keys["first"]) & set(keys["shared"]), {("compose-project", "one")})
        self.assertEqual(set(keys["builder"]) & set(keys["reader"]), {("image", "local:test")})
        self.assertEqual(set(keys["builder"]) & set(keys["java"]), {("build", "shared")})

    def test_malformed_http_response_is_an_unready_probe(self):
        variant = process_variant(10001)
        with patch.object(runtime, 'build_opener') as opener:
            opener.return_value.open.side_effect = BadStatusLine('invalid')
            result = runtime._probe(variant['readiness'], runtime._endpoint(variant))
        self.assertEqual(result, {'status': 'unready', 'code': 'invalid_http_response'})

    def test_unhealthy_container_cannot_be_reused_even_if_http_responds(self):
        variant = process_variant(10001)
        variant['execution'] = {'type': 'compose'}
        prepared = [('main', variant, None, None, None, None)]
        session = {'id': 'abc', 'resources': [{'type': 'compose', 'node': 'main'}]}
        with (patch.object(runtime, '_containers', return_value=['one']),
              patch.object(runtime, '_container_readiness', return_value=(True, 'unhealthy')),
              patch.object(runtime, 'build_opener') as opener):
            self.assertFalse(runtime._runtime_ready(session, prepared))
            opener.assert_not_called()

    def test_podman_prepare_rediscover_and_stop_use_native_engine(self):
        main = self.data['nodes'][0]['variants']['local']
        main.update(execution={'type': 'compose', 'file': 'compose.yaml', 'projectName': 'test', 'service': 'main'},
                    readiness={'type': 'compose', 'timeoutSeconds': 3}, dependencies=[], endpoints={})
        (self.root / 'compose.yaml').touch()
        write_registry(self.root, self.data)
        manifest = runtime_directory(self.root) / 'session.json'
        records = {}
        connection = {'URI': 'ssh://core@localhost:1234/run/user/1000/podman/podman.sock'}
        events = []

        def cli(argv, **kwargs):
            engine, command, *args = argv
            self.assertEqual(engine, 'podman')
            stdout = ''
            if command == 'info':
                self.assertEqual(args, ['--format', 'json'])
                stdout = json.dumps({'host': {'hostname': 'podman-machine', 'serviceIsRemote': True,
                                              'security': {'rootless': True}},
                                     'store': {'graphRoot': '/home/core/.local/share/containers/storage'}})
            elif command == 'system':
                stdout = json.dumps([{'Name': 'default', 'Default': True, **connection}])
            elif command == 'compose':
                self.assertNotIn('DOCKER_HOST', kwargs['env'])
                self.assertEqual(kwargs['env']['DOCKER_CONTEXT'], '')
                self.assertIn(Path(kwargs['env']['PODMAN_COMPOSE_PROVIDER']).name,
                              ('podman-compose', 'podman-compose.exe'))
                if 'config' in args:
                    stdout = json.dumps({'services': {'main': {'healthcheck': {'test': ['CMD', 'true']}}}})
                else:
                    override = Path(args[args.index('up') - 1])
                    labels = json.loads(override.read_bytes())['services']['main']['labels']
                    records['main-id'] = {'Id': 'main-id', 'Name': 'test-main-1',
                                          'State': {'Running': True, 'Status': 'running', 'Health': {'Status': 'healthy'}},
                                          'Config': {'Labels': {**labels, 'com.docker.compose.project': 'test',
                                                                 'com.docker.compose.service': 'main'}}}
            elif command == 'ps':
                filters = [args[i + 1].removeprefix('label=') for i, arg in enumerate(args) if arg == '--filter']
                def matches(container):
                    labels = container['Config']['Labels']
                    return all(key in labels and (not separator or labels[key] == value)
                               for key, separator, value in (item.partition('=') for item in filters))
                stdout = '\n'.join(key for key, obj in records.items() if matches(obj))
            elif command == 'inspect':
                self.assertEqual(args[:2], ['--type', 'container'])
                stdout = json.dumps([records[key] for key in args[2:]])
            elif command == 'rm':
                self.assertEqual(args, ['-f', 'main-id'])
                del records['main-id']
            else:
                self.fail(f'unexpected command: {argv}')
            return subprocess.CompletedProcess(argv, 0, stdout, '')

        env = {'DOCKER_HOST': 'npipe://docker', 'DOCKER_CONTEXT': 'docker', 'PODMAN_COMPOSE_PROVIDER': 'docker-compose',
               'CONTAINER_CONNECTION': 'default', 'CONTAINER_HOST': 'ssh://unused'}
        with patch.object(os, 'environ', env), patch('injector_core.runtime.subprocess.run', side_effect=cli):
            try:
                self.assertEqual(prepare(self.root, 'main', 'dummy')['status'], 'ready')
                session = json.loads(manifest.read_bytes())
                self.assertEqual(session['containerEngine'], 'podman')
                self.assertTrue(session['containerIdentity'].startswith('podman:'))
                self.assertNotIn('ssh://', json.dumps(session))
                records['task-id'] = {**records['main-id'], 'Id': 'task-id', 'Name': 'test-task',
                                      'Config': {'Labels': {'com.docker.compose.project': 'test',
                                                           'com.docker.compose.service': 'main',
                                                           'com.docker.compose.oneoff': 'True'}}}
                status = container_status(self.root, 'main', 'dummy')
                self.assertEqual(status['readyNodes'], ['main'])
                self.assertEqual([row['id'] for row in status['containers']], ['main-id'])
                self.assertEqual(running_containers()['containers'][0]['status'], 'ready')
                original = connection['URI']
                connection['URI'] = original.replace('1234', '9876')
                with self.assertRaisesRegex(RegistryError, 'Podman connection changed'):
                    stop(self.root)
                self.assertIn('main-id', records)
                connection['URI'] = original
                stop(self.root, events.append)
                self.assertEqual(events[-1]['phase'], 'stopped')
                self.assertFalse(manifest.exists())
                self.assertEqual(list(records), ['task-id'])
            finally:
                manifest.unlink(missing_ok=True)

    def test_gradle_compose_builds_before_up_and_never_starts_on_build_failure(self):
        self.data["schemaVersion"] = "1.1"
        main = self.data["nodes"][0]["variants"]["local"]
        boot = {"buildRoot": "java build", "task": ":bootJar"}
        main.update(execution={"type": "compose", "file": "compose.yaml", "projectName": "test",
                               "service": "main", "gradleBootJar": boot},
                    readiness={"type": "compose", "timeoutSeconds": 3}, dependencies=[], endpoints={})
        (self.root / "compose.yaml").touch()
        wrapper = self.root / "java build/gradle/wrapper"
        wrapper.mkdir(parents=True)
        write_registry(self.root, self.data)
        running, calls = [], []
        service = {"build": {"context": "."}, "healthcheck": {"test": ["CMD", "true"]}}
        failing = foreign = False

        def podman(args, **kwargs):
            if "config" in args:
                return json.dumps({"services": {"main": service}})
            if "up" in args:
                self.assertEqual(calls[-1], "bootJar")
                self.assertIn("--build", args)
                calls.append("up")
                running.append("container")
            elif args[0] == "rm":
                running.clear()
            else:
                self.fail(f"unexpected Podman request: {args}")

        def build(directory, session, node, project, declared, java, environment, sandbox, settings, cancel):
            self.assertEqual((project, declared, environment["PROBE_VALUE"]), (self.root, boot, "injected value"))
            calls.append("bootJar")
            if failing:
                raise runtime.ExecutionRequirementError(node, "failed build", code="gradle_build_failed")
            if foreign:
                running.append("foreign")
            return directory / "boot-main.jar"

        with (patch.object(runtime, "_podman", side_effect=podman),
              patch.object(runtime, "_compose_conflicts", return_value="test-engine"),
              patch.object(runtime, "_podman_identity", return_value="test-engine"),
              patch.object(runtime, "_containers", side_effect=lambda *labels: list(running)),
              patch.object(runtime, "_container_readiness", return_value=(True, "healthy")),
              patch.object(runtime, "_process_command", return_value=[sys.executable, "-jar"]),
              patch.object(runtime, "_build_boot_jar", side_effect=build)):
            with self.assertRaisesRegex(RegistryError, "Gradle wrapper"):
                check_requirements(self.root, "main", "dummy")
            for name in ("gradle-wrapper.jar", "gradle-wrapper.properties"):
                (wrapper / name).touch()
            check_requirements(self.root, "main", "dummy")
            self.assertEqual(calls, [])
            config = service.pop("build")
            with self.assertRaisesRegex(RegistryError, "build configuration"):
                check_requirements(self.root, "main", "dummy")
            service["build"] = config
            events = []
            try:
                for _ in range(2):
                    self.assertEqual(prepare(self.root, "main", "dummy", emit=events.append)["status"], "ready")
                self.assertEqual(calls, ["bootJar", "up", "bootJar", "up"])
                self.assertEqual(sum(event["phase"] == "building" for event in events), 2)
                failing = True
                with self.assertRaises(runtime.ExecutionRequirementError) as failed:
                    prepare(self.root, "main", "dummy")
                self.assertEqual(failed.exception.code, "gradle_build_failed")
                self.assertEqual(calls[-1], "bootJar")
                self.assertEqual(running, [])
                failing, foreign = False, True
                with self.assertRaisesRegex(RegistryError, "outside this session"):
                    prepare(self.root, "main", "dummy")
                self.assertEqual(running, ["foreign"])
                self.assertEqual(calls[-1], "bootJar")
            finally:
                stop(self.root)
        prepared = [("main", main, None, None, None, None)]
        with patch.object(runtime, "_runtime_ready", return_value=True):
            self.assertFalse(runtime._ide_session_ready({"idePlan": "key"}, prepared, "key"))

    def test_compose_dependencies_and_environment_are_checked_before_start(self):
        for node in self.data['nodes']:
            variant = node['variants']['local']
            variant['execution'] = {'type': 'compose', 'file': 'compose.yaml',
                                    'projectName': 'test', 'service': node['id']}
            variant['readiness'] = {'type': 'compose', 'timeoutSeconds': 3}
        self.data['nodes'][0]['variants']['local']['env'] = {'IMAGE': 'redis:7', 'PROBE_VALUE': 'literal ${KEEP}'}
        (self.root / 'compose.yaml').touch()
        write_registry(self.root, self.data)
        healthcheck = {'test': ['CMD', 'redis-cli', 'ping']}
        services = {
            'main': {'healthcheck': healthcheck, 'depends_on': {'database': {'required': True}},
                     'environment': {'IMAGE': None, 'PROBE_VALUE': 10, 'KEEP_SETTING': 'keep'}},
            'dependency': {'healthcheck': healthcheck},
        }
        for node in self.data['nodes']:
            port = node['variants']['local']['endpoints']['http']['addresses']['host']['port']
            services[node['id']]['ports'] = [{'published': str(port), 'target': port}]
        with patch('injector_core.runtime._podman', return_value=json.dumps({'services': services})) as docker:
            with self.assertRaisesRegex(RegistryError, 'main: required Compose service database'):
                check_requirements(self.root, 'main', 'dummy')
            with self.assertRaisesRegex(RegistryError, 'main: required Compose service database'):
                prepare(self.root, 'main', 'dummy')
            self.assertTrue(all('up' not in call.args[0] for call in docker.call_args_list))
            self.assertFalse((runtime_directory(self.root) / 'session.json').exists())

        services['main']['depends_on'] = {'dependency': {'required': True}, 'database': {'required': False}}
        with patch('injector_core.runtime._podman', return_value=json.dumps({'services': services})), \
                patch('injector_core.runtime._podman_identity', side_effect=['engine-one', 'engine-two']) as daemon:
            with self.assertRaisesRegex(RegistryError, 'registry settings select another Podman connection'):
                prepare(self.root, 'main', 'dummy')
            self.assertEqual(daemon.call_args.args[1], self.root.resolve())
            self.assertFalse((runtime_directory(self.root) / 'session.json').exists())

        with patch('injector_core.runtime._podman', return_value=json.dumps({'services': services})) as docker, \
                patch('injector_core.runtime._podman_identity', return_value='engine-one'), \
                patch('injector_core.runtime._containers', side_effect=[[], [], [], ['dep-id'], [], ['main-id']]), \
                patch('injector_core.runtime._occupied', return_value=None), patch('injector_core.runtime._wait'):
            try:
                self.assertEqual(prepare(self.root, 'main', 'dummy')['status'], 'ready')
                config_calls = [call for call in docker.call_args_list if 'config' in call.args[0]]
                up_calls = [call for call in docker.call_args_list if 'up' in call.args[0]]
                self.assertEqual(len(config_calls), 2)
                self.assertEqual(len(up_calls), 2)
                self.assertEqual(config_calls[-1].kwargs['env'], up_calls[-1].kwargs['env'])
                self.assertEqual(config_calls[-1].kwargs['cwd'], self.root.resolve())
                self.assertEqual(config_calls[-1].kwargs['cwd'], up_calls[-1].kwargs['cwd'])
                self.assertEqual(up_calls[-1].kwargs['env']['IMAGE'], 'redis:7')
                reset = runtime_directory(self.root) / 'compose-main-reset.yaml'
                self.assertIn(str(reset), up_calls[-1].args[0])
                self.assertEqual(reset.read_text(encoding='utf-8'),
                                 'services:\n  "main":\n    environment:\n'
                                 '      "IMAGE": !reset null\n      "PROBE_VALUE": !reset null\n')
                override = json.loads((runtime_directory(self.root) / 'compose-main.json').read_bytes())
                self.assertEqual(override['services']['main']['environment'],
                                 {'IMAGE': '${IMAGE?}', 'PROBE_VALUE': '${PROBE_VALUE?}'})
            finally:
                with patch('injector_core.runtime._containers', return_value=[]):
                    stop(self.root)

        self.data['nodes'][1]['variants']['local']['env'] = self.data['nodes'][0]['variants']['local']['env']
        write_registry(self.root, self.data)
        with patch('injector_core.runtime._podman', return_value=json.dumps({'services': services})) as podman:
            self.assertEqual(check_requirements(self.root, 'main', 'dummy')['order'], ['dependency', 'main'])
            podman.assert_called_once()

    def test_cleanup_is_pinned_to_podman_connection_and_resumes_after_failure(self):
        directory = _directory(self.root)
        session = directory / 'session.json'
        resources = [{'node': node, 'type': 'compose'} for node in ('database', 'service')]
        session.write_text(json.dumps({'id': 'owned', 'containerEngine': 'podman',
                                       'containerIdentity': 'original', 'resources': resources}), encoding='utf-8')
        try:
            with patch('injector_core.runtime._podman_identity', return_value='different'), \
                    patch('injector_core.runtime._containers') as containers:
                with self.assertRaisesRegex(RegistryError, 'Podman connection changed'):
                    stop(self.root)
                containers.assert_not_called()
            with patch('injector_core.runtime._podman_identity', return_value='original'), \
                    patch('injector_core.runtime._containers', side_effect=[['service-id'], ['db-id'], ['db-id']]), \
                    patch('injector_core.runtime._podman', side_effect=['', RegistryError('remove failed'), '']) as docker:
                events = []
                with self.assertRaisesRegex(RegistryError, 'remove failed'):
                    stop(self.root, events.append)
                self.assertEqual([(event['node'], event['phase']) for event in events],
                                 [('service', 'stopping'), ('service', 'stopped'), ('database', 'stopping')])
                self.assertEqual(json.loads(session.read_bytes())['resources'], [resources[0]])
                stop(self.root, events.append)
                self.assertFalse(session.exists())
                self.assertEqual(events[-1], {'node': 'database', 'phase': 'stopped'})
                self.assertEqual([call.args[0][-1] for call in docker.call_args_list], ['service-id', 'db-id', 'db-id'])
        finally:
            session.unlink(missing_ok=True)

    def test_recover_archives_legacy_session_without_calling_an_engine(self):
        session_path = _directory(self.root) / 'session.json'
        session = {'id': 'owned', 'dockerDaemon': 'original', 'resources': [{'type': 'compose', 'node': 'db'}]}
        session_path.write_text(json.dumps(session), encoding='utf-8')
        try:
            with patch('injector_core.runtime._podman') as podman:
                with self.assertRaisesRegex(RegistryError, 'run injector.py recover'):
                    stop(self.root)
                result = recover(self.root)
                podman.assert_not_called()
            self.assertEqual(result['status'], 'recovered')
            self.assertEqual(json.loads(Path(result['archives'][0]).read_bytes()), session)
            self.assertFalse(session_path.exists())
            self.assertEqual(recover(self.root)['status'], 'no-session')
        finally:
            session_path.unlink(missing_ok=True)

    def test_recover_refuses_resources_that_still_exist(self):
        session_path = _directory(self.root) / 'session.json'
        process = psutil.Process()
        session = {'id': 'owned', 'containerEngine': 'podman', 'resources': [
            {'type': 'process', 'node': 'app', 'pid': process.pid, 'created': process.create_time()}]}
        try:
            session_path.write_text(json.dumps(session), encoding='utf-8')
            with self.assertRaisesRegex(RegistryError, 'owned process is still running'):
                recover(self.root)
            session['resources'] = [{'type': 'compose', 'node': 'db'}]
            session_path.write_text(json.dumps(session), encoding='utf-8')
            with patch('injector_core.runtime._containers', return_value=['live-id']):
                with self.assertRaisesRegex(RegistryError, 'owned Podman containers still exist'):
                    recover(self.root)
            self.assertTrue(session_path.is_file())
        finally:
            session_path.unlink(missing_ok=True)

    def test_nested_compose_falls_back_to_source_dotenv(self):
        directory = self.root / 'docker'
        directory.mkdir()
        (directory / 'compose.yaml').touch()
        source_env = self.root / '.env'
        source_env.touch()
        node = self.data['nodes'][1]['variants']['local']
        node['execution'] = {'type': 'compose', 'file': 'docker/compose.yaml',
                             'projectName': 'test', 'service': 'dependency'}
        node['readiness'] = {'type': 'compose', 'timeoutSeconds': 3}
        write_registry(self.root, self.data)
        port = node['endpoints']['http']['addresses']['host']['port']
        config = json.dumps({'services': {'dependency': {'healthcheck': {'test': ['CMD', 'true']},
                                                        'ports': [{'published': str(port), 'target': port}]}}})
        env = {**os.environ, 'COMPOSE_ENV_FILES': '', 'COMPOSE_DISABLE_ENV_FILE': ''}
        with patch.object(os, 'environ', env), \
                patch('injector_core.runtime._podman', return_value=config) as docker:
            check_requirements(self.root, 'main', 'dummy')
            self.assertIn(str(source_env.resolve()), docker.call_args.args[0])
            compose_env = directory / '.env'
            compose_env.touch()
            check_requirements(self.root, 'main', 'dummy')
            self.assertIn(str(compose_env.resolve()), docker.call_args.args[0])
            self.assertNotIn(str(source_env.resolve()), docker.call_args.args[0])
            env['COMPOSE_DISABLE_ENV_FILE'] = '1'
            check_requirements(self.root, 'main', 'dummy')
            self.assertIn('--env-file=', docker.call_args.args[0])
            env['COMPOSE_ENV_FILES'] = 'selected.env'
            with self.assertRaisesRegex(RegistryError, 'selected by COMPOSE_ENV_FILES does not exist'):
                check_requirements(self.root, 'main', 'dummy')
            explicit_env = self.root / 'selected.env'
            explicit_env.touch()
            check_requirements(self.root, 'main', 'dummy')
            self.assertIn(str(explicit_env.resolve()), docker.call_args.args[0])
            env['COMPOSE_ENV_FILES'] = 'selected.env,extra.env'
            with self.assertRaisesRegex(RegistryError, 'supports one interpolation file'):
                check_requirements(self.root, 'main', 'dummy')

    def test_compose_rejects_unpublished_registry_host_port_before_start(self):
        node = self.data['nodes'][1]['variants']['local']
        node['execution'] = {'type': 'compose', 'file': 'compose.yaml',
                             'projectName': 'test', 'service': 'dependency'}
        node['readiness'] = {'type': 'compose', 'timeoutSeconds': 3}
        (self.root / 'compose.yaml').touch()
        write_registry(self.root, self.data)
        port = node['endpoints']['http']['addresses']['host']['port']
        service = {'healthcheck': {'test': ['CMD', 'true']}}
        for binding in ({'published': '80', 'target': 8080},
                        {'published': str(port), 'target': port + 1},
                        {'published': str(port), 'target': port, 'host_ip': '127.0.0.2'},
                        {'published': str(port), 'target': 8080, 'protocol': 'udp'}):
            service['ports'] = [binding]
            with patch('injector_core.runtime._podman',
                       return_value=json.dumps({'services': {'dependency': service}})) as docker:
                for check in (check_requirements, prepare):
                    with self.assertRaisesRegex(RegistryError, f'dependency: .* does not publish registry host port {port}/tcp'):
                        check(self.root, 'main', 'dummy')
                self.assertTrue(all('up' not in call.args[0] for call in docker.call_args_list))
        service.pop('ports')
        service['network_mode'] = 'host'
        with patch('injector_core.runtime._podman', return_value=json.dumps({'services': {'dependency': service}})):
            self.assertEqual(check_requirements(self.root, 'main', 'dummy')['order'], ['dependency', 'main'])

        node['endpoints']['http']['bind']['port'] = 8080
        write_registry(self.root, self.data)
        for binding, valid in ((f'{port}:8080/tcp', True),
                               (f'{port - 1}-{port}:8079-8080', True),
                               (f'{port}:9090/tcp', False),
                               (f'{port - 1}-{port}:8080-8081', False),
                               (f'{port + 1}-{port + 2}:8080-8081', False),
                               (f'{port - 1}-{port}:8080', False),
                               (f'{port - 1}-{port}:8079-8080/udp', False)):
            with self.subTest(binding=binding):
                config = (f'services:\n  dependency:\n    ports: ["127.0.0.1:{binding}"]\n'
                          '    healthcheck: {test: [CMD, "true"]}\n')
                with patch('injector_core.runtime._podman', return_value=config):
                    if valid:
                        self.assertEqual(check_requirements(self.root, 'main', 'dummy')['order'], ['dependency', 'main'])
                    else:
                        with self.assertRaisesRegex(RegistryError, f'does not publish registry host port {port}/tcp'):
                            check_requirements(self.root, 'main', 'dummy')

    def test_duplicate_host_claims_resolve_loopback_aliases(self):
        from injector_core.sandbox import dispatch

        main, dep = [node['variants']['local'] for node in self.data['nodes']]
        port = dep['endpoints']['http']['addresses']['host']['port']
        main['endpoints']['http']['addresses']['host'].update(host='localhost', port=port)
        main['endpoints']['http']['bind']['port'] = port
        write_registry(self.root, self.data)
        response = dispatch('check', registry=str(self.root / 'registry.json'), target='main')
        self.assertEqual(response['error']['code'], 'duplicate_host_port', response)
        with self.assertRaisesRegex(RegistryError, 'registered host port also belongs to dependency'):
            check_requirements(self.root, 'main', 'dummy')

    def test_demo_registry_bind_ports_match_compose_targets(self):
        from injector_core.ports import publishes_host_port
        from injector_core.registry import load_registry

        demo = Path(__file__).resolve().parents[1] / 'examples/demo'
        for project in (demo, demo / 'monorepo'):
            data = load_registry(project)
            for node in data['nodes']:
                for name, variant in node['variants'].items():
                    execution = variant['execution']
                    if execution['type'] != 'compose':
                        continue
                    config = runtime.yaml.safe_load((project / execution['file']).read_bytes())
                    service = config['services'][execution['service']]
                    for endpoint in variant['endpoints'].values():
                        if address := endpoint['addresses'].get('host'):
                            with self.subTest(project=project.name, node=node['id'], variant=name):
                                transport = 'udp' if endpoint['protocol'] == 'udp' else 'tcp'
                                self.assertTrue(publishes_host_port(service, address, endpoint['bind'], transport))

    def test_regular_prepare_detects_occupied_udp_port(self):
        with socket.socket(type=socket.SOCK_DGRAM) as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
            variant = self.data['nodes'][0]['variants']['local']
            address = {'host': '127.0.0.1', 'port': port}
            variant['endpoints']['udp'] = {'protocol': 'udp', 'bind': address, 'addresses': {'host': address}}
            write_registry(self.root, self.data)
            with self.assertRaises(runtime.ExecutionRequirementError) as error:
                prepare(self.root, 'main', 'dummy')
            self.assertEqual((error.exception.code, error.exception.transport), ('port_in_use', 'udp'))
            self.assertFalse((runtime_directory(self.root) / 'session.json').exists())

    def test_podman_error_reports_stage_without_including_stderr(self):
        result = subprocess.CompletedProcess([], 1, '', 'required variable PRIVATE_VALUE is missing; secret value here')
        with patch('injector_core.runtime.subprocess.run', return_value=result):
            with self.assertRaisesRegex(RegistryError, 'Podman compose config: configuration rejected') as raised:
                _podman(['compose', 'config'])
        self.assertNotIn('PRIVATE_VALUE', str(raised.exception))
        self.assertNotIn('secret value', str(raised.exception))
        result = subprocess.CompletedProcess([], 125, '', 'Error: unknown mount option "uid=10001": invalid mount option')
        with patch('injector_core.runtime.subprocess.run', return_value=result):
            with self.assertRaisesRegex(RegistryError, 'Podman compose up: mount option rejected'):
                _podman(['compose', 'up'])

    def test_cli_check_reports_intellij_target_and_rejects_broken_variant_without_writes(self):
        main = self.data['nodes'][0]['variants']['local']
        main['execution'] = {'type': 'intellij', 'projectPath': '.', 'module': 'probe', 'mainClass': 'example.Main'}
        dependency = self.data['nodes'][1]['variants']
        dependency['broken'] = {**dependency['local'], 'execution': {
            'type': 'process', 'command': ['./unavailable-runner'], 'workingDirectory': '.'}}
        storage = self.root / 'central settings'
        storage.mkdir()
        registry = storage / 'fixture.settings'
        registry.write_text(json.dumps(self.data), encoding='utf-8')
        cli = Path(__file__).resolve().parents[1] / 'injector.py'
        arguments = [sys.executable, str(cli), 'check', 'main', '--project', str(self.root),
                     '--registry', str(registry), '--profile', 'dummy']
        success = subprocess.run(arguments, text=True, capture_output=True, timeout=15)
        self.assertEqual(success.returncode, 0, success.stderr)
        self.assertEqual(json.loads(success.stdout), {'order': ['dependency', 'main'],
            'intellij': {'module': 'probe', 'mainClass': 'example.Main'}})
        self.assertNotIn('injected value', success.stdout)
        failure = subprocess.run([*arguments, '--variant', 'dependency=broken'], text=True,
                                 capture_output=True, timeout=15)
        self.assertEqual(failure.returncode, 1, failure.stderr)
        self.assertIn('dependency: process command or working directory is unavailable', failure.stderr)
        self.assertFalse((self.root / '.local').exists())
        self.assertFalse((self.root / '.run').exists())
        self.assertFalse((storage / '.local').exists())

    def test_ide_task_checks_config_revision_and_reuses_owned_ready_dependencies(self):
        main = self.data['nodes'][0]['variants']['local']
        main['execution'] = {'type': 'intellij', 'projectPath': '.', 'module': 'probe', 'mainClass': 'example.Main'}
        write_registry(self.root, self.data)
        tool = ide_tool(self.root, 'main', 'dummy')
        arguments = [tool['program'], *shlex.split(tool['arguments'])]
        configuration = Path(tool['runConfiguration'])
        configured = configuration.read_bytes() + b'\n<!-- IDE before-launch entry -->\n'
        configuration.write_bytes(configured)

        first = subprocess.run(arguments, cwd=tool['workingDirectory'], text=True, capture_output=True, timeout=20)
        self.assertEqual(first.returncode, 0, first.stderr)
        session_file = runtime_directory(self.root) / 'session.json'
        owned = session_file.read_bytes()
        second = subprocess.run(arguments, cwd=tool['workingDirectory'], text=True, capture_output=True, timeout=20)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn('"reused": true', second.stdout)
        self.assertEqual(session_file.read_bytes(), owned)
        self.assertEqual(configuration.read_bytes(), configured)

        main['env']['PROBE_VALUE'] = 'now different'
        write_registry(self.root, self.data)
        stale = subprocess.run(arguments, cwd=tool['workingDirectory'], text=True, capture_output=True, timeout=20)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn('IntelliJ settings changed', stale.stderr)
        self.assertEqual(session_file.read_bytes(), owned)

    def test_ide_task_interrupt_rolls_back_managed_dependencies(self):
        main = self.data['nodes'][0]['variants']['local']
        main['execution'] = {'type': 'intellij', 'projectPath': '.', 'module': 'probe', 'mainClass': 'example.Main'}
        write_registry(self.root, self.data)
        arguments = shlex.split(ide_tool(self.root, 'main', 'dummy')['arguments'])
        key = arguments[arguments.index('--expected-config') + 1]
        with patch('injector_core.runtime._wait', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            prepare(self.root, 'main', 'dummy', before_launch=key)
        self.assertFalse((runtime_directory(self.root) / 'session.json').exists())

    def test_mixed_variants_start_only_selected_dependencies_and_inject_their_addresses(self):
        from urllib.request import ProxyHandler, build_opener

        main = self.data['nodes'][0]['variants']['local']
        main['env'] = {}
        main['dependencies'] = ['catalog', 'payment']
        main['injections'] = [{
            'channel': 'environment', 'key': 'PROBE_VALUE',
            'source': {'node': 'payment', 'endpoint': 'http', 'context': 'host', 'component': 'url'},
        }]
        ports = set(node['variants']['local']['endpoints']['http']['bind']['port'] for node in self.data['nodes'])

        def variant(*dependencies):
            port = free_port()
            while port in ports:
                port = free_port()
            ports.add(port)
            return process_variant(port, dependencies)

        self.data['nodes'].extend([
            {'id': 'catalog', 'kind': 'application',
             'variants': {'real': variant('dependency'), 'mock': variant()}},
            {'id': 'payment', 'kind': 'application',
             'variants': {'real': variant('dependency', 'database'), 'mock': variant()}},
            {'id': 'database', 'kind': 'infrastructure', 'variants': {'local': variant()}},
        ])
        self.data['profiles']['dummy']['selections'].update(catalog='real', payment='real', database='local')
        write_registry(self.root, self.data)
        original = (self.root / 'registry.json').read_bytes()
        _, real = select_plan(self.root, 'main', 'dummy')
        _, mock = select_plan(self.root, 'main', 'dummy', variants={'catalog': 'mock', 'payment': 'mock'})
        self.assertEqual(real['order'], ['dependency', 'catalog', 'database', 'payment', 'main'])
        self.assertEqual(mock['order'], ['catalog', 'payment', 'main'])
        with self.assertRaisesRegex(RegistryError, 'unknown variant'):
            prepare(self.root, 'main', 'dummy', variants={'payment': 'missing'})
        self.assertFalse((self.root / '.local/injector/session.json').exists())

        main_port = main['endpoints']['http']['bind']['port']
        payment = self.data['nodes'][3]
        for variants, expected, payment_variant in (
            ({}, real['order'], 'real'),
            ({'catalog': 'mock', 'payment': 'mock'}, mock['order'], 'mock'),
            ({'payment': 'mock'}, ['dependency', 'catalog', 'payment', 'main'], 'mock'),
        ):
            with self.subTest(variants=variants):
                events = []
                result = prepare(self.root, 'main', 'dummy', variants=variants, emit=events.append)
                self.assertEqual(result['order'], expected)
                self.assertEqual([event['node'] for event in events if event['phase'] == 'ready'], expected)
                port = payment['variants'][payment_variant]['endpoints']['http']['bind']['port']
                with build_opener(ProxyHandler({})).open(f'http://127.0.0.1:{main_port}/') as response:
                    self.assertEqual(response.read().decode(), f'http://127.0.0.1:{port}/')
        self.assertEqual((self.root / 'registry.json').read_bytes(), original)

    def test_transitive_shared_dependency_order_and_injection(self):
        from urllib.request import ProxyHandler, build_opener
        middle = process_variant(free_port(), ['dependency'])
        self.data['nodes'].append({'id': 'middle', 'kind': 'application', 'variants': {'local': middle}})
        self.data['profiles']['dummy']['selections']['middle'] = 'local'
        self.data['nodes'][0]['variants']['local']['dependencies'] = ['middle', 'dependency']
        write_registry(self.root, self.data)
        events = []
        result = prepare(self.root, 'main', mode='dummy', emit=events.append)
        self.assertEqual(result['order'], ['dependency', 'middle', 'main'])
        self.assertEqual([e['node'] for e in events if e['phase'] == 'ready'], result['order'])
        port = self.data['nodes'][0]['variants']['local']['endpoints']['http']['bind']['port']
        with build_opener(ProxyHandler({})).open(f'http://127.0.0.1:{port}/') as response:
            self.assertEqual(response.read(), b'injected value')
        manifest = (self.root / '.local/injector/session.json').read_text()
        self.assertNotIn('injected value', manifest)
        ids = [resource['pid'] for resource in json.loads(manifest)['resources']]
        stop(self.root)
        self.assertTrue(all(not psutil.pid_exists(pid) for pid in ids))

    def test_timeout_rolls_back_and_never_starts_dependent(self):
        dep = self.data['nodes'][1]['variants']['local']
        dep['execution']['command'] = [sys.executable, '-c', 'import time; time.sleep(60)']
        dep['readiness']['timeoutSeconds'] = 0.3
        write_registry(self.root, self.data)
        events = []
        with self.assertRaisesRegex(RegistryError, 'timed out'):
            prepare(self.root, 'main', mode='dummy', emit=events.append)
        self.assertFalse(any(e.get('node') == 'main' for e in events))
        self.assertFalse((self.root / '.local/injector/session.json').exists())

    def test_launch_and_rollback_failure_preserve_originating_node(self):
        with patch.object(runtime, "_start_process", side_effect=RegistryError("runner admission failed")):
            with self.assertRaises(runtime.ExecutionRequirementError) as failure:
                prepare(self.root, "main", mode="dummy")
            self.assertEqual((failure.exception.node, failure.exception.code), ("dependency", "node_launch_failed"))
            self.assertIn("runner admission failed", str(failure.exception))
            with patch.object(runtime, "_stop", side_effect=[None, RegistryError("rollback blocked")]):
                with self.assertRaises(runtime.ExecutionRequirementError) as failure:
                    prepare(self.root, "main", mode="dummy")
            self.assertEqual((failure.exception.node, failure.exception.code), ("dependency", "rollback_failed"))
            self.assertIn("runner admission failed", str(failure.exception))
            self.assertIn("rollback blocked", str(failure.exception))

    def test_early_exit_is_failure(self):
        script = 'import sys; sys.stderr.buffer.write(b"A"*100000 + b"\\nmissing required setting\\n"); raise SystemExit(3)'
        self.data['nodes'][1]['variants']['local']['execution']['command'] = [sys.executable, '-c', script]
        write_registry(self.root, self.data)
        log = runtime_directory(self.root) / 'process-dependency.log'
        with self.assertRaisesRegex(RegistryError, 'dependency: .*exited.*local diagnostics') as failure:
            prepare(self.root, 'main', mode='dummy')
        self.assertIn(str(log.resolve()), str(failure.exception))
        self.assertNotIn('missing required setting', str(failure.exception))
        content = log.read_bytes()
        self.assertLessEqual(len(content), 64 * 1024 + len(b'Exit code: 3\n'))
        self.assertTrue(content.startswith(b'Exit code: 3\n'))
        self.assertTrue(content.endswith(b'missing required setting\n'))

    def test_launcher_exit_cleans_up_child_process(self):
        pid_file = self.root / 'child.pid'
        script = ('import pathlib,subprocess,sys; '
                  'child=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"]); '
                  f'pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))')
        self.data['nodes'][1]['variants']['local']['execution']['command'] = [sys.executable, '-c', script]
        write_registry(self.root, self.data)
        with self.assertRaisesRegex(RegistryError, 'exited'):
            prepare(self.root, 'main', mode='dummy')
        try:
            child = psutil.Process(int(pid_file.read_text()))
        except psutil.NoSuchProcess:
            return
        try:
            child.wait(timeout=3)
        finally:
            if child.is_running():
                child.kill()

    def test_preflight_checks_all_commands_before_starting(self):
        self.data['nodes'][0]['variants']['local']['execution']['command'] = ['nonexistent-injector-test-command']
        write_registry(self.root, self.data)
        events = []
        with self.assertRaisesRegex(RegistryError, 'unavailable'):
            prepare(self.root, 'main', mode='dummy', emit=events.append)
        self.assertEqual(events, [])

    def test_relative_executable_is_resolved_from_working_directory(self):
        working = self.root / 'module with spaces'
        working.mkdir()
        dependency = self.data['nodes'][1]['variants']['local']
        (working / 'worker.py').write_text(dependency['execution']['command'][2], encoding='utf-8')
        if os.name == 'nt':
            launcher = working / 'launch.cmd'
            launcher.write_text(f'@"{sys.executable}" worker.py\n', encoding='utf-8')
        else:
            launcher = working / 'launch.sh'
            launcher.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} worker.py\n', encoding='utf-8')
            launcher.chmod(0o755)
        dependency['execution'].update(command=['./' + launcher.name], workingDirectory=working.name)
        dependency['env'] = {'PATH': '.'}
        write_registry(self.root, self.data)
        self.assertEqual(prepare(self.root, 'main', mode='dummy')['status'], 'ready')
        dependency['execution']['command'] = [launcher.stem if os.name == 'nt' else launcher.name]
        write_registry(self.root, self.data)
        self.assertEqual(prepare(self.root, 'main', mode='dummy')['status'], 'ready')

    def test_busy_port_does_not_touch_foreign_listener(self):
        port = self.data['nodes'][1]['variants']['local']['endpoints']['http']['bind']['port']
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', port))
            listener.listen()
            with self.assertRaisesRegex(RegistryError, 'already in use'):
                prepare(self.root, 'main', mode='dummy')
            self.assertEqual(listener.getsockname()[1], port)

    def test_exited_runner_does_not_make_a_runtime_ready(self):
        resource = {"type": "process", "node": "worker", "pid": 123, "created": 1.0}
        session = {"resources": [resource]}
        variant = {"execution": {"type": "process"}}
        prepared = [("worker", variant, None, None, None, None)]
        process = Mock()
        process.status.return_value = runtime.psutil.STATUS_ZOMBIE
        with (patch.object(runtime, "_owned_process", return_value=process),
              patch.object(runtime, "_ready", return_value=True)):
            self.assertFalse(runtime._runtime_ready(session, prepared))

    def test_intellij_target_ready_after_dependencies(self):
        main = self.data['nodes'][0]['variants']['local']
        app = self.root / 'apps' / 'example app'
        app.mkdir(parents=True)
        main['execution'] = {'type': 'intellij', 'projectPath': r'apps\example app', 'module': 'probe', 'mainClass': 'example.Main'}
        dependency = self.data['nodes'][1]['variants']['local']
        dependency['execution']['workingDirectory'] = r'apps\example app'
        main['vmProperties'] = {'probe.value': 'hello world'}
        write_registry(self.root, self.data)
        events = []
        result = prepare(self.root, 'main', mode='dummy', emit=events.append)
        run_path = Path(result['runConfiguration'])
        self.assertEqual(run_path.parent, app.resolve() / '.run')
        self.assertTrue(run_path.is_file())
        self.assertLess(next(i for i,e in enumerate(events) if e.get('phase') == 'ready'),
                        next(i for i,e in enumerate(events) if e.get('phase') == 'debug-ready'))
        self.assertIn('probe.value=hello world', Path(result['runConfiguration']).read_text())

    def test_external_registry_keeps_setup_artifacts_out_of_the_worktree(self):
        storage = self.root / 'registry library'
        storage.mkdir()
        worktree = self.root / 'worktree'
        module = worktree / 'app'
        module.mkdir(parents=True)
        main = self.data['nodes'].pop(0)
        variant = main['variants']['local']
        variant['execution'] = {'type': 'intellij', 'projectPath': 'app', 'module': 'probe',
                                'mainClass': 'example.Main'}
        variant['springProperties'] = {'demo.message': 'external registry'}
        self.data['schemaVersion'] = '1.1'
        self.data['nodeFiles'] = ['main.json']
        (storage / 'main.json').write_text(json.dumps(main), encoding='utf-8')
        write_registry(storage, self.data)
        registry = storage / 'my registry.json'
        (storage / 'registry.json').rename(registry)
        directory = runtime_directory(worktree, registry)
        self.assertEqual(runtime_directory(worktree, storage), runtime_directory(worktree, storage / 'registry.json'))
        self.assertNotEqual(directory, runtime_directory(worktree, storage))
        self.assertNotEqual(directory, runtime_directory(self.root, storage))
        try:
            result = prepare(worktree, 'main', 'dummy', registry=registry)
            self.assertTrue(result['externalRunConfiguration'])
            self.assertTrue(Path(result['runConfiguration']).is_relative_to(directory))
            self.assertTrue((directory / 'dummy/main/spring-overrides.yml').is_file())
            self.assertTrue((directory / 'session.json').is_file())
        finally:
            stop(worktree, registry=registry)
        self.assertFalse((directory / 'session.json').exists())
        self.assertEqual(list(worktree.iterdir()), [module])
        self.assertFalse(list(module.iterdir()))

    def test_plain_intellij_preserves_explicit_spring_location(self):
        main = self.data['nodes'][0]['variants']['local']
        main['execution'] = {'type': 'intellij', 'projectPath': '.', 'module': 'probe', 'mainClass': 'example.Main'}
        main['vmProperties'] = {'spring.config.additional-location': 'file:./local-config/'}
        write_registry(self.root, self.data)
        result = prepare(self.root, 'main', mode='dummy')
        self.assertIn('file:./local-config/', Path(result['runConfiguration']).read_text())

    def test_explicit_intellij_xml_is_replaced_after_prepare_with_external_registry(self):
        worktree = self.root / 'source worktree'
        app = worktree / 'app'
        app.mkdir(parents=True)
        self.data['schemaVersion'] = '1.1'
        main = self.data['nodes'][0]['variants']['local']
        main['execution'] = {'type': 'intellij', 'projectPath': 'app', 'module': 'probe', 'mainClass': 'example.Main'}
        main['springProperties'] = {'demo.message': 'replacement value'}
        write_registry(self.root, self.data)
        registry = self.root / 'registry.json'
        relative = Path('.idea/runConfigurations/Local Debug.xml')
        output = app / relative
        output.parent.mkdir(parents=True)
        original = '<component name="ProjectRunConfigurationManager"><configuration name="Local Debug"/></component>'
        output.write_text(original, encoding='utf-8')
        report = check_requirements(worktree, 'main', 'dummy', registry=registry, run_config_path=relative)
        self.assertEqual(Path(report['intellij']['runConfiguration']), output.resolve())
        self.assertFalse(report['intellij']['externalRunConfiguration'])
        outside = check_requirements(worktree, 'main', 'dummy', registry=registry, run_config_path=self.root / 'outside.xml')
        self.assertTrue(outside['intellij']['externalRunConfiguration'])
        self.assertEqual(output.read_text(encoding='utf-8'), original)
        try:
            result = prepare(worktree, 'main', 'dummy', registry=registry, run_config_path=output)
            self.assertEqual(Path(result['runConfiguration']), output.resolve())
            self.assertEqual(result['runConfigurationName'], 'Local Debug')
            self.assertFalse(result['externalRunConfiguration'])
            xml = output.read_text(encoding='utf-8')
            self.assertIn('name="Local Debug"', xml)
            self.assertIn('value="example.Main"', xml)
            yaml_file = runtime_directory(worktree, registry) / 'dummy/main/spring-overrides.yml'
            self.assertIn(yaml_file.as_uri(), xml)
            self.assertTrue(yaml_file.is_file())
            self.assertFalse((app / '.run').exists())
        finally:
            stop(worktree, registry=registry)

    def test_reprepare_stops_previous_owned_processes(self):
        prepare(self.root, 'main', mode='dummy')
        old = json.loads((self.root / '.local/injector/session.json').read_text())
        prepare(self.root, 'main', mode='dummy')
        self.assertTrue(all(not psutil.pid_exists(r['pid']) for r in old['resources']))

    def test_registry_only_cli_prepares_config_and_honors_worktree_override(self):
        storage = self.root / 'registry storage'
        storage.mkdir()
        source = self.root / 'main checkout'
        worktree = self.root / 'another checkout'
        for checkout in (source, worktree):
            (checkout / 'module/config').mkdir(parents=True)
        main = self.data['nodes'][0]
        variant = main['variants']['local']
        relative = '.run/App.run.xml'
        variant.update(execution={'type': 'intellij', 'projectPath': 'module', 'module': 'probe',
                                  'mainClass': 'example.Main', 'runConfigPath': relative,
                                  'workingDirectory': 'module/config'}, dependencies=[])
        selected = {'targets': ['main'], 'selections': {'main': 'local'}}
        (storage / 'main.json').write_text(json.dumps(main), encoding='utf-8')
        registry = storage / 'settings.json'
        data = {'schemaVersion': '1.0', 'projectRoot': '../main checkout', 'defaultProfile': 'daily',
                'profiles': {'other': selected, 'daily': selected}, 'nodeFiles': ['main.json']}
        registry.write_text(json.dumps(data), encoding='utf-8')
        cli = [sys.executable, str(Path(__file__).resolve().parents[1] / 'injector.py')]

        def run(command, *args, check=True):
            return subprocess.run([*cli, command, *args, '--registry', str(registry)], capture_output=True,
                                  text=True, check=check, cwd=storage)

        output = source / 'module' / relative
        alternate = worktree / 'module' / relative
        try:
            plan = json.loads(run('plan', 'main').stdout)
            self.assertEqual(plan['profile'], 'daily')
            self.assertEqual(plan['steps'][0]['runConfigPath'], relative)
            report = json.loads(run('check', 'main').stdout)
            self.assertEqual(Path(report['intellij']['runConfiguration']), output)
            self.assertFalse(output.exists())
            run('prepare', 'main')
            self.assertIn('example.Main', output.read_text(encoding='utf-8'))
            self.assertIn('name="WORKING_DIRECTORY" value="$PROJECT_DIR$/config"', output.read_text(encoding='utf-8'))
            self.assertFalse(alternate.exists())
            run('prepare', 'main', '--project', str(worktree))
            self.assertIn('example.Main', alternate.read_text(encoding='utf-8'))
            self.assertTrue(output.exists())
            arguments = shlex.split(json.loads(run('ide-tool', 'main').stdout)['arguments'])
            fingerprint = arguments[arguments.index('--expected-config') + 1]
            variant['execution']['runConfigPath'] = '.run/Relocated.run.xml'
            (storage / 'main.json').write_text(json.dumps(main), encoding='utf-8')
            stale = run('prepare', 'main', '--expected-config', fingerprint, check=False)
            self.assertEqual(stale.returncode, 1)
            self.assertIn('regenerate the IDE task', stale.stderr)
            variant['execution']['runConfigPath'] = '../escape.xml'
            (storage / 'main.json').write_text(json.dumps(main), encoding='utf-8')
            invalid = run('check', 'main', check=False)
            self.assertEqual(invalid.returncode, 1)
            self.assertIn('runConfigPath: path escapes', invalid.stderr)
        finally:
            run('stop', check=False)
            run('stop', '--project', str(worktree), check=False)

    def test_reprepare_with_foreign_port_preserves_session_and_ide_settings(self):
        main = self.data['nodes'][0]['variants']['local']
        main['execution'] = {'type': 'intellij', 'projectPath': '.', 'module': 'probe', 'mainClass': 'example.Main'}
        write_registry(self.root, self.data)
        config = Path(prepare(self.root, 'main', mode='dummy')['runConfiguration'])
        session = self.root / '.local/injector/session.json'
        old_session, old_config = session.read_bytes(), config.read_bytes()
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            self.data['nodes'][1]['variants']['local'] = process_variant(listener.getsockname()[1])
            main['env']['PROBE_VALUE'] = 'must not be published'
            write_registry(self.root, self.data)
            with self.assertRaisesRegex(RegistryError, 'already in use'):
                prepare(self.root, 'main', mode='dummy')
        self.assertEqual(session.read_bytes(), old_session)
        self.assertEqual(config.read_bytes(), old_config)
        self.assertTrue(all(psutil.pid_exists(resource['pid']) for resource in json.loads(old_session)['resources']))

    def test_preflight_normalizes_mapped_listeners_and_checks_cross_family_ownership(self):
        port = 10001
        prepared = [('main', process_variant(port), None, None, None, None)]
        with (patch.object(runtime, "_occupied") as occupied,
              patch.object(runtime, "_owned_listeners") as owned,
              patch("injector_core.sandbox_inventory.port_listeners") as inventory):
            occupied.return_value = ("127.0.0.1", port)
            owned.return_value = {("::ffff:127.0.0.1", port)}
            runtime._check_host_ports(prepared, {})
            occupied.return_value = ("::ffff:127.0.0.1", port)
            owned.return_value = {("0.0.0.0", port)}
            runtime._check_host_ports(prepared, {})
            inventory.assert_not_called()

            owned.return_value = {("::", port)}
            inventory.return_value = ([], True)
            runtime._check_host_ports(prepared, {})
            inventory.return_value = ([], False)
            with self.assertRaisesRegex(RegistryError, "port is already in use"):
                runtime._check_host_ports(prepared, {})

            occupied.return_value = ("::1", port)
            owned.return_value = {("0.0.0.0", port)}
            with self.assertRaisesRegex(RegistryError, "port is already in use"):
                runtime._check_host_ports(prepared, {})

    def test_restart_and_attribution_share_only_live_session_bindings(self):
        from injector_core.sandbox_inventory import port_owners

        def container(node, port, *, session='active', running=True):
            binding = {'HostIp': '::ffff:127.0.0.1', 'HostPort': str(port)}
            return {'Config': {'Labels': {'io.injector.session': session, 'io.injector.node': node}},
                    'State': {'Running': running}, 'NetworkSettings': {'Ports': {'80/tcp': [binding]}}}

        manifest = {'id': 'active', 'containerIdentity': 'engine',
                    'resources': [{'node': node, 'type': 'compose'} for node in ('db', 'cache')]}
        records = [container('db', 10001), container('cache', 10002, running=False),
                   container('db', 10003, session='other'), container('untracked', 10004)]
        with (patch.object(runtime, '_containers', return_value=[0, 1, 2, 3]) as listing,
              patch.object(runtime, '_podman_inspect', side_effect=lambda ids: (records[i] for i in ids)) as inspect):
            self.assertEqual(runtime._owned_listeners(manifest), {('::ffff:127.0.0.1', 10001)})
            listing.assert_called_once_with('io.injector.session=active')
            inspect.assert_called_once_with([0, 1, 2, 3])
            for port in range(10001, 10005):
                owners = port_owners([(manifest, {'db', 'cache'})], '127.0.0.1', port, 'tcp', 'engine')
                self.assertEqual(list(owners), [('active', 'db', 'compose')] if port == 10001 else [])

    def test_no_ownership_exemption_when_the_os_cannot_read_listeners(self):
        process = SimpleNamespace(pid=42, children=lambda recursive: [])
        with (patch.object(runtime, '_owned_process', return_value=process),
              patch.object(runtime, '_occupied', return_value=('127.0.0.1', 10001))):
            def unavailable(transport):
                raise RuntimeError("GetExtendedTcpTable failed")

            process.net_connections = unavailable
            prepared = [('main', process_variant(10001), None, None, None, None)]
            with self.assertRaisesRegex(RegistryError, "port is already in use"):
                runtime._check_host_ports(prepared, {'id': 'abc', 'resources': [{'type': 'process'}]})

    def test_failed_start_does_not_publish_ide_settings(self):
        self.data['schemaVersion'] = '1.1'
        main = self.data['nodes'][0]['variants']['local']
        main['execution'] = {'type': 'intellij', 'projectPath': '.', 'module': 'probe', 'mainClass': 'example.Main'}
        main['springProperties'] = {'demo.message': 'original value'}
        write_registry(self.root, self.data)
        config = Path(prepare(self.root, 'main', mode='dummy')['runConfiguration'])
        spring = self.root / '.local/injector/dummy/main/spring-overrides.yml'
        old_config = config.read_bytes()
        old_spring = spring.read_bytes()
        main['env']['PROBE_VALUE'] = 'must not be published'
        main['springProperties']['demo.message'] = 'replacement value'
        dependency = self.data['nodes'][1]['variants']['local']
        dependency['execution']['command'] = [sys.executable, '-c', 'raise SystemExit(3)']
        write_registry(self.root, self.data)
        with self.assertRaisesRegex(RegistryError, 'exited'):
            prepare(self.root, 'main', mode='dummy')
        self.assertEqual(config.read_bytes(), old_config)
        self.assertEqual(spring.read_bytes(), old_spring)

    def test_pid_reuse_guard(self):
        directory = self.root / '.local/injector'
        directory.mkdir(parents=True)
        manifest = directory / 'session.json'
        manifest.write_text(json.dumps({'id': 'test', 'resources': [
            {'node': 'foreign', 'type': 'process', 'pid': os.getpid(), 'created': 0}]}))
        try:
            with self.assertRaisesRegex(RegistryError, 'identity changed'):
                stop(self.root)
        finally:
            manifest.unlink()

    def test_darwin_stop_only_ignores_permission_error_for_exited_group(self):
        resource = {"pid": 1234, "runner": "process"}
        zombie = SimpleNamespace(pid=1234, info={"status": psutil.STATUS_ZOMBIE})
        live = SimpleNamespace(pid=1235, info={"status": psutil.STATUS_RUNNING})
        with (patch.object(runtime.os, "name", "posix"), patch.object(runtime.sys, "platform", "darwin"),
              patch.object(runtime, "_owned_process") as owned,
              patch.object(runtime.os, "killpg", create=True, side_effect=PermissionError),
              patch.object(runtime.os, "getpgid", create=True, return_value=1234),
              patch.object(psutil, "process_iter", side_effect=[[zombie], [zombie, live]])):
            owned.return_value.children.return_value = []
            runtime._stop_process(resource)
            with self.assertRaises(PermissionError):
                runtime._stop_process(resource)

    def test_detached_stop_does_not_wait_for_zombies_or_signal_them_again(self):
        process = Mock()
        process.children.return_value = []
        process.status.return_value = psutil.STATUS_ZOMBIE
        with (patch.object(runtime.os, "name", "posix"), patch.object(runtime, "_owned_process", return_value=process),
              patch.object(runtime.os, "killpg", create=True) as signal_group,
              patch.object(runtime.time, "sleep") as sleep):
            runtime._stop_process({"pid": 1234, "runner": "test"})
        signal_group.assert_called_once_with(1234, runtime.signal.SIGTERM)
        sleep.assert_not_called()

    def test_windows_transient_extended_path_is_rechecked_for_containment(self):
        root = PureWindowsPath("C:/session")
        path = Mock(parents=[root])
        path.is_symlink.return_value = False
        transient = PureWindowsPath("//?/C:/session/environment.json")
        with patch.object(runtime.os, "name", "nt"):
            path.resolve.side_effect = [transient, root / "environment.json"]
            runtime._artifact_path(root, path)
            path.resolve.side_effect = [transient, PureWindowsPath("C:/elsewhere/environment.json")]
            with self.assertRaisesRegex(RegistryError, "escapes the project"):
                runtime._artifact_path(root, path)

    def test_mode_ambiguity_requires_profile(self):
        self.data['profiles']['mock'] = self.data['profiles']['dummy']
        write_registry(self.root, self.data)
        with self.assertRaisesRegex(RegistryError, 'exactly one'):
            select_plan(self.root, 'main', mode='dummy')
        self.assertEqual(select_plan(self.root, 'main', profile='dummy')[1]['targets'], ['main'])

    def test_default_registry_paths_share_the_same_session(self):
        path = self.root / 'registry.json'
        self.assertEqual(runtime_directory(self.root, path), runtime_directory(self.root))
        self.assertEqual(runtime_directory(self.root, self.root), runtime_directory(self.root))
        for start_registry, stop_registry in ((path, None), (None, self.root)):
            prepare(self.root, 'main', 'dummy', registry=start_registry)
            manifest = runtime_directory(self.root) / 'session.json'
            resources = json.loads(manifest.read_bytes())['resources']
            stop(self.root, registry=stop_registry)
            self.assertFalse(manifest.exists())
            self.assertTrue(all(not psutil.pid_exists(resource['pid']) for resource in resources))

    def test_stop_recovers_a_legacy_explicit_default_session(self):
        prepare(self.root, 'main', 'dummy')
        manifest = runtime_directory(self.root) / 'session.json'
        resources = json.loads(manifest.read_bytes())['resources']
        legacy = partitioned_runtime_directory(self.root, self.root.resolve() / 'registry.json')
        legacy.mkdir()
        migrated = manifest.replace(legacy / 'session.json')
        stop(self.root)
        self.assertFalse(migrated.exists())
        self.assertTrue(all(not psutil.pid_exists(resource['pid']) for resource in resources))

    def test_project_lock_rejects_concurrent_mutations(self):
        with _lock(_directory(self.root)):
            with self.assertRaisesRegex(RegistryError, 'another prepare or stop'):
                prepare(self.root, 'main', mode='dummy')


if __name__ == '__main__':
    unittest.main()
