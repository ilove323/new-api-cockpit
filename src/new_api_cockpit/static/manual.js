/* Personal-token manual. No generation, POST replay, secret preview or storage.
 * Usage: defer manual-guides.js before this file; auth.js owns the global fetch bridge.
 * A KEY exists only inside one explicit copy operation and the requested clipboard item.
 */
(() => {
  'use strict';
  const $ = id => document.getElementById(`manual-${id}`);
  if (!$('page')) return;
  if (typeof location.hash === 'string' && location.hash.startsWith('#manual-mcp')) {
    location.replace('/cockpit/tools' + location.hash);
    return;
  }
  const protocolNames = {
    chat: 'OpenAI Chat Completions（/v1/chat/completions）',
    responses: 'OpenAI Responses（/v1/responses）',
    anthropic: 'Anthropic Messages（/v1/messages）',
  };
  const module = window.CockpitManualGuides;
  const guides = Array.isArray(module?.guides) ? module.guides.filter(guide =>
    typeof guide?.id === 'string' && typeof guide.title === 'string') : [];
  const state = {
    active: true, generation: 0, tokens: [], models: [], tokenId: '', modelId: '',
    guideId: guides[0]?.id || '', protocol: '', platform: 'macos', variant: guides[0]?.variants?.[0]?.id || '', target: 'claude-code', snippet: 0, field: -1,
    previews: [], loadingTokens: false, loadingModels: false, copying: false,
  };
  const controllers = new Set();
  // One placeholder preview and copy action per configuration step. No KEY is
  // retained here; actual credentials exist only inside an explicit copy.
  let examples = [];
  const text = value => typeof value === 'string' ? value : value == null ? '' : String(value);
  const element = (tag, value, className) => {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = text(value);
    if (className) node.className = className;
    return node;
  };
  const option = (value, label) => {
    const node = element('option', label);
    node.value = value;
    return node;
  };
  const message = (id, value, error = false) => {
    const node = $(id);
    node.textContent = value;
    node.hidden = !value;
    node.classList.toggle('error', error);
  };
  const token = () => state.tokens.find(item => String(item.id) === state.tokenId);
  const limitCurrency = window.CockpitReportCurrency.create();
  const syncLimit = limitCurrency.bind('limit', showLimit);
  const model = () => state.models.find(item => item.id === state.modelId);
  const baseGuide = () => guides.find(item => item.id === state.guideId);
  const guide = () => typeof module?.resolve === 'function' && baseGuide()
    ? module.resolve(state.guideId, {platform: state.platform, variant: state.variant, protocol: state.protocol, target: state.target}) : baseGuide();
  const session = () => document.querySelector('meta[name="cockpit-session"]')?.content || '';
  const declared = value => Array.isArray(value) ? [...new Set(value.filter(item => Object.hasOwn(protocolNames, item)))] : [];
  const ready = () => state.active && token()?.usable === true && !!model() && !!guide()
    && !!state.protocol && !!state.previews[state.snippet];
  const canClipboard = () => !!navigator.clipboard
    && (typeof navigator.clipboard.writeText === 'function'
      || (typeof navigator.clipboard.write === 'function' && typeof window.ClipboardItem === 'function'));

  class Cancelled extends Error {}
  function copyMessage(value, error = false) {
    const node = examples[state.snippet]?.status;
    if (!node) return;
    node.textContent = value;
    node.hidden = !value;
    node.classList.toggle('error', error);
  }
  function capture() {
    return {generation: state.generation, session: session(), tokenId: state.tokenId,
      modelId: state.modelId, guideId: state.guideId, protocol: state.protocol,
      platform: state.platform, variant: state.variant, target: state.target, snippet: state.snippet, field: state.field, origin: location.origin};
  }
  function current(snapshot) {
    return state.active && snapshot.generation === state.generation && snapshot.session === session()
      && snapshot.tokenId === state.tokenId && snapshot.modelId === state.modelId
      && snapshot.guideId === state.guideId && snapshot.protocol === state.protocol
      && snapshot.platform === state.platform && snapshot.variant === state.variant && snapshot.snippet === state.snippet && snapshot.field === state.field
      && $('tools').value === state.guideId && $('variant').value === state.variant
      && snapshot.target === state.target && $('target').value === state.target
      && $('token').value === state.tokenId && $('model').value === state.modelId
      && $('protocol').value === state.protocol && $('platform').value === state.platform;
  }
  function invalidate() {
    const interrupted = state.loadingTokens || state.loadingModels;
    if (state.loadingTokens) {
      $('token').replaceChildren(option('', '读取已取消，请刷新令牌')); $('token').value = '';
    }
    if (state.loadingModels) {
      $('model').replaceChildren(option('', '读取已取消，请手动读取模型')); $('model').value = '';
    }
    state.generation++;
    for (const controller of controllers) controller.abort();
    state.loadingTokens = false;
    state.loadingModels = false;
    state.copying = false;
    for (const example of examples.filter(Boolean)) {
      example.status.textContent = ''; example.status.hidden = true;
    }
    if (interrupted) message('load-status', '选择已变化，读取已取消。请手动刷新令牌或读取模型。');
  }
  // One deadline covers fetch, JSON decoding, and (for copies) clipboard completion.
  // Racing the abort also handles a bridge/fixture that has not settled its fetch yet.
  function operation(snapshot) {
    const controller = new AbortController();
    controllers.add(controller);
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; controller.abort(); }, 15000);
    const failure = () => timedOut ? new Error('操作超时，未自动重发。请确认后手动重试。') : new Cancelled();
    let rejectAbort;
    const aborted = new Promise((resolve, reject) => { rejectAbort = reject; });
    // Cancellation may precede the first wait (clipboard constructors can throw).
    aborted.catch(() => {});
    const onAbort = () => rejectAbort(failure());
    controller.signal.addEventListener('abort', onAbort, {once: true});
    const assertCurrent = () => {
      if (!current(snapshot)) throw new Cancelled();
      if (controller.signal.aborted) throw failure();
    };
    return {
      signal: controller.signal, assertCurrent,
      async wait(promise) {
        const result = await Promise.race([promise, aborted]);
        assertCurrent();
        return result;
      },
      cancel() { controller.abort(); },
      dispose() {
        clearTimeout(timer);
        controller.signal.removeEventListener('abort', onAbort);
        controllers.delete(controller);
      },
    };
  }
  function backendError(data, fallback) {
    const value = typeof data?.error === 'string' ? data.error
      : typeof data?.error?.message === 'string' ? data.error.message
      : typeof data?.message === 'string' ? data.message : fallback;
    // Even an error response must not accidentally echo a model KEY into the page.
    return value.replace(/sk-[^\s"'<>`,;:()\[\]{}\\]+/gi, '[KEY 已隐藏]').slice(0, 500);
  }
  async function json(path, body, op) {
    op.assertCurrent();
    // Do not capture rawFetch or use fetchOnce: the shared auth bridge adds the session.
    const response = await op.wait(fetch(path, {
      method: body === undefined ? 'GET' : 'POST', credentials: 'same-origin',
      cache: 'no-store', redirect: 'error', signal: op.signal,
      ...(body === undefined ? {} : {
        headers: {'X-Cockpit-Manual': '1', 'Content-Type': 'application/json'},
        body: JSON.stringify(body),
      }),
    }));
    let data;
    try { data = await op.wait(response.json()); }
    catch (error) {
      if (error instanceof Cancelled || op.signal.aborted) throw error;
      throw new Error('后台返回格式无法读取，请检查服务入口；未自动重发。');
    }
    const failed = !response.ok || data?.success === false || !!data?.error;
    if (failed) {
      const reason = backendError(data, `请求失败（${response.status || '未知状态'}），未自动重发。`);
      if (response.status === 401 || (response.status === 409 && data?.code === 'AUTH_SESSION_CHANGED')) {
        shutdown(reason);
        throw new Cancelled();
      }
      throw new Error(reason);
    }
    return data;
  }
  function controls() {
    $('token').disabled = !state.active || state.loadingTokens || state.tokens.length === 0;
    $('model').disabled = !state.active || token()?.usable !== true || state.loadingModels || state.models.length === 0;
    $('refresh-tokens').disabled = !state.active || state.loadingTokens;
    $('refresh-models').disabled = !state.active || token()?.usable !== true || state.loadingModels || state.loadingTokens;
    $('platform').disabled = !state.active;
    $('variant').disabled = !state.active;
    $('target').disabled = !state.active;
    $('protocol').disabled = !state.active || !model() || !state.protocol;
    for (const example of examples.filter(Boolean)) {
      const block = state.previews[example.index];
      const disabled = !ready() || !block || state.copying || !canClipboard();
      example.button.disabled = disabled || (!!block?.copilotModel && !block.content);
      example.button.textContent = state.copying && state.snippet === example.index && state.field === -1 ? '正在复制…'
        : block?.copilotModel ? '复制模型 JSON'
        : block?.fields ? (block.containsKey ? '复制全部字段（含 KEY）' : '复制全部字段')
          : (['bash', 'powershell'].includes(block?.language) ? '复制命令' : '复制配置') + (block?.containsKey === true ? '（含 KEY）' : '');
      for (const field of example.fields || []) field.button.disabled = disabled;
      if (state.active && !canClipboard() && !example.status.textContent) {
        example.status.textContent = '安全剪贴板不可用，请使用 HTTPS 或本机安全页面并允许剪贴板权限。';
        example.status.hidden = false; example.status.classList.toggle('error', true);
      }
    }
    $('tools').disabled = !state.active || !guides.length;
  }
  function emptyModels(label = '请先选择可用令牌') {
    state.models = [];
    state.modelId = '';
    state.protocol = '';
    state.snippet = 0;
    $('model').replaceChildren(option('', label));
    $('model').value = '';
  }
  function showLimit() {
    const item = token();
    const value = $('limit-value'), note = $('limit-note');
    $('limit-switch').hidden = true;
    note.textContent = '';
    if (!item || item.unlimited_quota) {
      value.textContent = item ? '不限额' : '';
    } else if (item.remain_quota_usd == null) {
      value.textContent = item.remain_quota == null ? '—' : text(item.remain_quota) + ' 额度';
      note.textContent = '站点换算配置不可用，显示原始额度。';
    } else {
      value.textContent = limitCurrency.format(item.remain_quota_usd, 'limit');
      $('limit-switch').hidden = false;
      if (limitCurrency.rate === null) note.textContent = '站点汇率无效，仅显示 USD。';
    }
  }
  function tokenDetails() {
    const item = token();
    showLimit();
    $('token-details').replaceChildren();
    $('token-details').hidden = !item;
    $('token-info').hidden = !item;
    if (!item) return;
    const statuses = {1: '启用', 2: '禁用', 3: '已过期', 4: '额度用尽'};
    const expiry = Number(item.expired_time);
    const pairs = [
      ['名称', item.name || '未命名令牌'], ['脱敏 KEY', item.key_masked],
      ['分组', item.group || '默认分组'], ['状态', item.usable ? '可用' : item.unavailable_reason || statuses[item.status] || '不可用'],
      ['有效期', expiry > 0 && Number.isFinite(expiry) ? new Date(expiry * 1000).toLocaleString('zh-CN') : '不过期'],
    ];
    for (const [label, value] of pairs) {
      const row = element('div'); row.append(element('dt', label), element('dd', value));
      $('token-details').append(row);
    }
  }
  function masked(value) {
    return typeof value === 'string' && /\*|•|…|\.{3}/.test(value) ? value.slice(0, 160) : '已隐藏';
  }
  async function loadTokens() {
    if (!state.active || state.loadingTokens) return;
    invalidate();
    state.tokens = []; state.tokenId = '';
    $('token').replaceChildren(option('', '正在读取本人令牌…')); $('token').value = '';
    emptyModels(); tokenDetails(); renderGuide();
    state.loadingTokens = true; controls(); $('empty').hidden = true;
    message('load-status', '正在读取本人令牌…');
    const snapshot = capture(), op = operation(snapshot);
    try {
      const data = await json('/cockpit/api/manual/tokens', undefined, op);
      if (!Array.isArray(data?.tokens)) throw new Error('后台未返回本人令牌列表。');
      limitCurrency.configure(data.currency_display);
      syncLimit();
      state.tokens = data.tokens.filter(item => Number.isSafeInteger(Number(item?.id)) && Number(item.id) > 0).map(item => ({
        id: Number(item.id), name: text(item.name), key_masked: masked(item.key_masked),
        group: text(item.group), status: item.status, expired_time: item.expired_time,
        remain_quota: item.remain_quota, unlimited_quota: item.unlimited_quota === true,
        remain_quota_usd: data.currency_display ? item.remain_quota_usd : null,
        usable: item.usable === true, unavailable_reason: backendError({error: text(item.unavailable_reason)}, ''),
      }));
      // This link is deliberately New API's personal token page, never cockpit/keys.
      $('token-manager').href = '/keys';
      $('token').replaceChildren(option('', state.tokens.length ? '请选择本人令牌' : '暂无本人令牌'));
      for (const item of state.tokens) {
        $('token').append(option(String(item.id), `${item.name || '未命名令牌'} · ${item.key_masked} · ${item.group || '默认分组'} · ${item.usable ? '可用' : '不可用'}`));
      }
      $('token').value = '';
      $('empty').hidden = state.tokens.some(item => item.usable);
      message('load-status', state.tokens.length ? '请选择本人令牌，只有可用令牌才能读取模型。' : '当前账号还没有令牌。');
    } catch (error) {
      if (current(snapshot) && !(error instanceof Cancelled)) {
        $('token').replaceChildren(option('', '令牌读取失败')); $('token').value = '';
        message('load-status', backendError({error: error.message}, '令牌读取失败，未自动重发。'), true);
      }
    } finally {
      op.dispose();
      if (current(snapshot)) { state.loadingTokens = false; controls(); }
    }
  }
  async function loadModels() {
    if (!state.active || token()?.usable !== true || state.loadingModels) return;
    invalidate(); emptyModels('正在检查所选令牌的模型权限…'); renderGuide();
    state.loadingModels = true; controls();
    message('load-status', '正在读取所选令牌允许使用的模型，不发送付费模型请求…');
    const snapshot = capture(), op = operation(snapshot);
    try {
      const data = await json('/cockpit/api/manual/models', {token_id: Number(snapshot.tokenId)}, op);
      if (!Array.isArray(data?.models)) throw new Error('后台未返回模型列表；不会回退读取全站模型。');
      state.models = data.models.filter(item => typeof item?.id === 'string' && item.id.length > 0)
        .map(item => ({id: item.id}));
      $('model').replaceChildren(option('', state.models.length ? '请选择模型' : '该令牌没有可用模型'));
      for (const item of state.models) $('model').append(option(item.id, item.id));
      $('model').value = '';
      message('load-status', state.models.length ? '' : '该令牌没有可用模型，请检查令牌模型权限和分组。');
    } catch (error) {
      if (current(snapshot) && !(error instanceof Cancelled)) {
        emptyModels('模型读取失败，请查看后台错误');
        message('load-status', backendError({error: error.message}, '模型读取失败，未自动重发。'), true);
      }
    } finally {
      op.dispose();
      if (current(snapshot)) { state.loadingModels = false; renderGuide(); }
    }
  }
  function renderTools() {
    $('tools').replaceChildren();
    for (const item of guides) $('tools').append(option(item.id, item.title + (item.scope ? ' — ' + item.scope : '')));
    $('tools').value = state.guideId;
    if (!guides.length || typeof module?.build !== 'function') message('guides-status', '教程内容暂未加载，暂时不能生成配置。请稍后重新加载页面。', true);
  }
  // HTTPS documentation sources only. GitHub remains repository-restricted.
  const sourceHosts = new Set([
    'learn.chatgpt.com', 'platform.openai.com', 'developers.openai.com',
    'code.claude.com', 'platform.claude.com', 'cursor.com', 'forum.cursor.com',
    'docs.grok.com', 'grok.com', 'code.visualstudio.com',
    'docs.trae.cn', 'docs.qoder.com', 'docs.openclaw.ai',
    'workbuddy.cn', 'codebuddy.cn', 'claude.com', 'hermesagent.com',
    'chatboxai.app', 'curl.se', 'qoder.com',
  ]);
  const githubSources = /^\/(?:farion1231\/cc-switch|chatboxai\/chatbox|openai\/codex|anthropics\/claude-code|NousResearch\/hermes-agent|earendil-works\/pi|deepseek-ai\/deepseek-harness)(?:\/|$)/i;
  function sourceURL(value) {
    if (typeof value !== 'string') return '';
    try {
      const url = new URL(value);
      if (url.protocol !== 'https:' || url.username || url.password || (url.port && url.port !== '443')) return '';
      const host = url.hostname.replace(/^www\./, '');
      return sourceHosts.has(host) || (host === 'github.com' && githubSources.test(url.pathname)) ? url.href : '';
    } catch { return ''; }
  }
  function blocks(snapshot, key) {
    if (typeof module?.build !== 'function') throw new Error('配置生成器暂不可用。');
    const result = module.build(snapshot.guideId, {origin: snapshot.origin, model: snapshot.modelId,
      key, platform: snapshot.platform, variant: snapshot.variant, target: snapshot.target, protocol: snapshot.protocol});
    if (!Array.isArray(result) || result.some(item => typeof item?.content !== 'string')) throw new Error('配置内容格式不完整。');
    return result.map(item => {
      if (item.fields !== undefined && (!Array.isArray(item.fields) || item.fields.some(field =>
        typeof field?.label !== 'string' || typeof field.value !== 'string' || typeof field.containsKey !== 'boolean'))) throw new Error('配置字段格式不完整。');
      return {title: text(item.title) || '配置片段', language: text(item.language), content: item.content,
        containsKey: item.containsKey !== false, destination: text(item.destination), fields: item.fields, copilotModel: item.copilotModel};
    });
  }
  // The gateway catalog lists IDs, not the capabilities required by VS Code.
  // Keep this editor local to one preview; never put a provider KEY in a model.
  function copilotEditor(block, preview, status) {
    const panel = element('fieldset', undefined, 'manual-model-spec');
    panel.append(element('legend', '按模型和渠道实际规格填写'));
    function control(title, name, choices) {
      const label = element('label', title), input = element(choices ? 'select' : 'input');
      input.name = name;
      if (choices) {
        input.append(option('', '请选择'), option('true', '支持'), option('false', '不支持'));
      } else {
        input.type = 'text'; input.inputMode = 'numeric'; input.placeholder = '正整数';
      }
      input.addEventListener(choices ? 'change' : 'input', update);
      label.append(input); panel.append(label);
      return input;
    }
    const context = control('总上下文窗口（Token）', 'contextWindow');
    const output = control('最大输出（Token）', 'maxOutputTokens');
    const tools = control('工具调用', 'toolCalling', true);
    const vision = control('图片输入', 'vision', true);
    const hint = element('p', '', 'hint'), pre = element('pre'), code = element('code');
    pre.tabIndex = 0; pre.setAttribute('aria-label', '模型 JSON，不含 KEY');
    pre.append(code); hint.setAttribute('aria-live', 'polite');
    preview.append(panel, hint, pre);
    function update() {
      const limits = [context.value.trim(), output.value.trim()];
      const [contextWindow, maxOutputTokens] = limits.map(Number);
      const complete = limits.every(Boolean) && tools.value && vision.value;
      const valid = limits.every(s => /^[1-9]\d*$/.test(s) && Number.isSafeInteger(Number(s))) && contextWindow > maxOutputTokens;
      block.content = complete && valid ? JSON.stringify({...block.copilotModel,
        contextWindow, maxOutputTokens, toolCalling: tools.value === 'true', vision: vision.value === 'true'}, null, 2) : '';
      code.textContent = block.content; pre.hidden = !block.content;
      hint.textContent = !complete ? '总窗口包含输入和输出。四项填齐后即可复制完整模型对象。'
        : !valid ? '请输入正整数，最大输出必须小于总窗口。'
          : tools.value === 'false' ? '该模型不支持工具调用，可能不会出现在 Agent 菜单中。' : '只复制一个模型对象，不含 KEY。';
      hint.classList.toggle('error', !!complete && !valid);
      status.textContent = ''; status.hidden = true;
      controls();
    }
    update();
  }
  function exampleView(index, help, error) {
    const block = state.previews[index];
    const container = element('div', undefined, 'manual-step-example');
    container.id = `manual-example-${index}`;
    const hint = element('p', block ? '' : help, 'hint'); hint.hidden = !!block;
    hint.classList.toggle('error', error);
    const preview = element('div', undefined, 'manual-preview'); preview.hidden = !block;
    const heading = element('div', undefined, 'manual-code-heading');
    const title = element('span', block?.destination ? '保存到：' + block.destination : block?.title), language = element('span', block?.copilotModel ? 'JSON' : block?.language, 'hint');
    const pre = element('pre'), code = element('code', block?.content);
    pre.tabIndex = 0; pre.setAttribute('aria-label', block?.title || '仅含占位符的配置示例');
    heading.append(title, language); pre.append(code); preview.append(heading, pre);
    const actions = element('div', undefined, 'manual-copy-actions');
    const button = element('button', '复制配置（含 KEY）', 'button-primary'); button.type = 'button';
    const status = element('p', '', 'manual-copy-status');
    status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite'); status.hidden = true;
    actions.append(button); container.append(hint, preview, actions, status);
    const view = {index, container, button, status, fields: []}; examples[index] = view;
    if (block?.fields) {
      pre.hidden = true;
      const list = element('dl', undefined, 'manual-field-list');
      block.fields.forEach((field, fieldIndex) => {
        const row = element('div', undefined, 'manual-field-row'), value = element('dd');
        value.append(element('code', field.value));
        const fieldButton = element('button', field.containsKey ? '复制 KEY' : '复制'); fieldButton.type = 'button';
        fieldButton.setAttribute('aria-label', '复制 ' + field.label + (field.containsKey ? '（含 KEY）' : ''));
        fieldButton.addEventListener('click', () => { if (examples[index] === view) return copy(index, fieldIndex); });
        const action = element('dd'); action.append(fieldButton);
        row.append(element('dt', field.label), value, action); list.append(row);
        view.fields.push({button: fieldButton, index: fieldIndex});
      });
      preview.append(list);
      if (block.copilotModel) copilotEditor(block, preview, status);
    }
    button.addEventListener('click', () => {
      // Detached buttons from an earlier render cannot start a new KEY read.
      if (examples[index] === view) return copy(index);
    });
    return container;
  }
  function referenceLink(label, url) {
    const href = sourceURL(url);
    if (!href) return null;
    const link = element('a', label);
    link.href = href; link.target = '_blank'; link.rel = 'noopener noreferrer';
    return link;
  }
  function renderGuide() {
    const item = guide(), selectedModel = model();
    const variants = baseGuide()?.variants || [];
    $('variant-control').hidden = variants.length < 2;
    $('variant').replaceChildren(...variants.map(entry => option(entry.id, entry.title)));
    $('variant').value = state.variant;
    $('tool-summary').textContent = item ? item.description + ' 支持协议：' + declared(item.protocols).map(value => protocolNames[value].split('（')[0]).join(' / ') + '。' : '';
    $('platform-help').textContent = item?.platformHint || '';
    $('guide-title').textContent = item?.title || '配置教程';
    $('guide-description').textContent = item?.checkedAt ? '资料核对：' + item.checkedAt : '';
    $('target-control').hidden = item?.id !== 'cc-switch';
    $('target').value = state.target;
    $('protocol-label').textContent = item?.id === 'cc-switch' ? 'CC Switch 上游协议'
      : item ? `${item.title} 使用的协议` : '客户端协议';
    // Model-list metadata is not a client protocol whitelist. Keep all three
    // formats visible, enabling only the selected tool's native configurations.
    const allowed = declared(item?.protocols);
    if (!selectedModel) {
      state.protocol = '';
    } else if (!allowed.includes(state.protocol)) {
      state.protocol = allowed.includes(item?.defaultProtocol) ? item.defaultProtocol : allowed[0] || '';
    }
    $('protocol').replaceChildren();
    for (const [value, label] of Object.entries(protocolNames)) {
      const node = option(value, label);
      node.disabled = !allowed.includes(value);
      $('protocol').append(node);
    }
    $('protocol-help').textContent = item && !allowed.length ? '工具协议配置缺失，请重新加载页面。'
      : item ? (allowed.length === 1 ? '此接入方式使用 ' + protocolNames[allowed[0]] + '，其他协议不能直接替换。'
        : '当前接口：' + (protocolNames[state.protocol] || protocolNames[item.defaultProtocol]) + '。下面的地址和配置随选择更新；模型支持情况以本站渠道为准。') : '';
    $('protocol-help').hidden = !$('protocol-help').textContent;
    $('protocol').value = state.protocol;
    state.previews = [];
    let help = '请选择上方的令牌和模型。', buildError = false;
    if (state.active && token()?.usable === true && selectedModel && item && state.protocol) {
      try {
        const built = blocks(capture(), 'API_KEY');
        const slots = (item.steps || []).flatMap(step => step.snippets || []);
        if (slots.length !== built.length || new Set(slots).size !== built.length
          || slots.some(index => !Number.isSafeInteger(index) || index < 0 || index >= built.length)) {
          throw new Error('Configuration steps must contain each block exactly once');
        }
        state.previews = built;
      } catch { help = '配置示例暂时无法生成；未读取真实 KEY。'; buildError = true; }
    }
    if (state.snippet >= state.previews.length) state.snippet = 0;
    examples = [];
    $('steps').replaceChildren();
    for (const [index, step] of (Array.isArray(item?.steps) ? item.steps : []).entries()) {
      const row = element('li', undefined, 'manual-step'), body = element('div');
      body.append(element('h3', step.title));
      if (step.route) {
        const path = element('div', undefined, 'manual-route');
        for (const name of step.route.split(' → ')) path.append(element('span', name));
        body.append(path);
      }
      body.append(element('p', step.body));
      const links = element('div', undefined, 'manual-step-links');
      const install = index === 0 && referenceLink('打开官方安装说明', item.installURL);
      const helpLink = step.reference && referenceLink(step.reference.title, step.reference.url);
      if (install) links.append(install);
      if (helpLink) links.append(helpLink);
      if (links.children.length) body.append(links);
      for (const snippet of Array.isArray(step.snippets) ? step.snippets : []) {
        if (Number.isSafeInteger(snippet) && snippet >= 0 && !examples[snippet]) {
          body.append(exampleView(snippet, help, buildError));
        }
      }
      row.append(element('span', index + 1, 'manual-step-number'), body);
      const picture = step.image, attribution = picture && referenceLink('官方截图', picture.source);
      // Official screenshots are bundled static assets. No remote image load,
      // HTML injection, arbitrary path, or account data in a third-party request.
      if (attribution && /^\/cockpit\/static\/manual-images\/[a-z0-9-]+\.(?:webp|png)$/.test(picture.src)) {
        const figure = element('figure', undefined, 'manual-screenshot');
        const link = element('a'), img = element('img');
        link.href = picture.src; link.target = '_blank'; link.rel = 'noopener noreferrer';
        link.setAttribute('aria-label', '查看原图：' + picture.alt);
        img.src = picture.src; img.alt = text(picture.alt); img.loading = 'lazy'; img.decoding = 'async';
        if (Number.isSafeInteger(picture.width) && picture.width > 0) img.width = picture.width;
        if (Number.isSafeInteger(picture.height) && picture.height > 0) img.height = picture.height;
        link.append(img);
        const caption = element('figcaption');
        caption.append(element('span', picture.caption), attribution); figure.append(link, caption);
        row.classList.toggle('manual-illustrated', true);
        row.append(figure);
      }
      $('steps').append(row);
    }
    $('notes').replaceChildren();
    for (const note of Array.isArray(item?.notes) ? item.notes : []) $('notes').append(element('li', note));
    $('sources').replaceChildren();
    for (const source of Array.isArray(item?.sources) ? item.sources : []) {
      const link = referenceLink(source.title || '官方说明', source.url);
      if (!link) continue;
      const row = element('li');
      row.append(link); $('sources').append(row);
    }
    if (!$('sources').children.length) $('sources').append(element('li', '暂无官方资料链接。'));
    controls();
  }
  async function writeClipboard(content, op) {
    op.assertCurrent();
    if (typeof navigator.clipboard?.write === 'function' && typeof window.ClipboardItem === 'function') {
      // Invoke write synchronously within the click, before the KEY fetch settles.
      const payload = Promise.resolve(content).then(value => {
        op.assertCurrent();
        return new Blob([value], {type: 'text/plain'});
      });
      payload.catch(() => {});
      await op.wait(navigator.clipboard.write([new window.ClipboardItem({'text/plain': payload})]));
    } else {
      const value = await op.wait(Promise.resolve(content));
      op.assertCurrent();
      await op.wait(navigator.clipboard.writeText(value));
    }
    op.assertCurrent();
  }
  async function copy(index, field = -1) {
    if (state.copying || !state.previews[index]) return;
    state.snippet = index;
    state.field = field;
    if (!ready()) return;
    const preview = state.previews[index];
    if (field === -1 && preview.copilotModel && !preview.content) return;
    if (field !== -1 && !preview.fields?.[field]) return;
    const withKey = (field === -1 ? preview : preview.fields[field]).containsKey !== false;
    if (!canClipboard()) { copyMessage('安全剪贴板不可用；本页不会展示真实 KEY 作为后备方案。', true); return; }
    state.copying = true; controls();
    copyMessage('正在复制…');
    const snapshot = capture(), op = operation(snapshot);
    let keyError = '', copied = false;
    // Keep the key, response, build result and content out of state and the DOM.
    const content = withKey ? (async () => {
      let key = '', built = [], value = '', data;
      try {
        try { data = await json('/cockpit/api/manual/key', {token_id: Number(snapshot.tokenId)}, op); }
        catch (error) {
          if (!(error instanceof Cancelled)) keyError = backendError({error: error.message}, '读取 KEY 失败，未自动重发。');
          throw error;
        }
        op.assertCurrent();
        if (typeof data?.key !== 'string' || !data.key || /[\r\n\x00]/.test(data.key)) {
          keyError = '后台未返回有效 KEY，未复制。'; throw new Error();
        }
        key = data.key; data = undefined;
        built = blocks(snapshot, key);
        if (!built[snapshot.snippet]) throw new Error();
        value = snapshot.field === -1 ? built[snapshot.snippet].content : built[snapshot.snippet].fields?.[snapshot.field]?.value;
        if (typeof value !== 'string') throw new Error();
        op.assertCurrent();
        return value;
      } finally { key = ''; data = undefined; built = []; value = ''; }
    })() : snapshot.field === -1 ? preview.content : preview.fields[field].value;
    // Some clipboard implementations reject before consuming the promised payload.
    if (withKey) content.catch(() => {});
    try {
      await writeClipboard(content, op);
      copied = true;
      copyMessage('已复制。');
    } catch (error) {
      op.cancel();
      if (current(snapshot) && !(error instanceof Cancelled)) {
        copyMessage(keyError || '复制失败，请检查浏览器剪贴板权限；未展示 KEY、未自动重发。', true);
      }
    } finally {
      // If clipboard refused early, the aborted KEY request can never build/copy later.
      if (!copied) op.cancel();
      op.dispose();
      if (current(snapshot)) { state.copying = false; controls(); }
    }
  }
  function shutdown(reason = '登录状态已变化，请重新加载页面后重新选择。') {
    invalidate(); state.active = false;
    state.tokens = []; state.tokenId = ''; state.guideId = '';
    state.platform = 'macos'; $('platform').value = 'macos'; state.variant = '';
    $('token').replaceChildren(option('', '请重新加载页面')); $('token').value = '';
    emptyModels('请重新加载页面'); tokenDetails(); renderTools(); renderGuide();
    $('empty').hidden = true;
    message('load-status', reason, true);
    channel?.close(); observer?.disconnect();
  }
  $('token').addEventListener('change', () => {
    if (!state.active) return;
    invalidate(); state.tokenId = $('token').value; emptyModels(); tokenDetails(); renderGuide();
    if (token()?.usable === true) return loadModels();
    message('load-status', token() ? token().unavailable_reason || '此令牌不可用，请检查状态、有效期和额度。' : '请先选择本人可用令牌。', !!token());
  });
  $('model').addEventListener('change', () => {
    if (!state.active) return;
    invalidate(); state.modelId = $('model').value; state.protocol = ''; state.snippet = 0; renderGuide();
  });
  $('protocol').addEventListener('change', () => {
    if (!state.active) return;
    invalidate(); state.protocol = $('protocol').value; state.snippet = 0; renderGuide();
  });
  $('platform').addEventListener('change', () => {
    if (!state.active) return;
    invalidate(); state.platform = ['macos', 'windows', 'linux'].includes($('platform').value) ? $('platform').value : 'macos'; renderGuide();
  });
  $('tools').addEventListener('change', () => {
    if (!state.active) return;
    invalidate(); state.guideId = $('tools').value; state.variant = baseGuide()?.variants?.[0]?.id || '';
    state.snippet = 0; state.field = -1; renderGuide();
  });
  $('variant').addEventListener('change', () => {
    if (!state.active || !baseGuide()?.variants?.some(item => item.id === $('variant').value)) return;
    invalidate(); state.variant = $('variant').value; state.snippet = 0; state.field = -1; renderGuide();
  });
  $('target').addEventListener('change', () => {
    if (!state.active) return;
    invalidate(); state.target = $('target').value === 'codex' ? 'codex' : 'claude-code';
    state.snippet = 0; renderGuide();
  });
  $('refresh-tokens').addEventListener('click', loadTokens);
  $('refresh-models').addEventListener('click', loadModels);
  window.addEventListener('cockpit-auth-changed', () => shutdown());
  window.addEventListener('pagehide', () => shutdown('页面已离开，选择与预览已清空。返回后请重新加载页面。'));
  document.getElementById('logout')?.addEventListener('click', () => shutdown('正在退出登录，已清空选择与预览。'), {capture: true});
  // Mirror the existing bridge's cross-tab invalidation immediately, even while its
  // session DELETE is pending. No access to browser token storage is needed.
  function authEvent(event) {
    if (!event || typeof event.sid !== 'string' || !event.sid || typeof event.timestamp !== 'number'
      || Math.abs(Date.now() - event.timestamp) > 60000) return;
    if ((event.kind === 'signed_out' && event.sid === session())
      || (event.kind === 'authenticated' && session() && event.sid !== session())) shutdown();
  }
  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('new-api:auth-session') : null;
  channel?.addEventListener('message', event => authEvent(event.data));
  window.addEventListener('storage', event => {
    if (event.key !== 'new-api:auth-session:event' || !event.newValue) return;
    try { authEvent(JSON.parse(event.newValue)); } catch { /* Untrusted synchronization data. */ }
  });
  const initialSession = session();
  const observer = typeof MutationObserver === 'function' ? new MutationObserver(() => {
    if (session() !== initialSession) shutdown();
  }) : null;
  const sessionMeta = document.querySelector('meta[name="cockpit-session"]');
  if (sessionMeta) observer?.observe(sessionMeta, {attributes: true, attributeFilter: ['content']});
  $('platform').value = state.platform;
  renderTools(); renderGuide();
  loadTokens();
})();
