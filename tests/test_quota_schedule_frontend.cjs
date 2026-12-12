/* DOM fixtures only, no browser and no real scheduled quota changes. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.join(__dirname,'../src/new_api_cockpit');
const html=fs.readFileSync(path.join(root,'templates/users.html'),'utf8');
class Element{
  constructor(){this.children=[];this.events={};this.attrs={};this.value='';this.checked=false;this.textContent='';this.hidden=false;this.disabled=false;}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=children;}
  setAttribute(key,value){this.attrs[key]=value;}
  addEventListener(key,fn){(this.events[key]??=[]).push(fn);}
  async fire(key){for(const fn of this.events[key]||[])await fn({preventDefault(){}});}
  querySelectorAll(){return this.children.flatMap(label=>label.children).filter(input=>input.checked);}
  checkValidity(){return true;}
  showModal(){this.open=true;}
  close(){this.open=false;}
  scrollIntoView(){}
  focus(){}
}
const fixture={configured:true,currency_display:{default_currency:"USD",usd_cny_rate:"7.3",quota_per_unit:"500000"},current_user_id:1,current_username:'admin',groups:['team-a','<img src=x>'],rows:[]};
const rule={id:1,enabled:true,period:'monthly',operation:'add',amount:'100.01',currency:'CNY',executor_username:'admin',version:2,next_run_at:'2026-11-01T00:00:00+08:00',groups:['team-a'],can_edit:true};
function harness(data=fixture){
  const elements=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  const buttons=['CNY','USD'].map(scheduleCurrency=>Object.assign(new Element(),{dataset:{scheduleCurrency}}));
  const calls=[],confirmations=[];
  const ctx={document:{querySelectorAll:()=>buttons,getElementById:id=>elements.get(id),createElement:()=>new Element(),createTextNode:text=>({textContent:text})},
    fetch:async(url,options)=>{calls.push({url,options});return {ok:true,json:async()=>data};},
    confirm:message=>{confirmations.push(message);return true;}};
  ctx.window=ctx;vm.createContext(ctx);vm.runInContext(fs.readFileSync(path.join(root,'static/report-currency.js'),'utf8'),ctx);vm.runInContext(fs.readFileSync(path.join(root,'static/quota-schedule.js'),'utf8'),ctx);
  return {ctx,elements,calls,confirmations,buttons,open:()=>elements.get('quota-settings').fire('click')};
}
test('settings opens rule tab, safely renders group choices and never requests mutations on load',async()=>{
  const h=harness();await h.open();await h.elements.get('schedule-new').fire('click');
  assert.equal(h.elements.get('quota-settings-dialog').open,true);
  assert.equal(h.elements.has('schedule-runs-tab'),false);
  assert.equal(h.elements.get('schedule-form').hidden,false);
  assert.ok(h.elements.get('schedule-groups').children.some(label=>label.children[1].textContent==='<img src=x>'));
  assert.ok(h.calls.every(call=>call.options.method==='GET'));
  assert.equal(h.elements.get('schedule-enabled').checked,false);
});
test('refresh revalues the display only, without resaving the scheduled amount',async()=>{
  const data={...fixture,currency_display:{...fixture.currency_display},rows:[{...rule,amount:'730'}]};
  const h=harness(data);await h.open();
  const shown=()=>h.elements.get('schedule-rules').children[0].children[4].textContent;
  assert.equal(shown(),'730 RMB · 按当前设置约 $ 100');
  data.currency_display.usd_cny_rate='7.1';
  await h.elements.get('schedule-refresh').fire('click');
  assert.equal(shown(),'730 RMB · 按当前设置约 $ 102.82');
  assert.deepEqual(h.calls.map(call=>call.options.method),['GET','GET']);
});
test('unconfigured monitor leaves manual quota page alone and disables creation',async()=>{
  const h=harness({configured:false,rows:[],groups:[]});await h.open();
  assert.equal(h.elements.get('schedule-new').disabled,true);
  assert.ok(h.elements.get('schedule-status').textContent.includes('未配置'));
  assert.equal(h.calls.length,1);
});
test('save submits exact amount and group names once, with JSON and dedicated action header',async()=>{
  const h=harness({...fixture,rows:[rule]});await h.open();await h.elements.get('schedule-new').fire('click');
  h.elements.get('schedule-groups').children.find(label=>label.children[0].value==='team-a').children[0].checked=true;
  h.elements.get('schedule-period').value='weekly';h.elements.get('schedule-operation').value='subtract';
  h.elements.get('schedule-amount').value='100.01';h.elements.get('schedule-enabled').checked=true;
  let resolve;const original=h.ctx.fetch;
  h.ctx.fetch=async(url,options)=>{if(options.method==='POST'){h.calls.push({url,options});return {ok:true,json:()=>new Promise(done=>{resolve=done;})};}return original(url,options);};
  const pending=h.elements.get('schedule-form').fire('submit');
  await h.elements.get('schedule-form').fire('submit');
  assert.equal(h.calls.filter(call=>call.options.method==='POST').length,1);
  const request=h.calls.find(call=>call.options.method==='POST');
  assert.deepEqual(JSON.parse(request.options.body),{groups:['team-a'],period:'weekly',operation:'subtract',amount:'100.01',currency:'USD',enabled:true});
  assert.equal(request.options.headers['X-Quota-Action'],'schedule');
  assert.ok(h.confirmations[0].includes('已有启用规则'));
  assert.equal(h.elements.get('schedule-close').disabled,true);
  resolve({id:2});await pending;
  assert.equal(h.elements.get('schedule-form').hidden,true);
});
test('ambiguous rule creation cannot be resent until successful refresh',async()=>{
  const h=harness();await h.open();await h.elements.get('schedule-new').fire('click');
  h.elements.get('schedule-groups').children[0].children[0].checked=true;
  h.elements.get('schedule-amount').value='100';
  const original=h.ctx.fetch;let attempts=0;
  h.ctx.fetch=async(url,options)=>{if(options.method==='POST'){attempts++;throw new Error('network');}return original(url,options);};
  await h.elements.get('schedule-form').fire('submit');await h.elements.get('schedule-form').fire('submit');
  assert.equal(attempts,1);assert.equal(h.elements.get('schedule-save').disabled,true);
  await h.elements.get('schedule-refresh').fire('click');
  assert.equal(h.elements.get('schedule-save').disabled,false);
});
test('rules owned by other administrators have no enabled management controls',async()=>{
  const h=harness({...fixture,rows:[{...rule,can_edit:false}]});await h.open();
  const buttons=h.elements.get('schedule-rules').children[0].children[8].children;
  assert.ok(buttons.every(button=>button.disabled));
  const td=h.elements.get('schedule-rules').children[0].children[4];
  assert.equal(td.textContent,'100.01 RMB · 按当前设置约 $ 13.7');
  await h.buttons[0].fire('click');
  assert.equal(td.textContent,'100.01 RMB');assert.equal(h.calls.length,1);
});
test('execution history is on its own page, not embedded in schedule settings',()=>{
  assert.doesNotMatch(html,/id="schedule-runs-panel"|id="schedule-runs-tab"|id="schedule-run-dialog"/);
  const records=fs.readFileSync(path.join(root,'templates/operations.html'),'utf8');
  assert.match(records,/操作记录/);assert.match(records,/records-next/);
});

test('unchanged legacy schedules stay in fixed units until an explicit currency and new amount are chosen',async()=>{
  const legacy={...rule,currency:undefined,amount:undefined,amount_units:50005000,amount_yuan:'100.01'};
  const h=harness({...fixture,rows:[legacy]});await h.open();
  const edit=()=>h.elements.get('schedule-rules').children[0].children[8].children[0].fire('click');
  await edit();
  const unit=h.elements.get('schedule-currency'),amount=h.elements.get('schedule-amount');
  assert.equal(unit.value,'units');assert.equal(amount.readOnly,true);
  await h.elements.get('schedule-form').fire('submit');
  const saved=()=>JSON.parse(h.calls.filter(c=>c.options.method==='PUT').at(-1).options.body);
  assert.equal(saved().amount_yuan,'100.01');assert.ok(!('currency' in saved()));
  await edit();unit.value='CNY';await unit.fire('change');
  assert.equal(amount.value,'');assert.equal(amount.readOnly,false);
  amount.value='730';await h.elements.get('schedule-form').fire('submit');
  assert.equal(saved().amount,'730');assert.equal(saved().currency,'CNY');assert.ok(!('amount_yuan' in saved()));
});
