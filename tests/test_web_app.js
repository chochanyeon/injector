const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const app = fs.readFileSync(path.join(__dirname, '../injector_core/web/app.js'), 'utf8');

function browser(fetch) {
  const elements = new Map();
  const timers = [];
  const comparisons = [];
  let startup = true;
  const element = id => {
    if (!elements.has(id)) elements.set(id, {
      value: '', textContent: '', children: [], dataset: {}, addEventListener() {}, focus() {},
      replaceChildren(...children) { this.children = children; }
    });
    return elements.get(id);
  };
  const context = vm.createContext({
    document: {getElementById: element, createElement: () => ({textContent: '', dataset:{}})},
    window: {addEventListener() {}},
    DependencyGraph: class { showComparison(report) { comparisons.push(report); } },
    URLSearchParams,
    TextDecoder,
    clearTimeout() {},
    setTimeout: callback => timers.push(callback),
    fetch: (url, options) => {
      if (url === '/api/info' && startup) {
        startup = false;
        return new Promise(() => {});
      }
      return fetch(url, options);
    }
  });
  vm.runInContext(app, context);
  return {element, timers, comparisons, run: code => vm.runInContext(code, context)};
}

test('Docker monitoring renews an expired server token and shows running containers when the plan has no matches', async () => {
  const calls = [];
  const page = browser(async (url, options) => {
    calls.push([url, options.headers?.['X-Injector-Token']]);
    if (url === '/api/info') return {ok:true, json:async () => ({token:'new'})};
    if (options.headers['X-Injector-Token'] === 'old') {
      return {ok:false, status:403, json:async () => ({error:'local control token required'})};
    }
    const input = JSON.parse(options.body);
    return {ok:true, json:async () => ({containers:input.scope === 'all'
      ? [{name:'existing-cache', id:'one', status:'ready'}] : [{node:'cache', id:'old-cache', status:'exited'}]})};
  });
  await page.run('token = "old"; monitorContainers(++containerRequest, {target:"app"}, new Map(), true)');
  assert.deepEqual(calls, [['/api/containers', 'old'], ['/api/info', undefined],
    ['/api/containers', 'new'], ['/api/containers', 'new']]);
  assert.match(page.element('docker-readiness').textContent, /Compose 일치 없음/);
  assert.match(page.element('docker-containers').children[0].textContent, /existing-cache/);
});

test('a stop job started with a path alias reaches its terminal state on the dashboard', async () => {
  const page = browser(async url => ({ok: true, json: async () => url === '/api/stop' ? {id:'own'}
    : {id:'own', action:'stop', status:'succeeded', context:{project:'C:\\canonical', registry:''},
      events:[{node:'cache', phase:'stopping'}, {node:'cache', phase:'stopped'}], result:{status:'stopped'}}}));
  page.element('project').value = '.';
  const phase = {};
  page.element('plan').children = [{dataset:{node:'cache'}, querySelector:() => phase}];
  await page.run('run("stop")');
  assert.equal(page.element('badge').textContent, '종료됨');
  assert.equal(phase.textContent, '종료됨');
  assert.doesNotMatch(page.element('result').textContent, /종료 중/);
  assert.match(page.element('events').textContent, /cache · 종료됨/);
});

test('a successful prepare keeps the completed progress and highlights the result', async () => {
  const page = browser(() => {});
  const rows = ['cache', 'app'].map(node => ({dataset:{node}, querySelector:() => ({})}));
  page.element('plan').children = rows;
  await page.run(`showExecution({action:'prepare', status:'succeeded', result:{status:'ready', order:['cache','app']},
    events:[{node:'cache', phase:'ready'}, {node:'app', phase:'debug-ready'}]})`);
  assert.equal(page.element('progress').hidden, false);
  assert.equal(page.element('progress').value, 2);
  assert.equal(page.element('result').dataset.state, 'ready');
  assert.match(page.element('result').textContent, /준비 완료 · 2개 노드/);
});

test('container monitoring drops stale results and recovers after a Docker error', async () => {
  const responses = [];
  const page = browser(url => {
    assert.equal(url, '/api/containers');
    return new Promise(resolve => responses.push(resolve));
  });
  const ok = status => ({ok: true, json: async () => ({containers:[{node:'cache', id:'1', name:'redis', status}]})});
  const first = page.run('monitorContainers(++containerRequest, {scope:"all"})');
  const next = page.run('monitorContainers(++containerRequest, {scope:"all"})');
  responses[1](ok('waiting'));
  await next;
  responses[0](ok('ready'));
  await first;
  const list = page.element('docker-containers');
  assert.equal(list.children[0].dataset.state, 'waiting');
  assert.equal(page.timers.length, 1);
  const failed = page.timers.shift()();
  responses[2]({ok:false, json:async () => ({error:'Docker unavailable'})});
  await failed;
  assert.equal(list.children.length, 0);
  assert.match(page.element('docker-updated').textContent, /Docker unavailable/);
  const recovered = page.timers.shift()();
  responses[3](ok('ready'));
  await recovered;
  assert.match(list.children[0].textContent, /준비 완료 · 최초 확인/);
});

test('a failed status request is retried without starting another job', async () => {
  let requests = 0;
  const page = browser(async url => {
    assert.equal(url, '/api/job');
    requests++;
    if (requests === 2) throw new Error('connection lost');
    return {ok: true, json: async () => requests === 1
      ? {status: 'running', events: []}
      : {status: 'succeeded', events: [], result: {status: 'ready'}}};
  });

  page.element('project').value = 'C:\\source';

  await page.run('planReady = true; poll()');
  await page.timers.shift()();
  assert.equal(page.element('stop').disabled, true);
  assert.equal(page.timers.length, 1);
  await page.timers.shift()();
  assert.equal(page.element('stop').disabled, false);
  assert.equal(page.element('prepare').disabled, false);
  assert.equal(page.timers.length, 0);
  assert.equal(requests, 3);
});

test('IntelliJ results identify the module and main class for IDE confirmation', async () => {
  const page = browser(async url => {
    assert.equal(url, '/api/check');
    return {ok: true, json: async () => ({order: ['main'],
      intellij: {module: 'missing-module', mainClass: 'example.Absent'}})};
  });
  await page.run('checkRequirements()');
  assert.match(page.element('check-result').textContent, /^IDE 확인 필요 .*missing-module.*example\.Absent/);
});

test('registry selection requests the bound project for the exact path returned by the picker', async () => {
  const registry = 'C:\\registries\\app\\local settings.json';
  const page = browser(async url => {
    assert.equal(url, '/api/project/pick');
    return {ok: true, json: async () => ({project: registry})};
  });
  const selection = await page.run('let loaded; load = remember => { loaded = [selection().registry, remember, preferRegistryProject]; }; pickPath("registry").then(() => loaded)');
  assert.deepEqual(Array.from(selection), [registry, true, true]);
});

test('the IntelliJ path picker preserves cancellation and sends the selected path to prepare', async () => {
  const path = 'C:/source tree/IDE/새 구성.xml';
  const requests = [];
  const selections = [null, path];
  const page = browser(async (url, options) => {
    requests.push([url, options?.body ? JSON.parse(options.body) : null]);
    return {ok:true, json:async () => url === '/api/project/pick' ? {project:selections.shift()}
      : url === '/api/prepare' ? {id:'prepared'} : {status:'idle'}};
  });
  page.element('project').value = 'C:/source tree';
  page.element('registry').value = 'C:/settings/registry.json';
  page.element('profile').value = 'dev';
  page.element('target').value = 'app';
  page.element('run-config-path').value = '.idea/runConfigurations/Old.xml';
  await page.element('pick-run-config').onclick();
  assert.equal(page.element('run-config-path').value, '.idea/runConfigurations/Old.xml');
  await page.element('pick-run-config').onclick();
  assert.equal(page.element('run-config-path').value, path);
  assert.deepEqual(requests[1], ['/api/project/pick', {kind:'run-config', project:'C:/source tree',
    registry:'C:/settings/registry.json', profile:'dev', target:'app', variants:{}, runConfigPath:'.idea/runConfigurations/Old.xml'}]);
  await page.element('prepare').onclick();
  assert.deepEqual(requests.map(([url]) => url), ['/api/project/pick', '/api/project/pick', '/api/prepare', '/api/job']);
  assert.equal(requests[2][1].runConfigPath, path);
});

test('manual load saves both paths while startup loads them without saving', async () => {
  const paths = {project: 'C:\\source tree', registry: 'C:\\registries\\local.json'};
  const requests = [];
  const page = browser(async (url, options) => {
    requests.push({url, options});
    return {ok: true, json: async () => ({...paths, profiles: {}})};
  });
  page.element('project').value = paths.project;
  page.element('registry').value = paths.registry;
  await page.run('token = "secret"; targets = () => {}; load()');
  await page.element('load').onclick();
  assert.equal(requests[0].url, '/api/project?' + new URLSearchParams(paths));
  assert.equal(requests[1].url, '/api/project');
  assert.equal(requests[1].options.headers['X-Injector-Token'], 'secret');
  assert.deepEqual(JSON.parse(requests[1].options.body), paths);
});

test('blocked persistence still allows loading the selection read-only', async () => {
  const paths = {project: 'C:\\source', registry: 'C:\\registry.json'};
  const requests = [];
  const page = browser(async (url, options) => {
    requests.push(url);
    return options.method === 'POST'
      ? {ok: false, json: async () => ({error: 'local control token required'})}
      : {ok: true, json: async () => ({...paths, profiles: {}})};
  });
  page.element('project').value = paths.project;
  page.element('registry').value = paths.registry;
  await page.run('targets = () => {}; load(true)');
  assert.deepEqual(requests, ['/api/project', '/api/project?' + new URLSearchParams(paths)]);
  assert.match(page.element('result').textContent, /경로를 불러왔습니다/);
});

test('observation comparison displays both recordings and highlights the reported edge', async () => {
  const before = '{"id":9007199254740992}';
  const after = '{"id":9007199254740993}';
  const edge = {caller:'orders', dependency:'catalog', endpoint:'http'};
  const page = browser(async (url, options) => {
    assert.equal(url, '/api/observations/compare');
    assert.deepEqual(JSON.parse(options.body), {baseline:before, candidate:after});
    return {ok:true, json:async () => ({verdict:'FAIL', profile:'local', edge, baseline:before, candidate:after,
      changes:[{kind:'changed', path:'/target/fields/~1id'}], changeCount:1})};
  });
  const file = text => ({size:text.length, arrayBuffer:async () => new TextEncoder().encode(text)});
  page.element('observation-baseline').files = [file(before)];
  page.element('observation-candidate').files = [file(after)];
  await page.element('observation-compare').onclick();
  assert.equal(page.element('observation-details').hidden, false);
  assert.equal(page.element('observation-after').textContent, after);
  assert.match(page.element('observation-status').textContent, /orders → catalog/);
  assert.match(page.element('observation-changes').children[0].textContent, /~1id/);
  assert.deepEqual(page.comparisons.at(-1).edge, edge);
});

test('a blocked suite identifies the affected worktree and does not overwrite execution status', async () => {
  const page = browser(async (url, options) => {
    assert.equal(url, '/api/suite/check');
    assert.equal(JSON.parse(options.body).candidate, 'C:\\candidate');
    return {ok:true, json:async () => ({phase:'preflight', status:'BLOCKED', suite:'checkout', cases:[{}],
      diagnostics:[{side:'candidate', case:1, node:'orders', variable:'LOCAL_DATABASE', message:'설정 누락'}]})};
  });
  page.element('project').value = 'C:\\baseline';
  page.element('suite-candidate').value = 'C:\\candidate';
  page.element('suite-file').value = 'C:\\settings\\suite.json';
  page.element('result').textContent = '앱이 준비됐습니다.';
  await page.element('suite-check').onclick();
  assert.equal(page.element('result').textContent, '앱이 준비됐습니다.');
  assert.equal(page.element('suite-result').dataset.state, 'error');
  assert.match(page.element('suite-entries').children[0].textContent, /후보.*시나리오 1.*orders.*LOCAL_DATABASE/);
});

test('a completed job for another target cannot update the current execution view', async () => {
  const project = 'C:\\source';
  const page = browser(async () => ({ok:true, json:async () => ({status:'succeeded', action:'prepare',
    context:{project, registry:'', profile:'local', target:'catalog'}, events:[], result:{status:'ready'}})}));
  page.element('project').value = project;
  page.element('profile').value = 'local';
  page.element('target').value = 'orders';
  page.element('result').textContent = '실행 환경을 준비할 수 있습니다.';
  await page.run('poll()');
  assert.equal(page.element('result').textContent, '실행 환경을 준비할 수 있습니다.');
});
