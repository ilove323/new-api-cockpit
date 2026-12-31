/* DOM fixtures only: table formatting, column choices and optional failure queries. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.join(__dirname,'../src/new_api_cockpit/static');
const html=fs.readFileSync(path.join(root,'../templates/index.html'),'utf8');
class Element{
  constructor(){this.children=[];this.dataset={};this.attrs={};this.events={};this.checked=false;this.disabled=false;this.value='';this.textContent='';this.style={setProperty(){}};this.classList={toggle(){},add(){}};}
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.children=items;}
  addEventListener(type,fn){(this.events[type]??=[]).push(fn);}
  async fire(type){for(const fn of this.events[type]||[])await fn({preventDefault(){}});}
  setAttribute(key,value){this.attrs[key]=value;}
  querySelectorAll(selector){
    if(selector==='[data-usd]')return descendants(this).filter(el=>Object.hasOwn(el.dataset,'usd'));
    return descendants(this).filter(el=>selector==='label'?el.tag==='label':el.tag==='input'&&el.checked);
  }
}
function descendants(el){return el.children.flatMap(child=>[child,...descendants(child)]);}
function harness({search='',preferences,site='CNY',rate='1',usageRows=[row]}={}){
  const elements=new Map();
  const get=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
  const columns=new Map(),headers=new Map(),controls=[];
  for(const match of html.matchAll(/<(input|th|button)\b([^>]*)>/g)){
    const attrs=Object.fromEntries([...match[2].matchAll(/([\w-]+)="([^"]*)"/g)].map(m=>[m[1],m[2]]));
    if(!attrs['data-column-toggle']&&!attrs['data-column']&&!Object.keys(attrs).some(k=>/data-(detail-mode|model-mode|\w+-currency|preset|ranking)/.test(k)))continue;
    const el=attrs.id?get(attrs.id):new Element();el.tag=match[1];el.attrs=attrs;el.id=attrs.id||'';
    el.checked=/\bchecked\b/.test(match[2]);el.hidden=/\bhidden\b/.test(match[2]);
    for(const [key,value] of Object.entries(attrs))if(key.startsWith('data-'))el.dataset[key.slice(5).replace(/-([a-z])/g,(_,c)=>c.toUpperCase())]=value;
    if(attrs['data-column-toggle'])columns.set(attrs['data-column-toggle'],el);
    else if(attrs['data-column'])headers.set(attrs['data-column'],el);
    else controls.push(el);
  }
  const allCells=()=>[...headers.values(),...descendants(get('rows')),...descendants(get('totals'))];
  const select=selector=>{
    if(selector.startsWith('[data-column-toggle]'))return [...columns.values()].filter(el=>!selector.includes(':checked')||el.checked).filter(el=>!selector.includes(':not(:disabled)')||!el.disabled);
    if(selector==='#usage-table [data-column]')return allCells().filter(el=>el.dataset.column);
    if(selector==='#usage-table .empty')return allCells().filter(el=>el.className==='empty');
    const filter=selector.match(/^#(\w+)-options input:checked$/);
    if(filter)return get(filter[1]+'-options').querySelectorAll('input:checked');
    const control=selector.match(/^\[data-(detail-mode|model-mode|\w+-currency|preset|ranking)\]$/);
    if(control)return controls.filter(el=>Object.hasOwn(el.attrs,'data-'+control[1]));
    return [];
  };
  const storage=new Map(preferences?[['new-api-cockpit.visible-columns.v2',JSON.stringify(preferences)]]:[]),requests=[];
  get('start').value='2026-09-01T00:00:00';get('end').value='2026-09-30T23:59:59';
  const defaultResponse=url=>{
    const u=new URL(url,'https://fixture.invalid'),params=u.searchParams;
    let rows=usageRows.map(item=>({...item}));
    if(params.get('include_failures')==='1')rows=[{...row,failure_count:3,failure_codes:{429:3}},{...row,user_id:2,username:'failure-only',model_name:'failed-model',request_count:0,amount:0,total_tokens:0,input_tokens:0,output_tokens:0,cache_read_tokens:0,cache_write_tokens:0,failure_count:1,failure_codes:{502:1}}];
    if(u.pathname.endsWith('/tokens'))rows=[{token_id:1,token_name:'key'}];
    if(u.pathname.endsWith('/groups'))rows=[{group_name:'default'}];
    return {ok:true,json:async()=>({start:params.get('start'),end:params.get('end'),rows,currency_display:{default_currency:site,usd_cny_rate:rate,rate_source:'USDExchangeRate'},totals:{duration_seconds:60},updated_at:'2026-10-04T12:00:00+08:00'})};
  };
  let respond=defaultResponse;
  const scope={epoch:1,current:{id:7},guard(epoch){if(epoch!==this.epoch)throw new Error('stale scope');},
    url(url){const u=new URL(url,'https://fixture.invalid');u.searchParams.set('scope_id',this.current.id);return u.pathname+u.search;},
    async request(url){url=this.url(url);requests.push(url);return respond(url);}};
  const context={URLSearchParams,Scope:scope,
    window:{location:{search,assign:url=>{context.exportURL=url;}},addEventListener(){}},
    localStorage:{getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value)},
    document:{getElementById:get,createElement:tag=>{const el=new Element();el.tag=tag;return el;},createTextNode:text=>{const el=new Element();el.textContent=text;return el;},querySelectorAll:select,querySelector:selector=>select(selector)[0]||null},
    hideMoneyTooltip(){},bindDetailTooltip:(cell,formula)=>{cell.formula=formula;},
    rowMoneyFormula:row=>row.amount,totalMoneyFormula:(rows,amount)=>amount,
  };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(root,'report-currency.js'),'utf8'),context);
  context.window.CockpitReportCurrency.configure({default_currency:site,usd_cny_rate:rate,rate_source:'USDExchangeRate'});
  vm.runInContext(fs.readFileSync(path.join(root,'presets.js'),'utf8'),context);
  vm.runInContext(fs.readFileSync(path.join(root,'tabs.js'),'utf8'),context);
  vm.runInContext(fs.readFileSync(path.join(root,'app.js'),'utf8'),context);
  return {elements,columns,headers,storage,requests,context,defaultResponse,respond:fn=>{respond=fn;},run:code=>vm.runInContext(code,context),open:id=>{
    const picker=get(id+'-filter');picker.open=true;return picker.fire('toggle');
  },select:(id,value)=>{
    const input=get(id+'-options').querySelectorAll('label').flatMap(el=>el.children).find(el=>el.tag==='input'&&el.value===value);
    assert.ok(input,`${id}: ${value}`);input.checked=true;
  }};
}
const row={user_id:1,username:'tester',model_name:'gpt',tier_name:'low',token_id:1,token_name:'key',
  request_count:2,total_tokens:1000000,input_tokens:800000,output_tokens:10,
  cache_read_tokens:199990,cache_write_tokens:0,group_ratio:3.456789,
  input_price:2,output_price:10.123456,cache_price:0.0049,write_price:null,amount:1234.567891};
test('calendar shortcut clicks fill Beijing bounds and query the current ledger once',async()=>{
  for(const [preset,start,end] of [
    ['three-months','2026-08-01T00:00:00','2026-10-27T02:20:54'],
    ['yesterday','2026-10-26T00:00:00','2026-10-26T23:59:59'],
  ]){
    const h=harness();h.run("Date.now=()=>Date.parse('2026-10-26T18:20:54.987Z')");
    const buttons=h.context.document.querySelectorAll('[data-preset]'),button=buttons.find(b=>b.dataset.preset===preset);
    assert.ok(button);await button.fire('click');
    for(let i=0;i<20;i++)await Promise.resolve();
    assert.equal(h.elements.get('start').value,start);assert.equal(h.elements.get('end').value,end);
    const requests=h.requests.filter(url=>url.startsWith('/cockpit/api/statistics/usage?'));
    assert.equal(requests.length,1);
    const params=new URL(requests[0],'https://fixture.invalid').searchParams;
    assert.equal(params.get('start'),start);assert.equal(params.get('end'),end);assert.equal(params.get('scope_id'),'7');
    assert.equal(button.attrs['aria-pressed'],'true');assert.equal(button.disabled,false);
    assert.ok(buttons.filter(b=>b!==button).every(b=>b.attrs['aria-pressed']==='false'));
  }
});
test('money distinguishes zero, tiny charges and credits, and missing prices without padding',()=>{
  const h=harness();
  for(const [value,expected] of [
    [0,'0'],['-0','0'],[0.000001,'0.0001'],[-0.000001,'-0.0001'],
    [0.0049,'0.0049'],[0.123456,'0.1235'],[-0.123456,'-0.1235'],
    [0.99999,'1'],[1.0049,'1'],[-12.3456,'-12.35'],['100.50','100.5'],
    ['1234.567891','1,234.57'],[10000,'10,000'],[null,'—'],['n/a','—']
  ]){
    assert.equal(h.run(`tableMoney(${JSON.stringify(value)})`),expected,String(value));
  }
  assert.equal(h.run('tableMoney(undefined)'),'—');
  assert.equal(h.run('number(3.456789)'),'3.456789');
});

test('fourth ranking tab queries all channels for the displayed report, not unsent inputs or detail filters',async()=>{
  const h=harness(),calls=[];
  h.context.window.CockpitChannelFlow={reset(){calls.push(['reset']);},hide(){calls.push(['hide']);},show(container,range){calls.push(['show',range]);}};
  const ids=[...html.matchAll(/data-ranking="([^"]+)"/g)].map(match=>match[1]);
  assert.deepEqual(ids,['model_amount','user_tokens','user_amount','channel_flow']);
  await h.run('query()');
  assert.equal(calls.filter(row=>row[0]==='show').length,0,'Normal page queries do not load channel flow');
  const before=h.requests.length;
  h.elements.get('start').value='2026-10-04T00:00:00';
  await h.elements.get('tab-channel-flow').fire('click');
  const shown=calls.filter(row=>row[0]==='show').at(-1)[1];
  assert.deepEqual(JSON.parse(JSON.stringify(shown)),{start:h.run('snapshot.start'),end:h.run('snapshot.end')});
  assert.equal(h.elements.get('chart').attrs['aria-labelledby'],'tab-channel-flow');
  assert.equal(h.requests.length,before,'The extra view does not query tokens or repeat the report');
  await h.elements.get('tab-model').fire('click');
  assert.equal(h.elements.get('chart').attrs['aria-labelledby'],'tab-model');
});
test('usage rows and footer format money independently of ratios and tokens',()=>{
  const h=harness();h.run(`snapshot={rows:[${JSON.stringify(row)}]};renderDetails()`);
  const cells=new Map(h.elements.get('rows').children[0].children.map(c=>[c.dataset.column,c]));
  for(const [column,expected] of Object.entries({amount:'1,234.57',amount_per_million:'1,234.57',group_ratio:'3.456789',total_tokens:'1,000,000'})){
    assert.equal(cells.get(column).textContent,expected,column);
  }
  const footer=h.elements.get('totals').children[0].children.find(c=>c.dataset.column==='amount');
  assert.equal(footer.textContent,'1,234.57');
  assert.equal(cells.get('amount').formula(),row.amount);
  assert.equal(Number(footer.formula()),row.amount);
  assert.equal(h.run('snapshot.rows[0].amount'),row.amount);
});
test('display minimum does not inflate totals or turn a real ranking into a tie',async()=>{
  const usageRows=[{...row,model_name:'a',amount:'0.000002'},{...row,model_name:'z',amount:'0.000004'}];
  const h=harness({site:'USD',rate:'7.3',usageRows});
  await h.run('query()');
  const fee=tr=>tr.children.find(c=>c.dataset.column==='amount');
  assert.deepEqual(h.elements.get('rows').children.map(tr=>fee(tr).textContent),['0.0001','0.0001']);
  assert.equal(h.elements.get('amount').textContent,'$ 0.0001');
  const footer=fee(h.elements.get('totals').children[0]);
  assert.equal(footer.textContent,'0.0001');
  assert.equal(Number(footer.formula()),0.000006);
  const bars=h.elements.get('chart').children;
  assert.deepEqual(bars.map(bar=>bar.children[0].textContent),['1. z','2. a']);
  assert.deepEqual(bars.map(bar=>bar.children.at(-1).textContent),['$ 0.0001','$ 0.0001']);
});
test('unused pickers never query; opening twice uses the same range, not unsent dates',async()=>{
  const h=harness();
  await h.run('query()');
  assert.equal(h.requests.length,1);
  h.elements.get('start').value='2026-08-01T00:00:00';
  await h.open('token');await h.open('token');
  assert.equal(h.requests.length,2);
  const fetched=new URL(h.requests.at(-1),'https://fixture.invalid');
  assert.ok(fetched.pathname.endsWith('/tokens'));
  assert.equal(fetched.searchParams.get('start'),h.run('snapshot.start'));
  h.elements.get('token-filter').open=false;
  await h.run('query()');assert.equal(h.requests.length,3);
  await h.open('token');assert.equal(h.requests.length,4);
  assert.equal(new URL(h.requests.at(-1),'https://fixture.invalid').searchParams.get('start'),'2026-08-01T00:00:00');
});
test('a slow filter cannot block the total or replace a newer report for the same ledger',async()=>{
  const h=harness();
  let release;
  h.respond(url=>{
    if(url.includes('/tokens?'))return new Promise(resolve=>{release=()=>resolve({
      ok:true,json:async()=>({rows:[{token_id:999,token_name:'obsolete'}]})
    });});
    return h.defaultResponse(url);
  });
  await h.run('query()');
  assert.equal(h.elements.get('export').disabled,false);
  assert.equal(h.elements.get('rows').children.length,1);
  assert.equal(h.requests.length,1);
  const pending=h.open('token');
  await h.open('token');
  assert.equal(h.requests.filter(u=>u.includes('/tokens?')).length,1);
  assert.equal(h.elements.get('token-options').attrs['aria-busy'],'true');
  assert.equal(h.elements.get('group-options').attrs['aria-busy'],'false');
  h.respond(h.defaultResponse);
  h.elements.get('end').value='2026-10-03T23:59:59';
  await h.run('query()');
  release();await pending;
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(h.run('snapshot.end'),'2026-10-03T23:59:59');
  h.select('token','1');
  assert.equal(h.elements.get('token-options').querySelectorAll('label').length,1);
});
test('filter errors are local on first paint and never expand an existing selection',async()=>{
  const h=harness();
  h.respond(url=>url.includes('/groups?')?{ok:false}:h.defaultResponse(url));
  await h.run('query()');
  assert.equal(h.elements.get('rows').children.length,1);
  await h.open('group');
  assert.match(h.elements.get('group-options').textContent,/失败/);
  h.respond(h.defaultResponse);
  await h.open('group');
  assert.equal(h.elements.get('group-options').querySelectorAll('label').length,1);
  await h.open('token');
  h.select('token','1');
  await h.run('refreshSelection()');
  const before=h.run('snapshot');
  h.elements.get('start').value='2026-09-12T00:00:00';
  h.respond(url=>url.includes('/tokens?')?Promise.reject(new Error()):h.defaultResponse(url));
  await h.run('query()');
  assert.equal(h.run('snapshot'),before);
  assert.equal(h.run("selectedFilterValues('token').has('1')"),true);
  assert.match(h.elements.get('status').textContent,/筛选项加载失败/);
});
test('optional columns default off even with old dev URLs, and saved choices restore independently',async()=>{
  const optional=['cache_hit_rate','amount_per_million','failure_requests'];
  for(const search of ['', '?dev=1','?dev=2']){
    const h=harness({search});
    for(const column of optional){assert.equal(h.columns.get(column).checked,false);assert.equal(h.headers.get(column).hidden,true);}
    await h.run('query()');assert.ok(h.requests.every(url=>!url.includes('include_failures')&&!url.includes('dev=')));
  }
  const h=harness({preferences:['username','amount']});
  assert.equal(h.run('visibleColumnCount()'),3); // Two chosen values plus the fixed log action.
  for(const column of optional)assert.equal(h.columns.get(column).checked,false);
  h.columns.get('cache_hit_rate').checked=true;await h.columns.get('cache_hit_rate').fire('change');
  const saved=JSON.parse(h.storage.get('new-api-cockpit.visible-columns.v2'));
  const restored=harness({preferences:saved});
  assert.equal(restored.columns.get('cache_hit_rate').checked,true);
  assert.equal(restored.columns.get('failure_requests').checked,false);
});
test('computed column choices show row and total metrics without fetching or altering source values',async()=>{
  const h=harness();await h.run('query()');const count=h.requests.length;
  for(const column of ['cache_hit_rate','amount_per_million']){h.columns.get(column).checked=true;await h.columns.get(column).fire('change');}
  const cells=h.elements.get('rows').children[0].children;
  assert.equal(cells.find(c=>c.dataset.column==='cache_hit_rate').textContent,'20%');
  assert.equal(cells.find(c=>c.dataset.column==='amount_per_million').textContent,'1,234.57');
  for(const parent of ['rows','totals'])for(const column of ['cache_hit_rate','amount_per_million']){
    assert.equal(h.elements.get(parent).children[0].children.find(c=>c.dataset.column===column).hidden,false);
  }
  assert.equal(h.requests.length,count);assert.equal(h.run('snapshot.rows[0].amount'),row.amount);
  await h.elements.get('export').fire('click');
  const exported=new URL(h.context.exportURL,'https://fixture.invalid');
  assert.equal(exported.searchParams.get('scope_id'),'7');
  assert.equal(exported.searchParams.has('include_failures'),false);
  assert.equal(exported.searchParams.has('cache_hit_rate'),false);
});
test('failure column uses explicit flags on all queries and displayed dates, preserving filters and modes',async()=>{
  const h=harness();await h.run('query()');
  const metrics=Object.fromEntries(['amount','counts','tpm','rpm'].map(id=>[id,h.elements.get(id).textContent]));
  const charts=h.elements.get('chart').children.length;
  const start=h.run('snapshot.start'),end=h.run('snapshot.end');
  h.elements.get('start').value='2026-10-01T00:00:00';h.elements.get('end').value='2026-10-04T12:00:00';
  const before=h.requests.length,toggle=h.columns.get('failure_requests');
  toggle.checked=true;await toggle.fire('change');
  assert.equal(h.headers.get('failure_requests').hidden,false);
  assert.equal(h.elements.get('rows').children.length,2);
  assert.equal(h.elements.get('rows').children[0].children.find(c=>c.dataset.column==='failure_requests').textContent,'429 3次');
  assert.equal(h.elements.get('totals').children[0].children.find(c=>c.dataset.column==='failure_requests').textContent,'429 3次\n502 1次');
  for(const [id,value] of Object.entries(metrics))assert.equal(h.elements.get(id).textContent,value,id);
  assert.equal(h.elements.get('chart').children.length,charts);
  await h.run("refreshSelection('token')");
  await h.open('token');await h.open('group');
  for(const [id,value] of [['user','1'],['model','model:gpt'],['token','1'],['group','default']])h.select(id,value);
  await h.run("refreshSelection()");h.run("setModelMode('summary');renderDetails()");
  const requests=h.requests.slice(before);
  for(const path of ['/usage','/usage/tokens','/usage/groups','/usage/by-token','/usage/by-selection'])assert.ok(requests.some(url=>new URL(url,'https://fixture.invalid').pathname.endsWith(path)),path);
  for(const url of requests){const params=new URL(url,'https://fixture.invalid').searchParams;
    assert.equal(params.get('include_failures'),'1');assert.equal(params.get('start'),start);assert.equal(params.get('end'),end);assert.equal(params.get('scope_id'),'7');assert.equal(params.has('dev'),false);
  }
  const off=h.requests.length;toggle.checked=false;await toggle.fire('change');
  assert.equal(h.headers.get('failure_requests').hidden,true);assert.equal(toggle.disabled,false);
  assert.ok(h.requests.slice(off).every(url=>!url.includes('include_failures')));
  assert.equal(h.run('detailMode'),'token');assert.equal(h.run('modelMode'),'summary');
  for(const [id,value] of [['user','1'],['model','model:gpt'],['token','1'],['group','default']])assert.equal(h.run(`selectedFilterValues('${id}').has('${value}')`),true);
  assert.equal(h.elements.get('rows').children.length,1);
  assert.equal(h.run('snapshot.start'),start);assert.equal(h.elements.get('start').value,'2026-10-01T00:00:00');
  await h.elements.get('export').fire('click');assert.ok(!h.context.exportURL.includes('include_failures'));
});
test('all columns explicitly enables failures; empty rows keep their colspan in sync',async()=>{
  const h=harness();await h.run('query()');await h.elements.get('show-all-columns').fire('click');
  assert.ok([...h.columns.values()].every(column=>column.checked));assert.ok(h.requests.at(-1).includes('include_failures=1'));
  h.run('snapshot.rows=[];renderDetails()');
  const empty=h.elements.get('rows').children[0].children[0];assert.equal(empty.colSpan,h.columns.size+1);
  h.columns.get('cache_hit_rate').checked=false;await h.columns.get('cache_hit_rate').fire('change');
  assert.equal(empty.colSpan,h.columns.size);
});
test('failed diagnostic reload restores the prior column selection and data',async()=>{
  const h=harness();await h.run('query()');
  h.respond(()=>({ok:false,json:async()=>({error:'fixture failure'})}));
  const toggle=h.columns.get('failure_requests');toggle.checked=true;await toggle.fire('change');
  assert.equal(toggle.checked,false);assert.equal(toggle.disabled,false);assert.equal(h.headers.get('failure_requests').hidden,true);
  assert.match(h.elements.get('status').textContent,/fixture failure.*仍显示 2026-09/);
  assert.equal(h.run('snapshot.rows[0].amount'),row.amount);
});
test('a delayed token response cannot overwrite the same-date snapshot after failure column changes',async()=>{
  const h=harness();await h.run('query()');let release;
  h.respond(url=>url.includes('/by-token?')?{ok:true,json:()=>new Promise(resolve=>{release=resolve;})}:h.defaultResponse(url));
  const pending=h.run("refreshSelection('token')");for(let i=0;i<5;i++)await Promise.resolve();assert.equal(typeof release,'function');
  const toggle=h.columns.get('failure_requests');toggle.checked=true;await toggle.fire('change');
  release({rows:[{...row,username:'stale'}]});await pending;
  assert.equal(h.run('tokenSnapshot'),null);
  assert.equal(h.run('snapshot.rows[0].failure_count'),3);
});
test('token detail and model-summary tables keep the same presentation-only formatting',()=>{
  for(const [detail,model] of [['token','model'],['summary','summary'],['token','summary']]){
    const h=harness();h.run(`detailMode='${detail}';modelMode='${model}';snapshot={rows:[${JSON.stringify(row)}]};tokenSnapshot=snapshot;renderDetails()`);
    const amount=h.elements.get('rows').children[0].children.find(c=>c.dataset.column==='amount');
    assert.equal(amount.textContent,'1,234.57');assert.equal(Number(amount.formula()),row.amount);
  }
});
test('retired billing selections open the amount column and cannot reappear via show all',async()=>{
  const prices=['input_price','output_price','cache_price','write_price','write_1h_price','write_12h_price',
    'image_input_price','image_cache_price','image_output_price','audio_input_price','audio_output_price',
    'image_count','fixed_price','billing_method','billing_unit','rule_multiplier','pricing_status','historical_tier','task_plugin'];
  for(const field of prices){
    const old=harness({preferences:['username',field]});
    assert.deepEqual([...old.run('visibleColumns()')],['username','amount'],field);
  }
  const h=harness({preferences:['username',...prices]});
  await h.run('query()');
  await h.elements.get('show-all-columns').fire('click');
  for(const key of prices){
    assert.equal(h.columns.has(key),false);
    assert.equal(h.headers.has(key),false);
    for(const section of ['rows','totals']){
      assert.ok(!h.elements.get(section).children[0].children.some(c=>c.dataset.column===key));
    }
  }
  const saved=JSON.parse(h.storage.get('new-api-cockpit.visible-columns.v2'));
  assert.deepEqual(saved,[...h.columns.keys()]);
  assert.ok(saved.includes('amount')&&saved.includes('total_tokens'));
});
test('old token column choices collapse into the total without changing unrelated preferences',()=>{
  for(const field of ['input_tokens','cache_read_tokens','write_12h_tokens','audio_output_tokens']){
    const h=harness({preferences:['username',field,'amount']});
    assert.deepEqual([...h.run('visibleColumns()')],['username','total_tokens','amount']);
    assert.equal(h.headers.get('total_tokens').hidden,false);
    assert.equal(h.columns.has(field),false);
    assert.equal(h.headers.has(field),false);
  }
  const hidden=harness({preferences:['username','image_count']});
  assert.equal(hidden.headers.get('total_tokens').hidden,true);
});
test('token breakdown uses the deduplicated row, grouped and filtered counts without fetching details',async()=>{
  const usageRows=[
    {...row,total_tokens:100,input_tokens:0,output_tokens:10,cache_read_tokens:80,cache_write_tokens:30,
      write_short_tokens:12,write_1h_tokens:10,write_12h_tokens:8,image_input_tokens:20,image_cache_tokens:5,
      audio_input_tokens:0,audio_output_tokens:2,report_id:'snapshot',row_id:1},
    {...row,model_name:'second'},
  ];
  const h=harness({usageRows});
  await h.run('query()');
  const tokens=(parent,index=0)=>h.elements.get(parent).children[index].children.find(c=>c.dataset.column==='total_tokens');
  const fields=cell=>Object.fromEntries(cell.formula().filter(Array.isArray));
  assert.deepEqual([...h.columns.keys()].filter(k=>k.endsWith('_tokens')),['total_tokens']);
  assert.equal(tokens('rows').textContent,'100');
  assert.deepEqual(fields(tokens('rows')),{
    '总 Token（去重）':'100','输入（不含缓存）':'0','输出':'10','缓存读取':'80','缓存写入':'30',
    '普通写入':'12','1 小时写入':'10','12 小时写入':'8',
    '图片输入':'20','图片缓存读':'5','图片输出':'—','音频输入':'0','音频输出':'2',
  });
  assert.equal(tokens('rows',1).formula().includes('多模态明细'),false);
  assert.equal(tokens('rows',1).formula().includes('缓存写入明细'),false);
  assert.equal(tokens('totals').textContent,'1,000,100');
  assert.equal(fields(tokens('totals'))['图片缓存读'],'5');
  h.run("setModelMode('summary');renderDetails()");
  assert.deepEqual(fields(tokens('rows')),fields(tokens('totals')));
  assert.equal(fields(tokens('rows'))['缓存读取'],'200,070');
  h.select('model','model:second');h.run('renderDetails()');
  assert.equal(tokens('totals').textContent,'1,000,000');
  assert.equal(tokens('totals').formula().includes('多模态明细'),false);
  assert.equal(h.requests.length,1);
});
test('unknown cache counts propagate to table totals rather than pretending zero',()=>{
  const h=harness();h.run(`snapshot={rows:[${JSON.stringify({...row,cache_read_tokens:null,input_tokens:null,total_tokens:null})}],totals:{duration_seconds:60}};renderSummary(snapshot.rows);renderDetails()`);
  assert.equal(h.elements.get('cache_read_tokens').textContent,'—');
  assert.equal(h.elements.get('total_tokens').textContent,'—');
  assert.equal(h.elements.get('tpm').textContent,'—');
  const footer=h.elements.get('totals').children[0].children;
  const total=footer.find(c=>c.dataset.column==='total_tokens');
  assert.equal(total.textContent,'—');
  assert.equal(Object.fromEntries(total.formula().filter(Array.isArray))['缓存读取'],'—');
  assert.equal(footer.find(c=>c.dataset.column==='amount').textContent,'1,234.57');
});
test('log action is the last cell and safely filters user/model logs within the Beijing report period',()=>{
  const h=harness(),item={...row,username:'测试+name & "<user>#',model_name:'provider/gpt+test & <model>#'};
  h.run(`snapshot={start:'2026-09-01T00:00:00',end:'2026-09-30T23:59:59',rows:[${JSON.stringify(item)}]};renderDetails()`);
  const td=h.elements.get('rows').children[0].children.at(-1),link=td.children[0];
  assert.equal(td.dataset.column,'logs');assert.equal(link.tag,'a');assert.equal(link.textContent,'查看日志');
  assert.equal(link.target,'_blank');assert.equal(link.rel,'noopener noreferrer');
  const url=new URL(link.href,'https://same-site.test:24443');
  assert.ok(link.href.startsWith('/usage-logs/common?'));
  assert.equal(url.origin,'https://same-site.test:24443');
  assert.equal(url.pathname,'/usage-logs/common');
  assert.equal(url.searchParams.get('username'),item.username);assert.equal(url.searchParams.get('model'),item.model_name);
  assert.equal(url.searchParams.get('type'),'0');assert.equal(url.searchParams.get('page'),'1');
  assert.equal(Number(url.searchParams.get('startTime')),Date.UTC(2026,7,31,16));
  assert.equal(Number(url.searchParams.get('endTime')),Date.UTC(2026,8,30,15,59,59));
  for(const key of ['token','token_id','group','channel','scope_id','tier_name','start','end'])assert.equal(url.searchParams.has(key),false,key);
  assert.match(link.attrs['aria-label'],/新标签页/);
  assert.equal(h.elements.get('totals').children[0].children.at(-1).dataset.column,'logs');
  assert.equal(h.elements.get('totals').children[0].children.at(-1).children.length,0);
});
test('log action works per price/token row and user/model summary without inventing model filters',()=>{
  for(const detail of ['summary','token'])for(const model of ['model','summary']){
    const h=harness(),data=[row,{...row,input_price:4,model_name:'claude',token_id:2,token_name:'other-key'},{...row,user_id:9,username:'other-user'}];
    h.run(`detailMode='${detail}';modelMode='${model}';snapshot={start:'2026-09-01T00:00:00',end:'2026-09-30T23:59:59',rows:${JSON.stringify(data)}};tokenSnapshot=snapshot;renderDetails()`);
    const expected=h.run('selectedRows()');
    const actual=h.elements.get('rows').children;
    assert.equal(actual.length,expected.length);
    actual.forEach((tr,i)=>{
      const url=new URL(tr.children.at(-1).children[0].href,'https://fixture.invalid');
      assert.equal(url.searchParams.get('username'),expected[i].username);
      assert.equal(url.searchParams.get('model'),model==='summary'?null:expected[i].model_name);
      assert.equal(url.searchParams.has('token'),false);
      assert.equal(Number(url.searchParams.get('startTime')),Date.UTC(2026,7,31,16));
      assert.equal(Number(url.searchParams.get('endTime')),Date.UTC(2026,8,30,15,59,59));
    });
  }
});
test('fixed log action stays visible with saved column preferences and never opens an unfiltered site log',()=>{
  const h=harness({preferences:['amount']});
  h.run(`snapshot={rows:[${JSON.stringify(row)}]};renderDetails()`);
  assert.equal(h.run('visibleColumnCount()'),2);
  assert.notEqual(h.headers.get('logs').hidden,true);
  assert.notEqual(h.elements.get('rows').children[0].children.at(-1).hidden,true);
  for(const username of ['',null,'   ']){
    h.run(`snapshot.rows[0].username=${JSON.stringify(username)};renderDetails()`);
    const td=h.elements.get('rows').children[0].children.at(-1);
    assert.equal(td.textContent,'—');assert.equal(td.children.length,0);
  }
  h.run('snapshot.rows=[];renderDetails()');
  assert.equal(h.elements.get('rows').children[0].children[0].colSpan,2);
});
test('log time bounds follow successful queries, never unsubmitted inputs or a failed query',async()=>{
  const h=harness();await h.run('query()');
  const logParams=()=>new URL(h.elements.get('rows').children[0].children.at(-1).children[0].href,'https://fixture.invalid').searchParams;
  const original=logParams();
  h.elements.get('start').value='2026-10-02T01:02:03';h.elements.get('end').value='2026-10-09T04:05:06';
  h.run('renderDetails()');
  assert.equal(logParams().get('startTime'),original.get('startTime'));
  assert.equal(logParams().get('endTime'),original.get('endTime'));
  h.respond(()=>({ok:false,json:async()=>({error:'fixture failure'})}));
  await h.run('query()');
  assert.equal(logParams().get('startTime'),original.get('startTime'));
  assert.equal(logParams().get('endTime'),original.get('endTime'));
  h.respond(h.defaultResponse);await h.run('query()');
  assert.equal(Number(logParams().get('startTime')),Date.UTC(2026,9,1,17,2,3));
  assert.equal(Number(logParams().get('endTime')),Date.UTC(2026,9,8,20,5,6));
});
test('log time bounds preserve legacy dates, minute precision, and inclusive single-second intervals',()=>{
  const h=harness();
  for(const [start,end,first,last] of [
    ['2026-09-01','2026-09-30',Date.UTC(2026,7,31,16),Date.UTC(2026,8,30,15,59,59)],
    ['2026-09-01T00:01','2026-09-01 23:59',Date.UTC(2026,7,31,16,1),Date.UTC(2026,8,1,15,59)],
    ['2026-09-01T00:00:00','2026-09-01T00:00:00',Date.UTC(2026,7,31,16),Date.UTC(2026,7,31,16)],
  ]){
    h.run(`snapshot={start:${JSON.stringify(start)},end:${JSON.stringify(end)}}`);
    const url=new URL(h.run(`newApiLogsURL(${JSON.stringify(row)})`),'https://fixture.invalid');
    assert.equal(Number(url.searchParams.get('startTime')),first);
    assert.equal(Number(url.searchParams.get('endTime')),last);
  }
  for(const range of [{},{start:'bad',end:'2026-09-30'},{start:'2026-10-01',end:'2026-09-30'}]){
    h.run(`snapshot=${JSON.stringify(range)}`);
    assert.equal(h.run(`newApiLogsURL(${JSON.stringify(row)})`),null);
  }
});
test('CNY site: detail toggle covers amounts and totals in place without querying or mutating data',async()=>{
  const h=harness({rate:'7.2',preferences:['amount','total_tokens','group_ratio','amount_per_million','image_input_price','image_output_price','image_cache_price','write_1h_price'],
    usageRows:[{...row,image_input_price:2,image_output_price:10.123456,image_cache_price:0.0049,write_1h_price:null}]});
  const currency=h.context.window.CockpitReportCurrency;
  await h.run('query()');
  const count=h.requests.length,first=h.elements.get('rows').children[0];
  const read=column=>h.elements.get('rows').children[0].children.find(c=>c.dataset.column===column).textContent;
  const controls=h.context.document.querySelectorAll('[data-detail-currency]');
  assert.equal(currency.currency,'CNY');
  assert.ok(!first.children.some(c=>c.dataset.column?.endsWith('_price')));
  assert.equal(read('amount'),'8,888.89');assert.equal(read('amount_per_million'),'8,888.89');
  assert.equal(read('group_ratio'),'3.456789');assert.equal(read('total_tokens'),'1,000,000');
  assert.match(h.elements.get('usage-exchange-rate').textContent,/1 USD = 7.2 RMB/);
  const before=h.run('JSON.stringify(snapshot.rows)');
  for(let i=0;i<4;i++){
    await controls.find(b=>b.dataset.detailCurrency==='USD').fire('click');
    assert.equal(read('amount_per_million'),'1,234.57');assert.equal(read('amount'),'1,234.57');
    assert.match(h.elements.get('usage-price-unit').textContent,/USD/);
    await controls.find(b=>b.dataset.detailCurrency==='CNY').fire('click');
    assert.equal(read('amount_per_million'),'8,888.89');assert.equal(read('amount'),'8,888.89');
  }
  assert.equal(h.requests.length,count);
  assert.equal(h.elements.get('rows').children[0],first);
  assert.equal(h.run('JSON.stringify(snapshot.rows)'),before);
  assert.equal(h.elements.get('totals').children[0].children.find(c=>c.dataset.column==='amount').textContent,'8,888.89');
});
function switchButton(h,area,unit){
  return h.context.document.querySelectorAll('[data-'+area+'-currency]').find(b=>b.dataset[area+'Currency']===unit);
}
test('site and historical conversion agree on decimal ties, then keep their own rates',()=>{
  const h=harness({rate:'7.3'}),view=h.context.window.CockpitReportCurrency;
  for(const value of ['0.35',.35,'35e-2']){
    assert.equal(view.format(value),'¥ 2.56');
    assert.equal(view.formatAtRate(value,'7.3'),'¥ 2.56');
    assert.equal(view.convert(value),2.555);
  }
  assert.equal(view.format('-0.35'),'¥ -2.56');
  assert.equal(view.format('0.3499999999999999999'),'¥ 2.55');
  view.configure({default_currency:'CNY',usd_cny_rate:'6.8'});
  assert.equal(view.format('0.35'),'¥ 2.38');
  assert.equal(view.formatAtRate('0.35','7.3'),'¥ 2.56');
  view.configure({default_currency:'CNY',usd_cny_rate:null});
  assert.equal(view.format('0.35'),'$ 0.35');
  assert.equal(view.formatAtRate('0.35','7.3'),'¥ 2.56');
  assert.equal(view.formatAtRate('0.35','0'),'—');
});
test('invalid exchange rate leaves all three areas in USD, disables CNY and the RMB-only export',async()=>{
  const h=harness({rate:null});await h.run('query()');
  for(const area of ['summary','ranking','detail']){
    assert.equal(switchButton(h,area,'CNY').disabled,true);
    assert.equal(switchButton(h,area,'USD').attrs['aria-pressed'],'true');
  }
  assert.equal(h.elements.get('amount').textContent,'$ 1,234.57');
  assert.equal(h.elements.get('export').disabled,true);
  assert.match(h.elements.get('usage-exchange-rate').textContent,/汇率不可用/);
});
test('USD site: summary, model, user and detail switches are independent and temporary',async()=>{
  const h=harness({site:'USD',rate:'7.2'});await h.run('query()');
  const requests=h.requests.length;
  const card=()=>h.elements.get('amount').textContent;
  const bar=()=>h.elements.get('chart').children[0].children.at(-1).textContent;
  const detail=()=>h.elements.get('rows').children[0].children.find(c=>c.dataset.column==='amount').textContent;
  assert.equal(card(),'$ 1,234.57');assert.equal(bar(),'$ 1,234.57');assert.equal(detail(),'1,234.57');
  await switchButton(h,'summary','CNY').fire('click');
  assert.equal(card(),'¥ 8,888.89');assert.equal(bar(),'$ 1,234.57');
  await switchButton(h,'ranking','CNY').fire('click');
  assert.equal(bar(),'¥ 8,888.89');assert.equal(detail(),'1,234.57');
  await h.elements.get('tab-amount').fire('click');
  assert.equal(bar(),'$ 1,234.57');
  await switchButton(h,'detail','CNY').fire('click');
  assert.equal(detail(),'8,888.89');assert.equal(bar(),'$ 1,234.57');
  await h.elements.get('tab-token').fire('click');
  assert.equal(h.elements.get('ranking-currency').hidden,true);
  assert.equal(bar(),'1,000,000 Token');
  await h.elements.get('tab-model').fire('click');
  assert.equal(h.elements.get('ranking-currency').hidden,false);
  assert.equal(bar(),'¥ 8,888.89');
  assert.equal(h.requests.length,requests);assert.equal(h.storage.size,0);
});
test('historical prices never borrow a current tier, and filtering removes unrelated warnings',async()=>{
  const missing={...row,model_name:'old',pricing_mode:'expression',has_pricing_buckets:true,price_tier_count:2,
    input_price:null,output_price:null,cache_price:null,write_price:null};
  const h=harness({rate:'7',usageRows:[missing,{...row,model_name:'known',has_pricing_buckets:true}]});
  await h.run('query()');
  const el=id=>h.elements.get(id);
  assert.match(el('status').textContent,/历史价格/);
  const price=()=>h.run('selectedRows()[0].input_price');
  assert.equal(price(),null);
  await switchButton(h,'detail','USD').fire('click');
  assert.equal(price(),null);
  assert.equal(el('rows').children[0].children.find(c=>c.dataset.column==='amount').textContent,'1,234.57');
  h.select('model','model:known');
  await el('model-options').querySelectorAll('input:checked')[0].fire('change');
  assert.equal(el('rows').children.length,1);
  assert.equal(price(),2);
  assert.doesNotMatch(el('status').textContent,/历史价格|未配置/);
  assert.equal(h.requests.length,1);
});
test('same name does not pool different owners; anonymous and free consumption still render',async()=>{
  const h=harness({usageRows:[
    {...row,amount:2},{...row,model_name:'z',amount:3},
    {...row,user_id:2,amount:1},{...row,user_id:3,username:null,model_name:null,amount:0},
  ]});
  await h.run('query()');
  const lines=()=>h.elements.get('chart').children.map(el=>[el.children[0].textContent,el.children[2].dataset.usd]);
  assert.ok(lines().some(([label])=>label.endsWith('未知模型')));
  await h.context.document.querySelectorAll('[data-ranking]').find(b=>b.dataset.ranking==='user_amount').fire('click');
  assert.deepEqual(lines(),[['1. tester（ID 1）','5'],['2. tester（ID 2）','1'],['3. 未知用户（ID 3）','0']]);
  assert.equal(h.elements.get('counts').textContent,'3 / 3');
});

test('last successful report owns cards, rows, logs and both RMB download ranges, even after a slow request',async()=>{
  const h=harness(),el=id=>h.elements.get(id);
  await h.run('query()');
  let release;
  h.respond(url=>{
    const response=h.defaultResponse(url);
    const p=new URL(url,'https://fixture.invalid').searchParams;
    if(!url.includes('/usage?'))return response;
    if(p.get('start').startsWith('2026-10'))return new Promise(resolve=>{release=()=>resolve(response);});
    return {ok:true,json:async()=>({...await response.json(),rows:[{...row,amount:555}]})};
  });
  el('start').value='2026-10-01T00:00:00';el('end').value='2026-10-31T23:59:59';
  const slow=h.run('query()');
  el('start').value='2026-11-01T00:00:00';el('end').value='2026-11-30T23:59:59';
  await h.run('query()');release();await slow;
  h.select('user','1');h.select('model','model:gpt');h.run('renderDetailView()');
  h.respond(()=>({ok:false,json:async()=>({error:'offline'})}));
  el('start').value='2026-12-01T00:00:00';el('end').value='2026-12-06T23:59:59';
  await h.run('query()');
  assert.match(el('status').textContent,/仍显示 2026-11/);
  assert.equal(el('amount').textContent,'¥ 555');
  const cells=el('rows').children[0].children;
  assert.equal(cells.find(c=>c.dataset.column==='amount').textContent,'555');
  assert.equal(new URL(cells.at(-1).children[0].href,'https://fixture.invalid').searchParams.get('startTime'),String(Date.parse('2026-11-01T00:00:00+08:00')));
  for(const id of ['export','export-filtered']){
    await el(id).fire('click');
    const params=new URL(h.context.exportURL,'https://fixture.invalid').searchParams;
    assert.equal(params.get('start'),'2026-11-01T00:00:00');assert.equal(params.get('end'),'2026-11-30T23:59:59');
    assert.equal(params.get('export_scope'),id==='export'?'ledger':'filtered');
    assert.deepEqual(params.getAll('user_id'),id==='export'?[]:['1']);
    assert.deepEqual(params.getAll('model'),id==='export'?[]:['gpt']);
    assert.equal(params.has('currency'),false);
  }
});

test('a failed dependent query cannot publish a new month; clearing the last filter loads split data once',async()=>{
  const h=harness(),el=id=>h.elements.get(id);
  await h.run('query()');
  await h.open('group');h.select('group','default');await h.run('refreshSelection()');
  const split=h.context.document.querySelectorAll('[data-detail-mode]').find(b=>b.dataset.detailMode==='token');
  await split.fire('click');assert.equal(h.requests.filter(url=>url.includes('/by-token?')).length,0);
  h.respond(url=>url.includes('/by-selection?')?{ok:false,json:async()=>({error:'超时'})}:h.defaultResponse(url));
  el('start').value='2026-10-01T00:00:00';el('end').value='2026-10-31T23:59:59';
  await h.run('query()');
  assert.match(el('status').textContent,/超时.*仍显示 2026-09/);
  await el('export-filtered').fire('click');
  const p=new URL(h.context.exportURL,'https://fixture.invalid').searchParams;
  assert.equal(p.get('by_token'),'1');assert.equal(p.get('group'),'default');assert.match(p.get('start'),/^2026-09/);
  await h.open('token');h.select('token','1');await h.run('refreshSelection()');
  assert.equal(el('token-options').querySelectorAll('input:checked').length,0,'failed new filter is rolled back');
  const all=el('group-options').children.find(n=>n.tag==='button');
  await all.fire('click');await new Promise(resolve=>setImmediate(resolve));
  assert.equal(h.requests.filter(url=>url.includes('/by-token?')).length,1);
  assert.equal(el('rows').children[0].children.find(c=>c.className==='token-name').textContent,'key');
  await el('export-filtered').fire('click');
  assert.equal(new URL(h.context.exportURL,'https://fixture.invalid').searchParams.has('group'),false);
});

test('an export interrupted by ledger change or another session never uses a new ledger with old rows',async()=>{
  const h=harness();await h.run('query()');
  let next;
  h.context.window.CockpitAuth={ensure:()=>new Promise(resolve=>{next=resolve;})};
  const pending=h.elements.get('export-filtered').fire('click');
  h.context.Scope.epoch++;h.context.Scope.current={id:33};next();await pending;
  assert.equal(h.context.exportURL,undefined);
});
test('a 7.3 exchange-rate half-cent across many charges rounds once in cards, details and rankings',async()=>{
  const usageRows=Array.from({length:16},(_,i)=>({...row,tier_name:String(i),amount:'0.021875'}));
  const h=harness({site:'CNY',rate:'7.3',usageRows});
  await h.run('query()');
  const amount=id=>h.elements.get(id).children[0].children.find(c=>c.dataset.column==='amount').textContent;
  assert.equal(h.elements.get('amount').textContent,'¥ 2.56'); // 0.35 × 7.3
  assert.equal(amount('totals'),'2.56');
  assert.equal(h.elements.get('chart').children[0].children[2].textContent,'¥ 2.56');
  await h.context.document.querySelectorAll('[data-ranking]').find(b=>b.dataset.ranking==='user_amount').fire('click');
  assert.equal(h.elements.get('chart').children[0].children[2].textContent,'¥ 2.56');
  await h.context.document.querySelectorAll('[data-model-mode]').find(b=>b.dataset.modelMode==='summary').fire('click');
  assert.equal(amount('rows'),'2.56');
  await switchButton(h,'detail','USD').fire('click');
  assert.equal(amount('rows'),'0.35');assert.equal(amount('totals'),'0.35');
});
test('same-named owners and model filters intersect in both rows and footer without changing the ledger',async()=>{
  const h=harness({site:'USD',usageRows:[
    {...row,user_id:1,model_name:'main',amount:'50'},
    {...row,user_id:2,model_name:'main',amount:'3'},
    {...row,user_id:2,model_name:'second',amount:'70'},
    {...row,user_id:1,model_name:'second',amount:'1000'}
  ]});
  await h.run('query()');
  const el=id=>h.elements.get(id);
  const total=()=>el('totals').children[0].children.find(c=>c.dataset.column==='amount').textContent;
  assert.equal(el('amount').textContent,'$ 1,123');
  h.select('user','2');
  await el('user-options').querySelectorAll('input:checked')[0].fire('change');
  assert.equal(total(),'73');
  h.select('model','model:main');
  await el('model-options').querySelectorAll('input:checked')[0].fire('change');
  assert.equal(el('rows').children.length,1);
  const match=el('rows').children[0].children;
  assert.equal(match.find(c=>c.dataset.column==='amount').textContent,'3');
  assert.equal(match.find(c=>c.dataset.column==='model_name').textContent,'main');
  assert.equal(total(),'3');assert.equal(el('amount').textContent,'$ 1,123');
  assert.equal(h.requests.length,1);
});
