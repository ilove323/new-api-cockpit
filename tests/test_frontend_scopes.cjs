/* No browser or third-party dependencies. Run: node --test tests/test_frontend_scopes.cjs */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const root=path.join(__dirname,'../src/new_api_cockpit');
const read=file=>fs.readFileSync(path.join(root,file),'utf8');
const html=read('templates/index.html');
class Element {
  constructor(){this.children=[];this.dataset={};this.attrs={};this.events={};this.value='';this.checked=false;this.disabled=false;this.textContent='';this.classList={toggle(){},remove(){}};}
  setAttribute(k,v){this.attrs[k]=v;}
  addEventListener(k,fn){(this.events[k]??=[]).push(fn);}
  async fire(k){for(const fn of this.events[k]||[])await fn({preventDefault(){}});}
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.children=items;}
  showModal(){this.open=true;}
  close(){this.open=false;}
  focus(){}
}
const rows=[{id:1,kind:'all',tag_value:''},{id:3,kind:'tag',tag_value:'<img src=x onerror=alert(1)>'},{id:2,kind:'ungrouped',tag_value:''}];
const display={default_currency:'CNY',quota_per_unit:'500000',usd_cny_rate:'1',rate_source:'USDExchangeRate'};
const quoted=(usd,cny=usd)=>({amounts:{USD:usd,CNY:cny}});
const state=(enabled=false)=>({configured:true,currency_display:display,
  settings:{enabled,...quoted({budget:'100',threshold:'20'}),start_month:'2026-01',version:1},
  state:{...quoted({remaining:'10',current_amount:'30',archived_amount:'60',spent:'90'}),checked_at:'2026-09-22T10:00:00+08:00'},
  valid:true,alerts:[{...quoted({remaining:'10',threshold:'20'}),updated_at:'2026-09-22T10:00:00+08:00'}],
  months:[{month:'2026-08',...quoted({amount:'60'})}]});
function harness(){
  const elements=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  const events={},calls=[],switches={};
  for(const group of ['balance','budget','history']){
    elements.set(group+'-rate',new Element());
    switches['[data-'+group+'-currency]']=['CNY','USD'].map(unit=>{
      const button=new Element();button.dataset[group+'Currency']=unit;elements.set(group+'-'+unit,button);return button;
    });
  }
  const ctx={URL,URLSearchParams,AbortController,DOMException,Event,console,Number,Date,Option:class extends Element {constructor(label,value){super();this.textContent=label;this.value=value;}},
    location:{origin:'https://example.test',href:'https://example.test/cockpit/statistics/?scope_id=1',search:'?scope_id=1'},history:{replaceState(){}},
    document:{getElementById:id=>elements.get(id),createElement:()=>new Element(),querySelectorAll:selector=>selector==='#scope-tabs button'?elements.get('scope-tabs').children:switches[selector]||[]},
    addEventListener:(name,fn)=>(events[name]??=[]).push(fn),dispatchEvent:event=>{for(const fn of events[event.type]||[])fn(event);},
    fetch:async(url,options={})=>{calls.push({url,options});return {ok:true,json:async()=>url==='/cockpit/api/statistics/scopes'?{rows:rows.map(r=>({...r}))}:state()};},
    $:id=>elements.get(id),number:n=>String(n),cell:(tr,value)=>{const el=new Element();el.textContent=value;tr.append(el);return el;}};
  ctx.window=ctx;vm.createContext(ctx);vm.runInContext(read('static/report-currency.js'),ctx);vm.runInContext(read('static/scopes.js'),ctx);
  const scope=vm.runInContext('Scope',ctx);
  return {ctx,scope,elements,calls,run:code=>vm.runInContext(code,ctx),balance:()=>vm.runInContext(read('static/balance.js'),ctx)};
}
const settle=async()=>{for(let i=0;i<20;i++)await Promise.resolve();};
test('scope tabs are safely built and URLs preserve other filters',async()=>{
  const h=harness();await h.scope.init();
  assert.deepEqual(h.elements.get('scope-tabs').children.map(e=>e.textContent),['全部',rows[1].tag_value,'未分组']);
  const u=new URL(h.scope.url('/cockpit/api/statistics/usage?group=auto&include_failures=1'),h.ctx.location.origin);
  assert.equal(u.searchParams.get('scope_id'),'1');assert.equal(u.searchParams.get('group'),'auto');
  assert.equal(u.searchParams.get('include_failures'),'1');
  await h.elements.get('scope-tabs').children[1].fire('click');assert.equal(h.scope.current.id,3);
});
test('old response body rejected after switching scope, including A-B-A',async()=>{
  const h=harness();await h.scope.init();let release;
  h.ctx.fetch=async()=>({ok:true,json:()=>new Promise(r=>release=r)});
  const response=await h.scope.request('/cockpit/api/statistics/usage');const body=response.json();
  await h.elements.get('scope-tabs').children[1].fire('click');await h.elements.get('scope-tabs').children[0].fire('click');
  release({rows:[]});await assert.rejects(body,e=>e.name==='AbortError');
});
test('scope switches abort old HTTP requests',async()=>{
  const h=harness();await h.scope.init();await h.scope.request('/cockpit/api/statistics/usage');const signal=h.calls.at(-1).options.signal;
  await h.elements.get('scope-tabs').children[1].fire('click');assert.equal(signal.aborted,true);
});
test('disabled monitor retains monthly view but never checks or shows stale alert',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  await h.elements.get('balance-bell').fire('click');
  assert.ok(h.elements.get('balance-months').children.length);assert.equal(h.elements.get('balance-alert-list').children.length,0);
  assert.equal(h.elements.get('balance-status').textContent,'监控未启用');
  assert.ok(!h.calls.some(c=>c.url.includes('/check')));
  assert.equal(h.elements.get('scope-tabs').children.length,3);
});
test('enabled monitor checks only current scope; notification API is global',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  h.ctx.fetch=async(url,options={})=>{h.calls.push({url,options});return {ok:true,json:async()=>state(true)};};
  await h.elements.get('balance-bell').fire('click');
  assert.ok(h.calls.some(c=>c.url==='/cockpit/api/statistics/balance/check?scope_id=1'));
  await h.run("balanceRequest('/channel/test',balanceWrite('POST',{}))");
  assert.equal(h.calls.at(-1).url,'/cockpit/api/statistics/balance/channel/test');
});
test('settings store enabled flag and read-only channels, without exclusions',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  await h.elements.get('balance-gear').fire('click');
  h.elements.get('balance-enabled').checked=true;
  const body=h.run('balanceSettingsBody()');assert.equal(body.enabled,true);assert.ok(!('excluded_channel_ids' in body));
  h.run("renderUsageChannels([{channel_id:4,channel_name:'<script>',channel_status:1,deleted:false}])");
  const el=h.elements.get('usage-channel-options').children[0];assert.equal(el.children.length,2);assert.equal(el.children[0].textContent,'ID 4 · <script>');
});
test('no monitor configuration does not disable ledger tabs',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  h.ctx.fetch=async()=>({ok:true,json:async()=>({configured:false})});
  await h.elements.get('scope-tabs').children[1].fire('click');await settle();
  assert.equal(h.scope.current.id,3);assert.ok(h.elements.get('scope-tabs').children.every(b=>!b.disabled));
});
test('template controls and ledger/notification separation',()=>{
  const ids=[...html.matchAll(/\bid="([^"]+)"/g)].map(m=>m[1]);assert.equal(new Set(ids).size,ids.length);
  for(const file of ['static/app.js','static/balance.js']){
    for(const match of read(file).matchAll(/\$\('([^']+)'\)/g))assert.ok(ids.includes(match[1]),`missing DOM id ${match[1]}`);
  }
  assert.ok(!read('static/app.js').includes('balance-enabled'));
  assert.match(html,/id="balance-enabled" type="checkbox"/);assert.ok(!html.includes('usage-channels-all'));
});
test('old balance settings save cannot reopen dialogs in the new ledger',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  await h.elements.get('balance-gear').fire('click');
  let release;
  const before=h.ctx.fetch;
  h.ctx.fetch=async(url,options={})=>options.method==='PUT'?{ok:true,json:()=>new Promise(resolve=>release=resolve)}:before(url,options);
  const pending=h.elements.get('balance-form').fire('submit');await settle();assert.equal(typeof release,'function');
  await h.elements.get('scope-tabs').children[1].fire('click');await settle();release({version:2});await pending;
  assert.equal(h.elements.get('balance-alerts').open,false);assert.equal(h.run('balanceVersion'),null);
});
test('scope switching preserves global notification form and settings',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  h.elements.get('channel-app-id').value='global-app';h.run('channelVersion=7;channelDirty=true');
  await h.elements.get('scope-tabs').children[1].fire('click');await settle();
  assert.equal(h.elements.get('channel-app-id').value,'global-app');assert.equal(h.run('channelVersion'),7);assert.equal(h.run('channelDirty'),true);
});
test('disabling and saving monitor retains selected ledger and all navigation',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  await h.elements.get('scope-tabs').children[1].fire('click');await settle();
  await h.elements.get('balance-gear').fire('click');
  h.elements.get('balance-enabled').checked=false;
  await h.elements.get('balance-form').fire('submit');
  const put=h.calls.find(c=>c.options.method==='PUT');
  assert.equal(put.url,'/cockpit/api/statistics/balance/settings?scope_id=3');assert.equal(JSON.parse(put.options.body).enabled,false);
  assert.equal(h.scope.current.id,3);
  assert.equal(h.elements.get('scope-tabs').children[1].attrs['aria-selected'],'true');
  assert.ok(h.elements.get('scope-tabs').children.every(tab=>!tab.disabled));
  assert.equal(h.elements.get('balance-bell').disabled,false);
  assert.equal(h.elements.get('balance-gear').disabled,false);
  await h.elements.get('balance-bell').fire('click');
  assert.ok(!h.calls.some(c=>c.url.includes('/check')));
  assert.equal(h.elements.get('balance-months').children[0].children[1].textContent,'¥ 60.00');
});
test('budget, spent, remaining, alerts and months switch locally from unrounded amounts',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  const data=state(true);
  data.currency_display={...display,usd_cny_rate:'6.8'};
  data.settings={...data.settings,...quoted({budget:'1250',threshold:'300'},{budget:'8500',threshold:'2040'})};
  data.state={...data.state,...quoted({spent:'1000.004',remaining:'249.996',current_amount:'100',archived_amount:'900.004'},
    {spent:'6800.0272',remaining:'1699.9728',current_amount:'680',archived_amount:'6120.0272'})};
  data.alerts=[quoted({remaining:'249.996',threshold:'300'},{remaining:'1699.9728',threshold:'2040'})];
  data.months=[{month:'2026-08',...quoted({amount:'900.004'},{amount:'6120.0272'})}];
  h.ctx.fetch=async(url,options)=>{h.calls.push({url,options});return {ok:true,json:async()=>data}};
  const el=id=>h.elements.get(id);
  const cards=()=>el('balance-summary').children.map(e=>e.children[1].textContent);
  await el('balance-bell').fire('click');
  const count=h.calls.length;
  for(let i=0;i<4;i++){
    assert.deepEqual(cards(),['¥ 8,500.00','¥ 2,040.00','¥ 6,120.03','¥ 680.00','¥ 6,800.03','¥ 1,699.97']);
    await el('balance-USD').fire('click');
    assert.deepEqual(cards(),['$ 1,250.00','$ 300.00','$ 900.00','$ 100.00','$ 1,000.00','$ 250.00']);
    assert.match(el('balance-alert-list').children[0].children[1].textContent,/剩余 \$ 250.00，低于阈值 \$ 300.00/);
    assert.equal(el('balance-months').children[0].children[1].textContent,'$ 900.00');
    await el('balance-CNY').fire('click');
  }
  assert.equal(h.calls.length,count);
  assert.equal(h.run('window.CockpitReportCurrency.currency'),'USD');
});
test('amount drafts keep their original unit, empty stays empty, untouched budget is not round-tripped',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  const data=state();
  data.currency_display={...display,usd_cny_rate:'6.8'};
  data.settings={...data.settings,...quoted({budget:'1234.567891',threshold:'20'},{budget:'8395.0616588',threshold:'136'})};
  h.ctx.fetch=async(url,options={})=>{h.calls.push({url,options});return {ok:true,json:async()=>data}};
  const el=id=>h.elements.get(id);
  await el('balance-gear').fire('click');
  const count=h.calls.length;
  assert.equal(el('balance-budget').value,'8395.06');
  const field=el('balance-threshold');
  field.value='';await field.fire('input');await el('budget-USD').fire('click');
  assert.equal(field.value,'');
  assert.equal(el('balance-budget').value,'1234.57');
  await el('budget-CNY').fire('click');
  field.value='100.01';await field.fire('input');
  await el('budget-USD').fire('click');
  assert.equal(field.value,'14.71');
  await el('budget-CNY').fire('click');
  assert.equal(field.value,'100.01');
  await el('budget-USD').fire('click');
  assert.equal(h.calls.length,count);
  await el('balance-form').fire('submit');
  const sent=JSON.parse(h.calls.find(c=>c.options.method==='PUT').options.body);
  assert.equal(sent.budget,null);
  assert.deepEqual(sent.threshold,{amount:'100.01',currency:'CNY'});
  assert.deepEqual(sent.quote,{quota_per_unit:'500000',usd_cny_rate:'6.8'});
});
test('history displays exact differences, missing months and independent switches; never writes',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  const el=id=>h.elements.get(id);
  await el('balance-gear').fire('click');
  const rows=[{month:'2026-08',...quoted(
    {before:'1.004',after:'1.006',difference:'0.002'},
    {before:'6.8272',after:'6.8408',difference:'0.0136'})},
    {month:'2026-09',...quoted({before:null,after:'0.25',difference:null},{before:null,after:'1.7',difference:null})}];
  const calls=[];
  h.ctx.fetch=async url=>{calls.push(url);return {ok:true,json:async()=>({rows,currency_display:{...display,usd_cny_rate:'6.8'}})}};
  await el('balance-recalculate').fire('click');
  const cells=i=>el('balance-history-preview-rows').children[i].children.map(x=>x.textContent);
  assert.deepEqual(cells(0),['2026-08','¥ 6.8272','¥ 6.8408','¥ 0.0136']);
  assert.deepEqual(cells(1),['2026-09','—','¥ 1.70','—']);
  await el('history-USD').fire('click');
  assert.deepEqual(cells(0),['2026-08','$ 1.004','$ 1.006','$ 0.002']);
  assert.equal(el('budget-CNY').attrs['aria-pressed'],'true');
  assert.deepEqual(calls,['/cockpit/api/statistics/balance/recalculate-history/preview?scope_id=1']);
});
test('unusable RMB rate defaults to USD and leaves the RMB switch disabled',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  const data={...state(),currency_display:{...display,usd_cny_rate:null}};
  h.ctx.fetch=async()=>({ok:true,json:async()=>data});
  await h.elements.get('balance-gear').fire('click');
  for(const name of ['balance','budget'])assert.equal(h.elements.get(name+'-CNY').disabled,true);
  assert.match(h.elements.get('balance-budget-label').textContent,/USD/);
});
test('a switch preserves mixed-unit edits and rounds a half-cent only for display',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  const data={...state(),currency_display:{...display,default_currency:'USD',usd_cny_rate:'7.3'}};
  h.ctx.fetch=async()=>({ok:true,json:async()=>data});
  const el=id=>h.elements.get(id);
  await el('balance-gear').fire('click');
  el('balance-budget').value='0.35';await el('balance-budget').fire('input');
  await el('budget-CNY').fire('click');
  assert.equal(el('balance-budget').value,'2.56');
  el('balance-threshold').value='0.73';await el('balance-threshold').fire('input');
  await el('budget-USD').fire('click');
  assert.equal(el('balance-threshold').value,'0.10');
  const body=JSON.parse(h.run('JSON.stringify(balanceSettingsBody())'));
  assert.deepEqual(body.budget,{amount:'0.35',currency:'USD'});
  assert.deepEqual(body.threshold,{amount:'0.73',currency:'CNY'});
});
test('delayed old balance read cannot overwrite new ledger monthly data',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  let release;const original=h.ctx.fetch;let once=true;
  h.ctx.fetch=async(url,options)=>{if(once){once=false;return {ok:true,json:()=>new Promise(r=>release=r)};}return original(url,options);};
  const pending=h.run('refreshBalance()');const rejected=assert.rejects(pending,e=>e.name==='AbortError');await settle();
  await h.elements.get('scope-tabs').children[1].fire('click');await settle();
  const old=state();old.months=[{month:'1900-01',amount:999}];release(old);await rejected;
  assert.equal(h.elements.get('balance-months').children[0].children[0].textContent,'2026-08');
  assert.ok(h.elements.get('balance-alerts-title').textContent.includes(rows[1].tag_value));
});
test('unconfigured monitoring fallback catalog still selects all and emits report scopechange',async()=>{
  const h=harness();h.balance();let reportEvents=0;h.ctx.addEventListener('scopechange',()=>reportEvents++);
  h.ctx.fetch=async url=>({ok:true,json:async()=>url==='/cockpit/api/statistics/scopes'?{rows:[{id:1,kind:'all',tag_value:''}]}:{configured:false}});
  await h.scope.init();await settle();
  assert.equal(reportEvents,1);assert.equal(h.scope.current.kind,'all');
  assert.equal(h.scope.url('/cockpit/api/statistics/export?start=2026-01-01'),'/cockpit/api/statistics/export?start=2026-01-01&scope_id=1');
  assert.equal(h.elements.get('scope-tabs').children[0].disabled,false);
});
const notificationState=(channel,enabled=true,version=2)=>({channel,enabled,version,app_id:'cli_fixture',receive_id_type:'chat_id',receive_id:'oc_fixture',secret_configured:true,
  smtp_host:'smtp.example.test',smtp_port:587,smtp_security:'starttls',auth_enabled:false,username:'',password_configured:false,
  from_address:'alerts@example.test',from_name:'监控',recipients:['one@example.test','two@example.test']});
test('notification selection precedes its independent switch; email has its own fields',()=>{
  assert.ok(html.indexOf('id="channel-type"')<html.indexOf('id="channel-enabled"'));
  assert.ok(html.includes('value="email">邮件通知'));
  assert.ok(html.includes('下方开关只控制当前渠道'));
  assert.ok(!read('static/balance.js').includes('active_channel'));
});
test('changing notification provider loads its independent switch without dirtying or saving others',async()=>{
  const h=harness();h.balance();
  h.ctx.fetch=async(url,options={})=>{h.calls.push({url,options});const channel=new URL(url,'https://example.test').searchParams.get('channel');return {ok:true,json:async()=>notificationState(channel,channel!=='dingtalk_webhook')};};
  for(const channel of ['feishu_app','dingtalk_webhook','wecom_webhook','email','feishu_app']){
    h.elements.get('channel-type').value=channel;await h.elements.get('channel-type').fire('change');
    assert.equal(h.elements.get('channel-enabled').checked,channel!=='dingtalk_webhook');
    assert.equal(h.run('channelDirty'),false);assert.equal(h.elements.get('channel-test').disabled,false);
    assert.equal(h.elements.get('channel-email-fields').hidden,channel!=='email');
    assert.equal(h.elements.get('channel-wecom-fields').hidden,channel!=='wecom_webhook');
  }
  assert.ok(h.calls.every(c=>!c.options.method));
});
test('email save and test target exactly the selected channel and version',async()=>{
  const h=harness();h.balance();h.run(`renderChannel(${JSON.stringify(notificationState('email'))})`);
  h.ctx.fetch=async(url,options={})=>{h.calls.push({url,options});return {ok:true,json:async()=>url.endsWith('/test')?{sent:true}:notificationState('email',true,3)};};
  h.elements.get('channel-email-recipients').value='one@example.test\ntwo@example.test, three@example.test';
  await h.elements.get('channel-form').fire('input');assert.equal(h.elements.get('channel-test').disabled,true);
  await h.elements.get('channel-form').fire('submit');
  const body=JSON.parse(h.calls[0].options.body);assert.equal(body.channel,'email');assert.equal(body.version,2);
  assert.equal(body.smtp_port,587);assert.equal(body.auth_enabled,false);
  assert.deepEqual(body.recipients,['one@example.test','two@example.test','three@example.test']);
  assert.ok(!('app_secret' in body));assert.ok(!('webhook_url' in body));
  await h.elements.get('channel-test').fire('click');
  assert.deepEqual(JSON.parse(h.calls.at(-1).options.body),{channel:'email',version:3});
});
test('failed provider load cannot save or test with previous provider credentials or version',async()=>{
  const h=harness();h.balance();h.run(`renderChannel(${JSON.stringify(notificationState('feishu_app'))})`);
  h.ctx.fetch=async()=>({ok:false,json:async()=>({error:'fixture unavailable'})});
  h.elements.get('channel-type').value='email';await h.elements.get('channel-type').fire('change');
  assert.equal(h.run('channelVersion'),null);assert.equal(h.run('channelLoaded'),null);
  assert.equal(h.elements.get('channel-save').disabled,true);assert.equal(h.elements.get('channel-test').disabled,true);
  assert.equal(h.elements.get('channel-type').disabled,false);
  let sent=false;h.ctx.fetch=async()=>{sent=true;throw new Error('must not send');};
  await h.elements.get('channel-form').fire('submit');await h.elements.get('channel-test').fire('click');assert.equal(sent,false);
});
test('late provider response cannot overwrite the newly selected provider',async()=>{
  const h=harness();h.balance();let release;
  h.ctx.fetch=async url=>({ok:true,json:()=>url.includes('feishu_app')?new Promise(resolve=>release=resolve):Promise.resolve(notificationState('email'))});
  const old=h.run('loadChannel("feishu_app")');await settle();
  await h.run('loadChannel("email")');release(notificationState('feishu_app',false));await old;
  assert.equal(h.run('channelLoaded'),'email');assert.equal(h.elements.get('channel-enabled').checked,true);
});
test('email transport choice uses normal ports and never overwrites a custom port',async()=>{
  const h=harness();h.balance();h.run(`renderChannel(${JSON.stringify(notificationState('email'))})`);
  h.elements.get('channel-email-security').value='smtps';await h.elements.get('channel-email-security').fire('change');
  assert.equal(h.elements.get('channel-email-port').value,465);
  h.elements.get('channel-email-port').value=2525;h.elements.get('channel-email-security').value='smtp';await h.elements.get('channel-email-security').fire('change');
  assert.equal(h.elements.get('channel-email-port').value,2525);assert.equal(h.elements.get('channel-email-warning').hidden,false);
  h.elements.get('channel-email-auth-enabled').checked=true;await h.elements.get('channel-email-auth-enabled').fire('change');
  assert.equal(h.elements.get('channel-email-auth-fields').hidden,false);
});
test('wecom fields, saved-secret masking and independent save/test payload',async()=>{
  const h=harness();h.balance();
  const data={channel:'wecom_webhook',enabled:false,version:1,webhook_configured:true,mentioned_list:['ops_user'],mentioned_mobile_list:[]};
  h.run(`renderChannel(${JSON.stringify(data)})`);
  assert.ok(html.includes('value="wecom_webhook">企业微信群机器人'));
  assert.equal(h.elements.get('channel-wecom-fields').hidden,false);
  assert.equal(h.elements.get('channel-dingtalk-fields').hidden,true);
  assert.equal(h.elements.get('channel-wecom-webhook-url').value,'');
  assert.equal(h.elements.get('channel-wecom-webhook-url').placeholder,'已保存；留空保持不变');
  assert.equal(h.elements.get('channel-wecom-mentioned-list').value,'ops_user');
  h.ctx.fetch=async(url,options={})=>{h.calls.push({url,options});return {ok:true,json:async()=>url.endsWith('/test')?{sent:true}:{...data,version:2}};};
  h.elements.get('channel-wecom-webhook-url').value='https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=fixture-key';
  h.elements.get('channel-wecom-mentioned-list').value='ops_user\nfinance, @all';
  h.elements.get('channel-wecom-mentioned-mobile-list').value='13800000000;13900000000';
  h.elements.get('channel-webhook-url').value='must-not-leak-dingtalk';
  await h.elements.get('channel-form').fire('input');assert.equal(h.elements.get('channel-test').disabled,true);
  await h.elements.get('channel-test').fire('click');assert.equal(h.calls.length,0);
  await h.elements.get('channel-form').fire('submit');
  const body=JSON.parse(h.calls[0].options.body);
  assert.equal(body.channel,'wecom_webhook');assert.equal(body.version,1);assert.equal(body.enabled,false);
  assert.deepEqual(body.mentioned_list,['ops_user','finance','@all']);
  assert.deepEqual(body.mentioned_mobile_list,['13800000000','13900000000']);
  assert.ok(body.webhook_url.includes('fixture-key'));assert.ok(!JSON.stringify(body).includes('must-not-leak'));
  assert.ok(!('signing_enabled' in body));assert.ok(!('app_secret' in body));
  assert.equal(h.elements.get('channel-wecom-webhook-url').value,'');
  await h.elements.get('channel-test').fire('click');
  assert.deepEqual(JSON.parse(h.calls.at(-1).options.body),{channel:'wecom_webhook',version:2});
});

test('one history confirmation uses the reviewed settings and shows other ledgers before updating',async()=>{
  const h=harness();h.balance();await h.scope.init();await settle();
  const el=id=>h.elements.get(id);
  await el('balance-gear').fire('click');
  const change={month:'2026-08',scope_id:4,scope_name:'sales',channel_id:11,channel_name:'channel 11',
    ...quoted({before:'1',after:'2',difference:'1'})};
  const writes=[];
  let reviewed;
  h.ctx.fetch=async(url,init)=>{
    if(url.includes('/preview')){
      reviewed=JSON.parse(init.body);
      return {ok:true,json:async()=>({rows:[],ledgers:[change],channels:[change],review_token:'review-one',expires_at:2000000000,currency_display:display})};
    }
    if(url.includes('/recalculate-history')){
      writes.push(JSON.parse(init.body));
      return {ok:false,json:async()=>({error:'预览已失效'})};
    }
    return {ok:true,json:async()=>state()};
  };
  await el('balance-recalculate').fire('click');
  assert.match(el('history-ledgers').children[0].children[0].textContent,/sales/);
  assert.match(el('history-channels').children[0].children[0].textContent,/#11 channel 11/);
  await el('history-USD').fire('click');
  assert.equal(writes.length,0);
  assert.equal(el('history-apply').disabled,false);
  await Promise.all([el('history-apply').fire('click'),el('history-apply').fire('click')]);
  assert.deepEqual(writes,[{settings:reviewed,review_token:'review-one'}]);
  assert.equal(el('history-apply').disabled,true);
  assert.match(el('history-status').textContent,/预览已失效/);
});
