const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const helpers=require('../src/new_api_cockpit/static/keys.js');
const vm=require('node:vm');
test('group semantics stay separate from channel tags',()=>{assert.equal(helpers.groupName(''),'跟随用户组');assert.equal(helpers.groupName('auto'),'自动分组');assert.equal(helpers.groupName('team-a'),'team-a');});
test('option search is literal, not fuzzy wildcard or regex',()=>{assert.equal(helpers.keywordMatch('ask_copy','sk'),true);assert.equal(helpers.keywordMatch('ask_copy','a.*'),false);assert.equal(helpers.keywordMatch('ask_copy','%'),false);});
test('group patch does not include balance or status values',()=>{assert.deepEqual(helpers.groupChange('b'),{group:'b'});});
test('history never displays credential fields',()=>{assert.deepEqual(helpers.safeHistory({password:'fixture',key:'fixture',access_token:'fixture',group:'b'}),{group:'b'});});

/* DOM-only interaction fixtures: no browser and no live mutations. */
class Element {
  constructor(tag='div'){this.tag=tag;this.children=[];this.events={};this.dataset={};this.style={};this.value='';this.checked=false;this.open=false;this.hidden=false;this.disabled=false;this.textContent='';this.isConnected=true;this.classList={add(){},toggle(){}};}
  append(...items){for(const item of items)this.children.push(...(item.tag==='fragment'?item.children:[item]));}
  replaceChildren(...items){this.children=[];this.append(...items);}
  addEventListener(name,callback){(this.events[name]??=[]).push(callback);}
  setAttribute(name,value){this[name]=value;}
  get firstChild(){return this.children[0];}
  get lastChild(){return this.children.at(-1);}
  get options(){return this.children;}
  contains(node){return node===this||this.children.some(child=>child.contains(node));}
  focus(){this.focused=true;}
  getBoundingClientRect(){return {top:200,bottom:228,left:400,right:550};}
  showModal(){this.open=true;}
  close(){this.open=false;for(const callback of this.events.close||[])callback({target:this});}
  async fire(name){const event={target:this,prevented:false,preventDefault(){this.prevented=true;}};for(const callback of this.events[name]||[])await callback(event);return event;}
  querySelectorAll(selector){const all=[];for(const child of this.children){all.push(child,...child.querySelectorAll(selector));}return all.filter(n=>selector==='input'?n.tag==='input':selector==='[name]'?Boolean(n.name):selector==='input[type=checkbox]:checked'?n.tag==='input'&&n.type==='checkbox'&&n.checked:selector==='input[type=checkbox]'?n.tag==='input'&&n.type==='checkbox':selector===`[data-id="${n.dataset.id}"]`);}
  querySelector(selector){return this.querySelectorAll(selector)[0]||null;}
}
const settle=async()=>{for(let i=0;i<30;i++)await Promise.resolve();};
async function harness(){
  const html=fs.readFileSync(require.resolve('../src/new_api_cockpit/templates/keys.html'),'utf8');
  const elements=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  const buttons=[...html.matchAll(/data-detail-currency="([^"]+)"/g)].map(([,unit])=>{const node=new Element('button');node.dataset.detailCurrency=unit;return node;});
  const tabs=[...html.matchAll(/data-tab="([^"]+)"/g)].map(m=>{const node=new Element('button');node.dataset.tab=m[1];return node;});
  for(const [id,values] of [['user-status-options',[1,2]],['token-status-options',[1,2,3,4]]])for(const value of values){const input=new Element('input');input.type='checkbox';input.value=String(value);input.checked=id==='token-status-options'||value===1;elements.get(id).append(input);}
  const calls=[],events=new Map();let handler=()=>undefined;
  const row={id:10,user_id:2,username:'alice',display_name:'Alice',user_group:'a',name:'ask_copy',masked_key:'abcd********wxyz',token_group:'a',status:1,effective_status:1,quota_yuan:'1.2345',remain_quota_yuan:'4.6912',used_quota_yuan:'0.0098',remain_quota_usd:'2.3456',used_quota_usd:'0.0049',token_count:1,expired_time:-1};
  const user={id:2,username:'alice',display_name:'Alice',user_group:'a',status:1,quota_yuan:'1.2345',used_quota_yuan:'0',token_count:1,remark:'',tokens:[row]};
  const context={document:{getElementById:id=>elements.get(id),createElement:tag=>new Element(tag),createDocumentFragment:()=>new Element('fragment'),querySelectorAll:selector=>selector==='[data-tab]'?tabs:selector==='[data-detail-currency]'?buttons:[]},confirm:()=>true,console,Date,Number,Promise,URLSearchParams,window:{innerWidth:1280,innerHeight:800,addEventListener(type,fn){events.set(type,fn);}},navigator:{clipboard:{writeText:async()=>{}}},fetch:async(url,init={})=>{const call={url,init,body:init.body?JSON.parse(init.body):undefined};calls.push(call);let data=await handler(call);if(data===undefined)data=url.endsWith('/options')?{groups:['a','b'],persistence:true,operator:{id:1,username:'admin',role:100}}:url.includes('/query/')?{rows:[user],total:1,total_keys:1,currency_display:{default_currency:'USD',usd_cny_rate:'7.3',quota_per_unit:'1000000'}}:url.endsWith('/groups')?{group:'a',user_status:1,available_groups:['a','b']}:{rows:[]};return {ok:true,json:async()=>data};}};
  vm.createContext(context);vm.runInContext(fs.readFileSync(require.resolve('../src/new_api_cockpit/static/report-currency.js'),'utf8'),context);vm.runInContext(fs.readFileSync(require.resolve('../src/new_api_cockpit/static/keys.js'),'utf8'),context);await settle();
  return {elements,tabs,buttons,calls,context,row,user,events,setHandler(fn){handler=fn;}};
}
test('combined list loads read-only, uses enabled users and all KEY states, formats money',async()=>{const h=await harness();assert.equal(h.calls.length,2);assert.equal(h.calls[1].url,'/cockpit/api/keys/query/grouped');assert.deepEqual(h.tabs.map(n=>n.dataset.tab),[]);assert.deepEqual(h.calls[1].body.user_statuses,[1]);assert.deepEqual(h.calls[1].body.token_statuses,[1,2,3,4]);const tr=h.elements.get('management-rows').firstChild;assert.ok(!tr.firstChild.children.some(n=>n.className==='user-meta user-money'));assert.equal(tr.children[7].textContent,'2.35');assert.match(h.elements.get('page-info').textContent,/1 个用户 \/ 1 个 KEY/);});
test('list search remains available and preserves filters without standalone lookup controls',async()=>{
  const h=await harness();h.elements.get('management-keyword').value='ask_copy';
  for(const id of ['user-group-options','token-group-options'])h.elements.get(id).querySelectorAll('input[type=checkbox]').find(input=>input.value==='a').checked=true;
  await h.elements.get('management-search').fire('submit');await settle();
  const call=h.calls.at(-1);assert.equal(call.url,'/cockpit/api/keys/query/grouped');assert.equal(call.init.method,'POST');
  assert.equal(call.body.search,'ask_copy');assert.deepEqual(call.body.user_groups,['a']);assert.deepEqual(call.body.token_groups,['a']);
  assert.deepEqual(call.body.user_statuses,[1]);assert.deepEqual(call.body.token_statuses,[1,2,3,4]);
  for(const id of ['find-key','key-search-dialog','key-search-form','search-full-key'])assert.equal(h.elements.has(id),false,id);
  assert.equal(h.elements.has('new-key'),true);assert.ok(!h.calls.some(c=>c.url.includes('ask_copy')));
});
test('full KEY reveal still requires confirmation and clears plaintext on dialog close',async()=>{
  const h=await harness();h.setHandler(c=>c.url.endsWith('/10/action')?{result:{key:'fixture-secret'}}:undefined);
  const reveal=h.elements.get('management-rows').firstChild.lastChild.children[3];
  h.context.confirm=()=>false;await reveal.fire('click');assert.equal(h.elements.get('reveal-dialog').open,false);
  h.context.confirm=()=>true;await reveal.fire('click');
  assert.deepEqual(h.calls.at(-1).body,{action:'reveal',changes:{}});assert.equal(h.elements.get('revealed-key').value,'fixture-secret');
  h.elements.get('reveal-dialog').close();assert.equal(h.elements.get('revealed-key').value,'');assert.equal(h.elements.get('revealed-key').type,'password');
  assert.ok(!h.calls.some(c=>c.url.includes('fixture-secret')));
});
test('group keyword filter is literal and does not trigger a data mutation',async()=>{const h=await harness();const group=h.elements.get('user-group-options');const search=group.firstChild;search.value='a.*';await search.fire('input');assert.ok(group.children.slice(1).every(n=>n.hidden));assert.equal(h.calls.length,2);});
test('KEY amounts allow fractional currency and edit window clears fields',async()=>{const h=await harness();await h.elements.get('new-key').fire('click');const amount=h.elements.get('edit-fields').querySelectorAll('[name]').find(n=>n.name==='amount');assert.equal(amount.step,'any');assert.equal(amount.min,'0');h.elements.get('edit-dialog').close();assert.equal(h.elements.get('edit-fields').children.length,0);});
function frozen(operation_id,group,ids=[10],all_filtered=true){
  return {operation_id,operator_id:1,target_group:group,all_filtered,count:ids.length,preview_truncated:ids.length>100,
    rows:ids.slice(0,100).map(id=>({id,user_id:2,username:'alice',before_group:'a',after_group:group}))};
}
const writes=h=>h.calls.filter(c=>c.url.endsWith('/apply')||c.url.endsWith('/action'));
async function batch(h,group='a'){
  const target=h.elements.get('batch-target-group');
  target.value=group;await target.fire('change');
  await h.elements.get('batch-preview').fire('click');
}
test('batch confirmation sends the frozen ID once per wave, even on a double click',async()=>{
  const h=await harness(),ids=[10,11,12,13,14,15];
  await h.elements.get('select-filtered').fire('click');
  let waves=0;
  h.setHandler(c=>{
    if(c.url.endsWith('/groups/preview'))return frozen('fixture-op','b',ids);
    if(c.url.endsWith('/apply')){
      const start=waves++*5;
      const results=ids.slice(start,start+5).map(id=>({id,state:'success',message:''}));
      return {done:waves===2,remaining:waves===1?1:0,results};
    }
  });
  await batch(h,'b');
  const sent=h.calls.find(c=>c.url.endsWith('/groups/preview')).body;
  assert.equal(sent.target_group,'b');assert.equal(sent.all_filtered,true);
  assert.deepEqual(sent.filters.user_statuses,[1]);assert.deepEqual(sent.filters.token_statuses,[1,2,3,4]);
  assert.deepEqual(writes(h),[]);assert.equal(h.elements.get('batch-dialog').open,true);
  const apply=h.elements.get('batch-apply');
  await Promise.all([apply.fire('click'),apply.fire('click')]);
  assert.deepEqual(writes(h).map(c=>c.url),Array(2).fill('/cockpit/api/keys/operations/fixture-op/apply'));
  assert.equal(h.elements.get('batch-dialog').open,true);
  assert.deepEqual(writes(h).map(c=>c.body),[{},{}]);
  assert.deepEqual(h.elements.get('batch-rows').children.map(r=>Number(r.dataset.id)),ids);
  assert.deepEqual(h.elements.get('batch-rows').children.map(r=>r.lastChild.textContent),Array(6).fill('成功'));
  assert.match(h.elements.get('batch-progress').textContent,/6 个结果/);
});
test('a late A preview cannot replace B or submit A after B is selected',async()=>{
  const h=await harness(),e=id=>h.elements.get(id);
  await e('select-filtered').fire('click');
  const old=Promise.withResolvers();
  h.setHandler(c=>c.url.endsWith('/groups/preview')?(c.body.target_group==='a'?old.promise:frozen('new-b','b')):
    c.url.endsWith('/apply')?{done:true,remaining:0,results:[{id:10,state:'success'}]}:undefined);
  const a=batch(h);await settle();
  await batch(h,'b');
  old.resolve(frozen('old-a','a'));await a;
  assert.match(e('batch-summary').textContent,/改为 b/);
  assert.equal(e('batch-rows').firstChild.children[3].textContent,'b');
  assert.deepEqual(writes(h),[]);
  await e('batch-apply').fire('click');
  assert.deepEqual(writes(h).map(c=>c.url),['/cockpit/api/keys/operations/new-b/apply']);
});
for(const [reason,change] of [
  ['target',async(h,e)=>{e('batch-target-group').value='b';await e('batch-target-group').fire('change');}],
  ['page',(h,e)=>e('page-next').fire('click')],
  ['checkbox',async(h,e)=>{const box=e('management-rows').firstChild.children[1].firstChild;box.checked=false;await box.fire('change');}],
  ['filter',async(h,e)=>{e('management-keyword').value='test';await e('management-keyword').fire('input');}],
  ['clear',(h,e)=>e('clear-token-selection').fire('click')],
  ['selection mode',(h,e)=>e('select-filtered').fire('click')],
  ['account',h=>h.events.get('cockpit-auth-changed')()]
]){
  test('pending batch preview is invalidated by '+reason,async()=>{
    const h=await harness(),e=id=>h.elements.get(id);
    const box=e('management-rows').firstChild.children[1].firstChild;box.checked=true;await box.fire('change');
    const old=Promise.withResolvers();
    h.setHandler(c=>c.url.endsWith('/groups/preview')?old.promise:
      c.url.endsWith('/apply')?{done:true,results:[]}:undefined);
    const pending=batch(h);await settle();
    assert.equal(h.calls.at(-1).url,'/cockpit/api/keys/groups/preview');
    await change(h,e);
    old.resolve(frozen('old','a',[10],false));await pending;
    assert.equal(e('batch-dialog').open,false);
    await e('batch-apply').fire('click');assert.deepEqual(writes(h),[]);
  });
}
test('manual preview rejects a mismatched operator, target, scope, row or KEY list',async()=>{
  const h=await harness(),e=id=>h.elements.get(id);
  const box=e('management-rows').firstChild.children[1].firstChild;box.checked=true;await box.fire('change');
  for(const bad of [{operator_id:2},{target_group:'b'},{all_filtered:true},{rows:frozen('old','b').rows},{rows:frozen('old','a',[11]).rows}]){
    h.setHandler(c=>c.url.endsWith('/groups/preview')?{...frozen('old','a',[10],false),...bad}:undefined);
    await batch(h);assert.equal(e('batch-dialog').open,false);
    await e('batch-apply').fire('click');
  }
  assert.deepEqual(writes(h),[]);
});
test('account switch during a wave stops subsequent writes without replaying the first wave',async()=>{
  const h=await harness(),e=id=>h.elements.get(id),first=Promise.withResolvers();
  await e('select-filtered').fire('click');
  h.setHandler(c=>c.url.endsWith('/groups/preview')?frozen('op','a',[10,11,12,13,14,15]):
    c.url.endsWith('/apply')?(writes(h).length===1?first.promise:{done:true,results:[]}):undefined);
  await batch(h);
  const pending=e('batch-apply').fire('click');await settle();assert.equal(writes(h).length,1);
  h.events.get('cockpit-auth-changed')();
  first.resolve({done:false,remaining:1,results:[10,11,12,13,14].map(id=>({id,state:'success'}))});
  await pending;assert.equal(writes(h).length,1);
});
test('an interrupted or inconsistent wave cannot trigger the next group or a second confirmation',async()=>{
  for(const response of [null,{done:false,results:[],remaining:6},
    {done:false,results:[{id:10,state:'unknown'}],remaining:5},
    {done:false,results:[{id:10,state:'success'},{id:10,state:'success'}],remaining:4}]){
    const h=await harness(),e=id=>h.elements.get(id);
    await e('select-filtered').fire('click');
    h.setHandler(c=>{
      if(c.url.endsWith('/groups/preview'))return frozen('op','b',[10,11,12,13,14,15]);
      if(c.url.endsWith('/apply')){
        if(!response||writes(h).length>1)throw new Error('lost response');
        return response;
      }
    });
    await batch(h,'b');
    await e('batch-apply').fire('click');await e('batch-apply').fire('click');
    assert.equal(writes(h).length,1);
    assert.doesNotMatch(e('batch-progress').textContent,/改组完成/);
    assert.equal(e('batch-cancel').disabled,false);
  }
});
// Public projection from list_grouped on the isolated SQL fixture. The
// database test checks these same owner/child IDs against the live query.
const grouped=require('./fixtures/key-groups.json');
test('selecting a page targets its matched children, and a new empty result clears the selection',async()=>{
  const h=await harness(),el=id=>h.elements.get(id);
  let result=grouped.matched;
  h.setHandler(c=>c.url.includes('/query/')?result:c.url.endsWith('/groups/preview')?frozen('fixture-op','b',[10,11],false):undefined);
  await el('management-refresh').fire('click');await settle();
  const rows=el('management-rows').children;
  assert.equal(rows.length,2);
  assert.equal(rows[0].firstChild.rowSpan,2);
  const selectAll=el('management-head').firstChild.children[1].firstChild;
  selectAll.checked=true;await selectAll.fire('change');
  assert.equal(el('token-selection-count').textContent,'已选 2 个 KEY');
  await batch(h,'b');
  const preview=h.calls.find(c=>c.url.endsWith('/groups/preview')).body;
  assert.deepEqual([...preview.token_ids].sort(),[10,11]);
  assert.equal(preview.all_filtered,false);
  await el('batch-cancel').fire('click');
  result=grouped.empty;
  el('management-keyword').value='no-match';await el('management-search').fire('submit');await settle();
  assert.match(el('management-rows').firstChild.firstChild.textContent,/没有符合筛选条件/);
  assert.equal(el('management-head').firstChild.children[1].firstChild.disabled,true);
  assert.equal(el('token-selection-count').textContent,'已选 0 个 KEY');
  assert.deepEqual(writes(h),[]);
});
test('page selection and all filtered KEYs use different counts',async()=>{
  const h=await harness(),el=id=>h.elements.get(id);
  // 18 two-KEY owners plus 32 one-KEY owners on p1, one owner with 2 KEYs on p2.
  const owners=Array.from({length:50},(_,i)=>{
    const id=52-i,username='user-'+id,token_count=i<18?2:1;
    const tokens=Array.from({length:token_count},(_,j)=>({...h.row,id:200-i*2-j,user_id:id,username}));
    return {...h.user,id,username,tokens,token_count};
  }).concat(grouped.matched.rows);
  h.setHandler(c=>{
    if(!c.url.includes('/query/'))return;
    const {page,page_size}=c.body;
    return {rows:owners.slice((page-1)*page_size,page*page_size),total:owners.length,total_keys:70,page};
  });
  await el('management-refresh').fire('click');await settle();
  assert.equal(el('management-rows').children.length,68);
  assert.equal(el('page-next').disabled,false);
  await el('page-next').fire('click');await settle();
  assert.equal(h.calls.at(-1).body.page,2);
  assert.equal(el('management-rows').children.length,2);
  const box=el('management-head').firstChild.children[1].firstChild;
  box.checked=true;await box.fire('change');
  assert.equal(el('token-selection-count').textContent,'已选 2 个 KEY');
  await el('select-filtered').fire('click');
  assert.equal(el('token-selection-count').textContent,'已选全部筛选结果（70 个 KEY）');
});
test('defensive rendering: a legacy empty child list never invents a selectable KEY',async()=>{
  const h=await harness();
  h.setHandler(c=>c.url.includes('/query/')?{rows:[{...h.user,tokens:[],token_count:0}],total:1,total_keys:0}:undefined);
  await h.elements.get('management-refresh').fire('click');await settle();
  const rows=h.elements.get('management-rows');
  assert.equal(rows.firstChild.children[1].textContent,'暂无 KEY');
  assert.equal(rows.querySelectorAll('input').length,0);
});
test('token page has only KEY actions; new KEY binds owner and edit binds KEY ID',async()=>{
  const h=await harness();const owner=h.elements.get('management-rows').firstChild.firstChild;
  const actions=owner.children.find(n=>n.className==='user-actions');
  assert.deepEqual(actions.children.map(n=>n.textContent),['新增 KEY']);
  assert.equal(h.elements.has('new-user'),false);assert.equal(h.elements.has('history-panel'),false);
  await actions.children[0].fire('click');
  assert.equal(h.elements.get('edit-fields').querySelectorAll('[name]').find(n=>n.name==='user_id').value,2);
  h.elements.get('edit-dialog').close();
  h.setHandler(c=>c.url.endsWith('/10')?{...h.row,group:'a',available_groups:['a']}:undefined);
  const keyActions=h.elements.get('management-rows').firstChild.lastChild;await keyActions.children[1].fire('click');
  assert.equal(h.calls.at(-1).url,'/cockpit/api/keys/10');
});

const groupPickerFor=h=>h.elements.get('management-rows').firstChild.children[5].firstChild;
async function openGroups(h){const picker=groupPickerFor(h);picker.open=true;await picker.fire('toggle');return picker;}
test('only the group cell is interactive; its lazy menu reads owner-allowed groups',async()=>{
  const h=await harness();const tr=h.elements.get('management-rows').firstChild;
  assert.equal(tr.children[4].textContent,h.row.masked_key);assert.equal(tr.children[4].children.length,0);
  assert.equal(h.elements.get('management-head').firstChild.children[5].textContent,'分组');
  assert.equal(groupPickerFor(h).firstChild.textContent,'a');
  h.setHandler(c=>c.url.endsWith('/groups')?{group:'a',user_status:1,available_groups:['b']}:undefined);
  const picker=await openGroups(h);const menu=picker.children[1];
  assert.equal(h.calls.at(-1).url,'/cockpit/api/keys/10/groups');assert.equal(h.calls.at(-1).init.method,undefined);
  const buttons=menu.children.filter(n=>n.tag==='button');assert.deepEqual(buttons.map(n=>n.dataset.group),['','auto','b']);
  assert.ok(!h.calls.some(c=>c.url.endsWith('/action')));
  const search=menu.children.find(n=>n.tag==='input');search.value='b';await search.fire('input');assert.deepEqual(buttons.filter(n=>!n.hidden).map(n=>n.dataset.group),['b']);
});
test('group selection requires one confirmation; cancel or selecting the current group never writes',async()=>{
  const h=await harness();const picker=await openGroups(h);const options=picker.children[1].children.filter(n=>n.tag==='button');
  const current=options.find(n=>n.dataset.group==='a');assert.equal(current.disabled,true);await current.fire('click');assert.equal(h.elements.get('key-group-dialog').open,false);
  await options.find(n=>n.dataset.group==='b').fire('click');assert.equal(picker.open,false);assert.equal(h.elements.get('key-group-dialog').open,true);assert.match(h.elements.get('key-group-summary').textContent,/a → b/);
  assert.ok(!h.calls.some(c=>c.url.endsWith('/action')));h.elements.get('key-group-dialog').close();await h.elements.get('key-group-form').fire('submit');assert.ok(!h.calls.some(c=>c.url.endsWith('/action')));
});
test('confirmed group switch sends only the group patch once and refreshes the list',async()=>{
  const h=await harness();const picker=await openGroups(h);await picker.children[1].children.find(n=>n.tag==='button'&&n.dataset.group==='b').fire('click');
  h.setHandler(c=>{if(c.url.endsWith('/action')){h.row.token_group='b';return {ok:true};}});
  await h.elements.get('key-group-form').fire('submit');await h.elements.get('key-group-form').fire('submit');
  const actions=h.calls.filter(c=>c.url.endsWith('/action'));assert.equal(actions.length,1);assert.deepEqual(actions[0].body,{action:'group',changes:{group:'b'}});
  assert.equal(actions[0].init.headers['X-Management-Action'],'confirm');assert.equal(h.elements.get('key-group-dialog').open,false);assert.equal(groupPickerFor(h).firstChild.textContent,'b');
});
test('in-flight or ambiguous group switch blocks duplicate submits and never retries',async()=>{
  const h=await harness();const picker=await openGroups(h);await picker.children[1].children.find(n=>n.tag==='button'&&n.dataset.group==='b').fire('click');
  let rejectRequest;h.setHandler(c=>c.url.endsWith('/action')?new Promise((_,reject)=>{rejectRequest=reject;}):undefined);
  const request=h.elements.get('key-group-form').fire('submit');await settle();await h.elements.get('key-group-form').fire('submit');
  assert.equal((await h.elements.get('key-group-dialog').fire('cancel')).prevented,true);assert.equal(h.elements.get('key-group-cancel').disabled,true);
  rejectRequest(new Error('fixture disconnect'));await request;await h.elements.get('key-group-form').fire('submit');
  assert.equal(h.calls.filter(c=>c.url.endsWith('/action')).length,1);assert.equal(h.elements.get('key-group-save').disabled,true);assert.equal(h.elements.get('key-group-cancel').disabled,false);assert.match(h.elements.get('key-group-error').textContent,/不会重复发送/);
});
test('closed menus ignore late group responses and disabled owners cannot select a group',async()=>{
  const h=await harness();let resolveRead;h.setHandler(c=>c.url.endsWith('/groups')?new Promise(resolve=>{resolveRead=resolve;}):undefined);
  const picker=groupPickerFor(h);picker.open=true;const loading=picker.fire('toggle');await settle();picker.open=false;resolveRead({group:'a',user_status:1,available_groups:['b']});await loading;
  assert.ok(!picker.children[1].children.some(n=>n.tag==='button'));
  h.setHandler(c=>c.url.endsWith('/groups')?{group:'a',user_status:2,available_groups:['b']}:undefined);await openGroups(h);assert.match(picker.children[1].firstChild.textContent,/已禁用/);assert.ok(!picker.children[1].children.some(n=>n.tag==='button'));
});

test('KEY table switches original USD without reloading or losing selection; create uses its own input currency',async()=>{
  const h=await harness(),tr=h.elements.get('management-rows').firstChild;
  const checked=tr.children[1].firstChild;checked.checked=true;await checked.fire('change');
  const count=h.calls.length;
  await h.buttons.find(b=>b.dataset.detailCurrency==='CNY').fire('click');
  assert.equal(tr.children[7].textContent,'17.12');assert.equal(tr.children[8].textContent,'0.0358');
  assert.equal(h.calls.length,count);assert.equal(h.elements.get('management-rows').firstChild,tr);assert.equal(checked.checked,true);
  await h.elements.get('new-key').fire('click');
  const field=name=>h.elements.get('edit-fields').querySelectorAll('[name]').find(n=>n.name===name);
  assert.equal(field('currency').value,'USD');field('amount').value='10';
  field('currency').value='CNY';await field('currency').fire('change');assert.equal(field('amount').value,'');
  field('amount').value='73';field('user_id').value='2';field('name').value='demo';
  await h.elements.get('edit-form').fire('submit');
  const changes=h.calls.find(c=>c.url.endsWith('/2/action')).body.changes;
  assert.equal(changes.amount,'73');assert.equal(changes.currency,'CNY');
  assert.deepEqual(changes.quote,{quota_per_unit:'1000000',usd_cny_rate:'7.3'});
  assert.ok(!('amount_yuan' in changes));
});
test('changing an existing KEY to unlimited sends no stale monetary fields',async()=>{
  const h=await harness();h.setHandler(c=>c.url.endsWith('/10')?{...h.row,group:'a'}:undefined);
  await h.elements.get('management-rows').firstChild.lastChild.children[2].fire('click');
  const fields=h.elements.get('edit-fields').querySelectorAll('[name]');
  const mode=fields.find(n=>n.name==='mode');
  fields.find(n=>n.name==='amount').value='500';mode.value='unlimited';await mode.fire('change');
  await h.elements.get('edit-form').fire('submit');
  assert.deepEqual(h.calls.find(c=>c.url.endsWith('/10/action')).body.changes,{mode:'unlimited'});
});

async function editKey(h,expiry){
  h.setHandler(c=>c.url.endsWith('/10')?{...h.row,group:'auto',available_groups:['a','b'],
    expired_time:expiry,model_limits_enabled:true,model_limits:'m1,m2',allow_ips:'127.0.0.1\r\n::1',
    auto_groups:['a','b'],cross_group_retry:true}:undefined);
  await h.elements.get('management-rows').firstChild.lastChild.children[1].fire('click');
  return name=>h.elements.get('edit-fields').querySelectorAll('[name]').find(n=>n.name===name);
}
test('rename sends only name; expiry seconds and unrelated fields never round-trip through the form',async()=>{
  const h=await harness(),field=await editKey(h,Date.parse('2030-03-01T13:45:37+08:00')/1000);
  field('name').value='develop';
  await h.elements.get('edit-form').fire('submit');
  assert.deepEqual(writes(h).map(c=>c.body),[{action:'edit',changes:{name:'develop'}}]);
});
test('expiry edits use Beijing seconds across midnight; minute precision and clearing are explicit',async()=>{
  for(const [value,expected] of [['2030-03-01T00:00:01',Date.parse('2030-02-28T16:00:01Z')/1000],
    ['2030-03-01T00:00',Date.parse('2030-02-28T16:00:00Z')/1000],['',-1]]){
    const h=await harness(),field=await editKey(h,Date.parse('2030-02-28T15:59:59Z')/1000);
    assert.equal(field('expired_time').value,'2030-02-28T23:59:59');
    assert.equal(field('expired_time').step,'1');
    field('expired_time').value=value;
    await h.elements.get('edit-form').fire('submit');
    assert.deepEqual(writes(h).map(c=>c.body.changes),[{expired_time:expected}]);
  }
});
test('permanent, unchanged and reverted fields do not trigger a PUT; invalid dates cannot become permanent',async()=>{
  const h=await harness(),field=await editKey(h,-1);
  assert.equal(field('expired_time').value,'');
  field('expired_time').value='2030-02-30T00:00:00';
  await h.elements.get('edit-form').fire('submit');
  assert.deepEqual(writes(h),[]);assert.equal(h.elements.get('edit-dialog').open,true);
  field('expired_time').value='';field('name').value='ignored';field('name').value=h.row.name;
  await h.elements.get('edit-form').fire('submit');
  assert.deepEqual(writes(h),[]);
});
test('explicitly clearing limits, IP and automatic groups is not filtered as falsy',async()=>{
  const h=await harness(),field=await editKey(h,0);
  assert.equal(field('expired_time').value,'1970-01-01T08:00:00');
  field('model_limits_enabled').checked=false;field('allow_ips').value='';field('auto_groups').value='';
  await h.elements.get('edit-form').fire('submit');
  assert.deepEqual(writes(h).map(c=>c.body.changes),[{model_limits_enabled:false,allow_ips:'',auto_groups:[]}]);
});
