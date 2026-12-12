/* DOM fixtures only: no browser and no real quota mutations. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.join(__dirname,'../src/new_api_cockpit');
const html=fs.readFileSync(path.join(root,'templates/users.html'),'utf8');
const currencyScript=fs.readFileSync(path.join(root,'static/report-currency.js'),'utf8');
const js=fs.readFileSync(path.join(root,'static/quota.js'),'utf8');
test('mode selector centers a compact text-and-arrow group without wide blank padding',()=>{
  const css=fs.readFileSync(path.join(root,'static/quota.css'),'utf8');
  assert.ok(!css.includes('padding-inline: 32px'));
  assert.ok(css.includes('width: calc(4em + 41px)'));
  assert.ok(css.includes('label:has(#mode){justify-items:center}'));
});
test('statistics and quota links and entry redirects preserve the current origin',()=>{
  const index=fs.readFileSync(path.join(root,'templates/index.html'),'utf8');
  const nginx=fs.readFileSync(path.join(__dirname,'../nginx.conf.example'),'utf8');
  const sidebar=fs.readFileSync(path.join(root,'templates/partials/sidebar.html'),'utf8');
  assert.match(index,/include "partials\/sidebar.html"/);
  assert.match(html,/include "partials\/sidebar.html"/);
  for(const route of ['statistics','users','keys','operations'])assert.ok(sidebar.includes(`href="/cockpit/${route}/"`));
  assert.ok(nginx.includes('location ^~ /cockpit/ {'));
  assert.ok(nginx.includes('proxy_set_header Host $http_host;'));
  const entry=nginx.match(/location = \/cockpit \{([\s\S]*?)\n\}/)?.[1];
  assert.ok(entry?.includes('proxy_pass http://127.0.0.1:8091;'));
  assert.ok(entry.includes('proxy_set_header Host $http_host;'));
  assert.ok(!entry.includes('return 302'));
  for(const old of ['statistics','quota','users'])assert.ok(!nginx.includes(`location = /${old} `));
});
class Element{
  constructor(){this.children=[];this.events={};this.value='';this.checked=false;this.textContent='';this.open=false;this.classList={toggle(){},contains(){return false;}};}
  setAttribute(key,value){this[key]=value;}
  addEventListener(name,fn){(this.events[name]??=[]).push(fn);}
  async fire(name){for(const fn of this.events[name]||[])await fn({target:this});}
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.children=items;}
  showModal(){this.open=true;}
  close(){this.open=false;}
  checkValidity(){return true;}
}
const sample=[
  {id:1,username:'alice',display_name:'',user_group:'default',status:1},
  {id:2,username:'bob',display_name:'',user_group:'default',status:2},
  {id:3,username:'carol',display_name:'',user_group:'disabled-only',status:2},
].map(user=>({...user,quota_usd:'1',used_quota_usd:'0',quota_yuan:'1',used_quota_yuan:'0'}));
function listResponse(rows,settings={}){
  const currency_display={base_currency:'USD',default_currency:'USD',quota_per_unit:'500000',usd_cny_rate:'7.3',rate_source:'USDExchangeRate',...settings};
  return {ok:true,json:async()=>({rows,currency_display})};
}
const settle=async()=>{for(let i=0;i<12;i++)await Promise.resolve();};
async function harness(settings={}){
  const elements=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  const buttons=[...html.matchAll(/data-detail-currency="([^"]+)"/g)].map(([,unit])=>{
    const button=new Element();button.dataset={detailCurrency:unit};return button;
  });
  const previews=[...html.matchAll(/data-preview-currency="([^"]+)"/g)].map(([,unit])=>{
    const button=new Element();button.dataset={previewCurrency:unit};return button;
  });
  const calls=[];
  let rows=sample.map(r=>({...r}));
  const ctx={window:{},document:{getElementById:id=>elements.get(id),createElement:()=>new Element(),createTextNode:text=>({textContent:text}),
    querySelectorAll:selector=>selector==='[data-detail-currency]'?buttons:selector==='[data-preview-currency]'?previews:[]},
    fetch:async url=>{calls.push(url);return listResponse(rows,settings);}};
  vm.createContext(ctx);vm.runInContext(currencyScript,ctx);vm.runInContext(js,ctx);await settle();
  return {ctx,elements,calls,button:unit=>buttons.find(button=>button.dataset.detailCurrency===unit),
    previewButton:unit=>previews.find(button=>button.dataset.previewCurrency===unit),
    run:code=>vm.runInContext(code,ctx),ids:()=>JSON.parse(vm.runInContext('JSON.stringify([...selected])',ctx)),
    setRows:value=>{rows=value;},change:async(id,checked)=>{elements.get(id).checked=checked;await elements.get(id).fire('change');}};
}
test('default enabled status filters rows, group counts and batch selection',async()=>{
  const h=await harness();
  assert.equal(h.elements.get('status-enabled').checked,true);
  assert.equal(h.elements.get('status-disabled').checked,false);
  assert.equal(h.elements.get('users').children.length,1);
  assert.equal(h.elements.get('users').children[0].children[4].textContent,'启用');
  assert.equal(h.elements.get('group-options').children.length,1);
  assert.equal(h.elements.get('group-options').children[0].children[1].textContent,'default（1 人）');
  h.run("selectedGroups.add('default')");
  await h.elements.get('select-groups').fire('click');
  assert.deepEqual(h.ids(),[1]);
});
test('list currency only updates account amounts, without touching filters, selection or input',async()=>{
  const h=await harness({default_currency:'CNY',quota_per_unit:'1000000'});
  const user={...sample[0],quota_usd:'-5',used_quota_usd:'105',quota_yuan:'-10',used_quota_yuan:'210'};
  h.setRows([user,sample[1]]);await h.run('load()');
  const el=id=>h.elements.get(id);
  await h.change('status-disabled',true);
  const group=el('group-options').children[0].children[0];group.checked=true;await group.fire('change');
  await el('select-groups').fire('click');
  el('search').value='ali';await el('search').fire('input');
  el('amount').value='10.25';await el('amount').fire('input');
  const row=el('users').children[0],before=h.calls.length;
  const amounts=()=>row.children.slice(5,7).map(cell=>cell.textContent);
  assert.equal(h.button('CNY')['aria-pressed'],'true');
  assert.equal(el('quota-heading').textContent,'剩余额度（RMB）');
  assert.deepEqual(amounts(),['-36.5','766.5']);
  await h.button('USD').fire('click');
  assert.equal(el('quota-heading').textContent,'剩余额度（USD）');
  assert.equal(el('used-quota-heading').textContent,'已用额度（USD）');
  assert.deepEqual(amounts(),['-5','105']);
  await h.button('CNY').fire('click');
  assert.deepEqual(amounts(),['-36.5','766.5']);
  assert.equal(h.calls.length,before);
  assert.equal(el('users').children.length,1);assert.equal(el('users').children[0],row);
  assert.equal(row.children[0].children[0].checked,true);assert.deepEqual(h.ids(),[1,2]);
  assert.equal(group.checked,true);assert.equal(el('status-disabled').checked,true);
  assert.equal(el('search').value,'ali');assert.equal(el('amount').value,'10.25');
});
test('USD site keeps small charges visible and converts raw amounts, not their display minimum',async()=>{
  const h=await harness();
  h.setRows([{...sample[0],quota_usd:'0.00006',used_quota_usd:'0.0049',quota_yuan:'0.00006',used_quota_yuan:'0.0049'}]);await h.run('load()');
  const cells=h.elements.get('users').children[0].children;
  assert.equal(h.button('USD')['aria-pressed'],'true');
  assert.equal(cells[5].textContent,'0.0001');assert.equal(cells[6].textContent,'0.0049');
  await h.button('CNY').fire('click');
  assert.equal(cells[5].textContent,'0.0004');assert.equal(cells[6].textContent,'0.0358');
  assert.equal(h.run('users[0].quota_usd'),'0.00006');
});
test('a stale refresh cannot re-enable RMB after the site rate becomes invalid',async()=>{
  const h=await harness({default_currency:'CNY'});
  let release;
  h.ctx.fetch=async()=>({ok:true,json:()=>new Promise(resolve=>{release=resolve;})});
  const pending=h.run('load()');await settle();
  h.ctx.fetch=async()=>listResponse(sample,{default_currency:'CNY',usd_cny_rate:null});
  await h.run('load()');
  release(await listResponse(sample,{default_currency:'CNY'}).json());await pending;
  const quota=()=>h.elements.get('users').children[0].children[5].textContent;
  assert.equal(quota(),'1');assert.equal(h.button('CNY').disabled,true);
  assert.equal(h.elements.get('user-rate-warning').hidden,false);
  assert.equal(h.elements.get('quota-heading').textContent,'剩余额度（USD）');
  h.ctx.fetch=async()=>({ok:false,json:async()=>({error:'站点 QuotaPerUnit 无效'})});
  await h.run('load()');
  assert.match(h.elements.get('status').textContent,/QuotaPerUnit/);
  assert.equal(quota(),'—');
  await h.elements.get('search').fire('input');
  assert.equal(quota(),'—');
  h.ctx.fetch=async()=>listResponse(sample,{default_currency:'CNY',usd_cny_rate:'7.2'});
  await h.run('load()');
  assert.equal(quota(),'7.2');assert.equal(h.button('CNY').disabled,false);
  assert.equal(h.elements.get('user-rate-warning').hidden,true);
});
const quote={quota_per_unit:'500000',usd_cny_rate:'7.3',check:'fixture-confirmation'};
test('adjustment currency is independent of the list; preview and confirmation use the same quote',async()=>{
  const h=await harness({default_currency:'CNY'});
  await h.button('USD').fire('click');
  const el=id=>h.elements.get(id);
  assert.equal(el('amount-currency').value,'CNY');
  h.run('selected.add(1)');el('amount').value='73';el('mode').value='subtract';
  const calls=[];
  h.ctx.fetch=async(url,options)=>{
    if(url==='/cockpit/api/users')return listResponse(sample);
    calls.push(JSON.parse(options.body));
    if(url.endsWith('/preview'))return {ok:true,json:async()=>({mode:'subtract',currency:'CNY',amount:'73',total_amount:'73',quote,
      equivalent_amount:'10',equivalent_total_amount:'10',
      users:[{id:1,username:'alice',before:'7.3',estimated_after:'-65.7',equivalent_before:'1',equivalent_after:'-9'}]})};
    return {ok:true,json:async()=>waveResponse([1])};
  };
  await el('preview').fire('click');
  assert.deepEqual(calls[0],{user_ids:[1],mode:'subtract',amount:'73',currency:'CNY'});
  assert.match(el('confirm-summary').textContent,/1 USD = 7.3 RMB/);
  assert.deepEqual(el('preview-rows').children[0].children.map(td=>td.textContent),['alice','7.3','−73','-65.7','待执行']);
  assert.equal(el('preview-currency').hidden,false);
  await h.previewButton('USD').fire('click');
  assert.deepEqual(el('preview-rows').children[0].children.map(td=>td.textContent),['alice','1','−10','-9','待执行']);
  assert.equal(el('amount-currency').value,'CNY');
  assert.match(el('confirm-summary').textContent,/原输入每人 73 RMB/);
  assert.equal(calls.length,1);
  await el('apply').fire('click');
  assert.deepEqual(calls[1],{...calls[0],quote});
  assert.equal(el('confirm-dialog').open,true);
  await h.previewButton('CNY').fire('click');
  assert.deepEqual(el('preview-rows').children[0].children.map(td=>td.textContent),['alice','7.3','−73','-65.7','成功']);
  assert.equal(el('preview-rows').children[0].children.at(-1).textContent,'成功');
  await el('apply').fire('click');
  assert.equal(calls.length,2);
  await el('cancel').fire('click');
  assert.equal(el('confirm-dialog').open,false);
});
test('changing input currency clears the amount and drops the previous in-flight preview',async()=>{
  const h=await harness();h.run('selected.add(1)');
  const amount=h.elements.get('amount'),unit=h.elements.get('amount-currency');
  amount.value='10';h.elements.get('mode').value='add';
  let release;h.ctx.fetch=async()=>({ok:true,json:()=>new Promise(resolve=>{release=resolve;})});
  const request=h.elements.get('preview').fire('click');await settle();
  unit.value='CNY';await unit.fire('change');
  release({mode:'add',currency:'USD',amount:'10',total_amount:'10',quote,users:[{id:1,username:'alice',before:1,estimated_after:11}]});await request;
  assert.equal(amount.value,'');assert.equal(h.run('pending'),null);assert.equal(h.elements.get('confirm-dialog').open,false);
});
test('a one-quota input remains exact when the site has no usable RMB rate',async()=>{
  const h=await harness({default_currency:'CNY',usd_cny_rate:null});
  const el=id=>h.elements.get(id);
  h.run('selected.add(1)');el('amount').value='0.000002';el('mode').value='add';
  h.ctx.fetch=async(url,options)=>{
    assert.ok(url.endsWith('/preview'));
    const body=JSON.parse(options.body);
    return {ok:true,json:async()=>({...body,quote:{...quote,usd_cny_rate:null},total_amount:body.amount,
      equivalent_amount:null,equivalent_total_amount:null,
      users:[{id:1,username:'alice',before:'1',estimated_after:'1.000002'}]})};
  };
  await el('preview').fire('click');
  assert.equal(el('preview-currency').hidden,true);
  assert.match(el('confirm-summary').textContent,/0\.000002 USD/);
  assert.equal(el('preview-rows').children[0].children[2].textContent,'+0.000002');
});
test('stale quote during a later group marks the whole unsent group and does not repeat the first',async()=>{
  const h=await harness();await confirmPreview(h,[1,2,3,4,5,6,7,8,9,10,11]);
  const waves=[];
  h.ctx.fetch=async(url,options)=>{
    if(url==='/cockpit/api/users')return listResponse(sample);
    const body=JSON.parse(options.body),wave=body.user_ids;
    assert.equal(body.quote.check,'group-'+waves.length);
    assert.equal('wave_checks' in body,false);waves.push(wave);
    return waves.length===1?{ok:true,json:async()=>waveResponse(wave)}:
      {ok:false,status:409,json:async()=>({code:'QUOTA_QUOTE_CHANGED',error:'汇率已变更，请重新预览。'})};
  };
  await h.elements.get('apply').fire('click');
  assert.deepEqual(waves,[[1,2,3,4,5],[6,7,8,9,10]]);
  assert.equal(receipt(h,5),'成功');
  assert.equal(receipt(h,6),'未发起');
  assert.equal(h.elements.get('confirm-dialog').open,true);
  assert.match(h.elements.get('execution-progress').textContent,/成功 5 人，后续 6 人未发起.*重新预览/);
});
test('disabled users require explicit status opt-in and are removed on opt-out',async()=>{
  const h=await harness();await h.change('status-disabled',true);
  assert.equal(h.elements.get('users').children.length,3);
  assert.equal(h.elements.get('users').children[1].children[4].textContent,'禁用');
  h.run("selectedGroups.add('default')");await h.elements.get('select-groups').fire('click');
  assert.deepEqual(h.ids(),[1,2]);
  await h.change('status-disabled',false);
  assert.deepEqual(h.ids(),[1]);
  await h.elements.get('select-groups').fire('click');assert.deepEqual(h.ids(),[1]);
});
test('disabled-only and empty status selections are respected by select-all',async()=>{
  const h=await harness();await h.change('status-disabled',true);await h.change('status-enabled',false);
  h.elements.get('select-all').checked=true;await h.elements.get('select-all').fire('change');
  assert.deepEqual(h.ids(),[2,3]);
  await h.change('status-disabled',false);
  assert.deepEqual(h.ids(),[]);assert.equal(h.elements.get('users').children.length,0);
  assert.equal(h.elements.get('preview').disabled,true);
});
test('refresh prunes accounts that become disabled under the enabled filter',async()=>{
  const h=await harness();h.run('selected.add(1)');
  h.setRows(sample.map(r=>({...r,status:2})));await h.run('load()');
  assert.deepEqual(h.ids(),[]);assert.equal(h.elements.get('users').children.length,0);
});
test('a pending preview cannot reopen after its status filter changes',async()=>{
  const h=await harness();h.run('selected.add(1)');h.elements.get('amount').value='10';h.elements.get('mode').value='add';
  let release;h.ctx.fetch=async()=>({ok:true,json:()=>new Promise(resolve=>{release=resolve;})});
  const request=h.elements.get('preview').fire('click');await settle();
  await h.change('status-enabled',false);release({mode:'add',currency:'USD',amount:'10',total_amount:'10',quote,users:[{id:1,username:'alice',before:'1',estimated_after:'11'}]});await request;
  assert.equal(h.elements.get('confirm-dialog').open,false);
  assert.equal(h.elements.get('preview').disabled,true);
});

async function confirmPreview(h,ids){
  const rows=ids.map(id=>({...sample[0],id,username:'user-'+id}));
  h.setRows(rows);await h.run('load()');
  await h.change('select-all',true);
  h.elements.get('mode').value='add';h.elements.get('amount').value='380';
  const original=h.ctx.fetch;
  h.ctx.fetch=async(url,init)=>{
    assert.equal(url,'/cockpit/api/users/quota/preview');
    const body=JSON.parse(init.body);
    assert.deepEqual(body,{user_ids:ids,mode:'add',amount:'380',currency:'USD'});
    return {ok:true,json:async()=>({...body,quote,total_amount:String(380*ids.length),
      wave_checks:Array.from({length:Math.ceil(ids.length/5)},(_,i)=>'group-'+i),
      users:rows.map(({id,username})=>({id,username,before:'1',estimated_after:'381'}))})};
  };
  await h.elements.get('preview').fire('click');
  h.ctx.fetch=original;
  assert.equal(h.elements.get('confirm-dialog').open,true);
  assert.equal(h.elements.get('preview-rows').children.length,ids.length);
}
function receipt(h,id){
  const row=h.elements.get('preview-rows').children.find(tr=>tr.children[0].textContent==='user-'+id);
  return row.children.at(-1).textContent;
}
function waveResponse(wave,failedId){return {completed:!wave.includes(failedId),results:wave.map(id=>({id,ok:id!==failedId,message:id===failedId?'失败':''}))};}
test('more than 100 selected users stay enabled and execute in waves of at most five',async()=>{
  const h=await harness();const ids=Array.from({length:103},(_,i)=>i+1);
  const rows=ids.map(id=>({...sample[0],id}));h.setRows(rows);await h.run('load()');
  h.run("selectedGroups.add('default')");await h.elements.get('select-groups').fire('click');
  assert.equal(h.ids().length,103);assert.equal(h.elements.get('preview').disabled,false);
  await confirmPreview(h,ids);const waves=[];
  h.ctx.fetch=async(url,options)=>{
    if(url==='/cockpit/api/users')return listResponse(rows);
    const wave=JSON.parse(options.body).user_ids;waves.push(wave);
    return {ok:true,json:async()=>waveResponse(wave)};
  };
  await h.elements.get('apply').fire('click');
  assert.equal(waves.length,21);assert.equal(waves.at(-1).length,3);
  assert.deepEqual(waves.flat(),ids);assert.ok(waves.every(w=>w.length<=5));
  assert.match(h.elements.get('execution-progress').textContent,/完成：103 人/);
  assert.equal(h.elements.get('apply').disabled,true);
  await h.elements.get('apply').fire('click');assert.equal(waves.length,21);
});
test('the next wave waits for the current HTTP response; duplicate clicks do not resend',async()=>{
  const h=await harness(),ids=Array.from({length:11},(_,i)=>i+1);await confirmPreview(h,ids);
  let release;const waves=[];
  h.ctx.fetch=async(url,options)=>{
    if(url==='/cockpit/api/users')return listResponse(sample);
    const wave=JSON.parse(options.body).user_ids;waves.push(wave);
    return {ok:true,json:waves.length===1?()=>new Promise(resolve=>{release=()=>resolve(waveResponse(wave));}):async()=>waveResponse(wave)};
  };
  const request=h.elements.get('apply').fire('click');await settle();
  assert.equal(waves.length,1);await h.elements.get('apply').fire('click');assert.equal(waves.length,1);
  release();await request;assert.deepEqual(waves.map(w=>w.length),[5,5,1]);
});
test('a failed wave records all concurrent outcomes and leaves later users unstarted',async()=>{
  const h=await harness(),ids=Array.from({length:12},(_,i)=>i+1);await confirmPreview(h,ids);const waves=[];
  h.ctx.fetch=async(url,options)=>{
    if(url==='/cockpit/api/users')return listResponse(sample);
    const wave=JSON.parse(options.body).user_ids;waves.push(wave);
    return {ok:true,json:async()=>waveResponse(wave,7)};
  };
  await h.elements.get('apply').fire('click');assert.equal(waves.length,2);
  assert.match(h.elements.get('execution-progress').textContent,/成功 9 人，后续 2 人未发起/);
  assert.equal(receipt(h,8),'成功');
  assert.match(receipt(h,7),/失败/);
  assert.equal(receipt(h,11),'未发起');
});
test('transport failure marks the sent wave uncertain and never retries',async()=>{
  const h=await harness();await confirmPreview(h,[1,2,3,4,5,6]);let calls=0;
  h.ctx.fetch=async(url)=>{if(url==='/cockpit/api/users')return listResponse(sample);calls++;throw new Error('断开');};
  await h.elements.get('apply').fire('click');assert.equal(calls,1);
  assert.match(receipt(h,1),/结果待核对/);
  assert.equal(receipt(h,6),'未发起');
});
test('incomplete per-user response stops dispatch instead of treating the wave as successful',async()=>{
  const h=await harness();await confirmPreview(h,[1,2,3,4,5,6]);let calls=0;
  h.ctx.fetch=async(url)=>{
    if(url==='/cockpit/api/users')return listResponse(sample);
    calls++;return {ok:true,json:async()=>({completed:true,results:[{id:1,ok:true}]})};
  };
  await h.elements.get('apply').fire('click');assert.equal(calls,1);
  assert.match(receipt(h,1),/结果待核对/);
  assert.equal(receipt(h,6),'未发起');
});
for(const change of ['amount','mode','clear','select-all','select-groups','deselect-groups','user-checkbox'])test(`late quota preview is discarded after ${change}`,async()=>{
  const h=await harness();h.run("selected.add(1);selectedGroups.add('default');render()");h.elements.get('amount').value='10';h.elements.get('mode').value='add';
  let release;h.ctx.fetch=async()=>({ok:true,json:()=>new Promise(resolve=>{release=resolve;})});
  const request=h.elements.get('preview').fire('click');await settle();
  if(change==='amount'){h.elements.get('amount').value='99';await h.elements.get('amount').fire('input');}
  else if(change==='mode'){h.elements.get('mode').value='subtract';await h.elements.get('mode').fire('change');}
  else if(change==='clear')await h.elements.get('clear-selection').fire('click');
  else if(change==='select-all')await h.change('select-all',false);
  else if(change==='user-checkbox'){const checkbox=h.elements.get('users').children[0].children[0].children[0];checkbox.checked=false;await checkbox.fire('change');}
  else await h.elements.get(change).fire('click');
  release({mode:'add',currency:'USD',amount:'10',total_amount:'10',quote,users:[{id:1,username:'alice',before:'1',estimated_after:'11'}]});await request;
  assert.equal(h.elements.get('confirm-dialog').open,false);
  assert.equal(h.run('pending'),null);
});
test('outdated preview errors do not erase a newer confirmation',async()=>{
  const h=await harness();h.run('selected.add(1)');h.elements.get('amount').value='10';h.elements.get('mode').value='add';
  let reject;h.ctx.fetch=()=>new Promise((_,r)=>{reject=r;});
  const old=h.elements.get('preview').fire('click');await settle();
  h.elements.get('amount').value='99';await h.elements.get('amount').fire('input');
  h.ctx.fetch=async()=>({ok:true,json:async()=>({mode:'add',currency:'USD',amount:'99',total_amount:'99',quote,users:[{id:1,username:'alice',before:'1',estimated_after:'100'}]})});
  await h.elements.get('preview').fire('click');reject(new Error('obsolete'));await old;
  assert.equal(h.elements.get('confirm-dialog').open,true);
  assert.equal(h.run('pending.amount'),'99');
});
