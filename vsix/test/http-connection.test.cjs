'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const Module = require('node:module');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');

// Exercise the real configuration command, controllers and refresh gate.
// Only the host UI, SecretStorage and transport are simulated.
test('HTTP consent precedes PAT entry, survives restart and never follows a changed site', async t => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'cockpit-http-'));
  t.after(() => fs.rm(root, {recursive: true, force: true}));
  const pat = 'nap_fixture_for_http_consent_only', origin = 'http://gateway.example.test:3000';
  const commands = new Map(), prompts = [], errors = [], calls = [];
  let stored, address = origin, accept = false, tree;
  const disposable = () => ({dispose() {}});
  const vscode = {
    EventEmitter: class {fire() {} dispose() {}}, TreeItem: class {}, StatusBarAlignment: {},
    MarkdownString: class {appendText() {}},
    commands: {
      registerCommand(id, action) {commands.set(id, action); return disposable();},
      async executeCommand() {}
    },
    window: {
      createStatusBarItem: () => ({...disposable(), show() {}, hide() {}}),
      createTreeView(id) {
        const view = disposable();
        if (id.endsWith('.account')) tree = view;
        return view;
      },
      onDidChangeActiveTextEditor: disposable,
      async showInputBox(opts) {
        prompts.push(opts.password ? 'pat' : 'site');
        const value = opts.password ? pat : address;
        assert.equal(opts.validateInput(value), undefined);
        return value;
      },
      async showWarningMessage(message, opts, choice) {
        assert.equal(opts.modal, true);
        assert.match(opts.detail, /明文/);
        prompts.push('warn:' + new URL(address).origin);
        assert.ok(message.includes(new URL(address).origin));
        return accept ? choice : undefined;
      },
      showErrorMessage: message => errors.push(message)
    },
    languages: {registerCodeLensProvider: disposable},
    workspace: {getConfiguration: () => ({get: () => 0}), onDidChangeConfiguration: disposable, onDidCloseTextDocument: disposable}
  };
  const original = Module._load;
  Module._load = function (id, ...args) {return id === 'vscode' ? vscode : original.call(this, id, ...args);};
  let activate;
  try {({activate} = require('../dist/extension'));} finally {Module._load = original;}
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    calls.push(url.href);
    assert.equal(options.redirect, 'manual');
    assert.equal(options.headers.Authorization, url.pathname === '/api/status' ? undefined : 'Bearer ' + pat);
    const data = url.pathname === '/api/user/self'
      ? {id: 1, username: 'test', status: 1, quota: 2500000, used_quota: 10, request_count: 3}
      : url.pathname === '/api/status' ? {quota_per_unit: 500000} : {total: 0, items: []};
    return Response.json({success: true, data});
  });
  const context = {
    subscriptions: [], globalStorageUri: {fsPath: root},
    secrets: {get: async () => stored, async store(_key, value) {stored = value;}, onDidChange: disposable}
  };
  const unload = () => context.subscriptions.splice(0).forEach(d => d.dispose());
  const run = name => commands.get('newApiCockpitBalance.' + name)();
  t.after(unload);
  await activate(context);
  await run('connect');
  assert.deepEqual(prompts.splice(0), ['site', 'warn:' + origin]);
  assert.equal(stored, undefined);
  assert.deepEqual(calls, []);
  accept = true;
  await run('connect');
  assert.deepEqual(prompts.splice(0), ['site', 'warn:' + origin, 'pat']);
  assert.equal(tree.description, origin);
  assert.deepEqual(calls.splice(0), [origin + '/api/user/self', origin + '/api/status']);
  const saved = stored;
  unload();
  await activate(context);
  await run('keysRefresh');
  assert.deepEqual(prompts, []);
  assert.deepEqual(calls.splice(0), [origin + '/api/token/?p=1&page_size=50']);
  accept = false;
  address = 'http://gateway.example.test:4000';
  await run('connect');
  assert.deepEqual(prompts.splice(0), ['site', 'warn:' + address]);
  assert.equal(stored, saved);
  assert.deepEqual(calls, []);
  assert.deepEqual(errors, []);
  unload();
  stored = JSON.stringify({...JSON.parse(saved), endpoint: address});
  await activate(context);
  await run('keysRefresh');
  assert.deepEqual(calls, []);
  assert.match(errors[0], /重新配置/);
});
