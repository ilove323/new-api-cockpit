const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function billFor(row,{rate='1',currency='CNY'}={}) {
  const context = {
    document: {
      createElement: () => ({addEventListener() {}}),
      body: {append() {}},
      addEventListener() {},
    },
    window: {addEventListener() {}},
  };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../src/new_api_cockpit/static/report-currency.js'),'utf8'),context);
  context.window.CockpitReportCurrency.configure({usd_cny_rate:rate});
  context.window.CockpitReportCurrency.select(currency);
  vm.runInContext(
    fs.readFileSync(path.join(__dirname, '../src/new_api_cockpit/static/money-tooltip.js'), 'utf8'),
    context,
  );
  return context.rowMoneyFormula(row);
}

test('one observed tariff and multiplier show the logged charge and rounding difference',()=>{
  const bill=billFor({
    username:'tester',model_name:'gpt',tier_name:'low',request_count:2,
    total_tokens:70,input_tokens:20,output_tokens:3,cache_read_tokens:47,cache_write_tokens:0,
    amount:'0.00027',cost_formula:{
      mode:'historical',matched_tier:true,
      prices:{input_price:'2',output_price:'10',cache_price:'0.2',write_price:null},
      buckets:[{ratio:'3.4',request_count:2,actual:'0.00027',calculated:'0.00026996',
        terms:[{tokens:20,price:'2'},{tokens:3,price:'10'},{tokens:47,price:'0.2'},{tokens:0,price:null}]}],
      calculated:'0.00026996',difference:'0.00000004',
    }
  });
  assert.equal(bill.meta,'2 次请求 · 70 Token');
  assert.deepEqual(Array.from(bill.facts,p=>Array.from(p)),[['档位','low'],['分组倍率','3.4×']]);
  assert.deepEqual(Array.from(bill.items,p=>Array.from(p)),[['输入','20','2'],['输出','3','10'],['缓存读','47','0.2']]);
  assert.equal(bill.formulas[0].formula,'(输入 20 × 2 + 输出 3 × 10 + 缓存读 47 × 0.2) × 3.4 ÷ 1,000,000');
  assert.equal(bill.actual,'¥ 0.00027');
  assert.equal(bill.trial,'¥ 0.00026996');
  assert.equal(bill.difference,'¥ 0.00000004');
});
test('unsupported snapshots keep the charge but cannot show a speculative formula',()=>{
  for(const cost_formula of [{mode:'future'},{mode:'historical',buckets:[]},null]){
    const bill=billFor({username:null,model_name:null,amount:'0.01',cost_formula},{rate:'7.2'});
    assert.equal(bill.actual,'¥ 0.072');
    assert.equal(bill.formulas.length,0);
    assert.equal(bill.items.length,0);
  }
});
test('multiple buckets group only equal prices, keeping per-bucket calculations and unused rates separate',()=>{
  const bill=billFor({amount:'3.1',request_count:3,input_tokens:200,total_tokens:900,rule_multiplier:'1.2',
    price_condition:'len <= 272000',cost_formula:{
      mode:'historical',prices:{input_price:'8',write_price:'10',audio_input_price:'8'},
      buckets:[1,2,3].map(ratio=>({ratio,request_count:1,actual:'1',calculated:'1',
        terms:[{label:'计价输入',tokens:80,price:'8'},{label:'普通缓存写入',tokens:0,price:'10'},
          {label:'输出',tokens:4,price:ratio===1?'20':'40'}]})),
      calculated:'3',difference:'0.1',
    }});
  assert.deepEqual(Array.from(bill.items,v=>Array.from(v)),[['输入','240','8'],['输出','4','20'],['输出','8','40']]);
  assert.deepEqual(Array.from(bill.otherPrices,v=>Array.from(v)),[['普通缓存写入','10'],['音频输入','8']]);
  assert.equal(bill.formulas.length,3);
  assert.match(bill.formulas[1].formula,/× 2 × 1\.2 ÷ 1,000,000/);
  assert.match(bill.formulas[1].subtotal,/实扣 ¥ 1/);
  assert.equal(bill.rules[0][1],'len <= 272000');
  assert.equal(bill.actual,'¥ 3.1');
});
test('fixed and task bills keep their own units and never acquire a token conversion',()=>{
  const cost_formula={mode:'historical',prices:{},buckets:[{ratio:1,terms:[],actual:'2',calculated:'2'}],calculated:'2'};
  const common={amount:2,request_count:1,cost_formula};
  const image=billFor({...common,billing_method:'expression',billing_unit:'image',image_count:4,fixed_price:'0.5'},{rate:'7'});
  assert.equal(image.unit,'RMB / 张');
  assert.deepEqual(Array.from(image.items[0]),['计费图片','4','3.5']);
  assert.equal(Object.fromEntries(image.rules)['计费方式'],'表达式计费 · 按张');
  assert.equal(Object.fromEntries(image.rules)['计费图片数'],undefined);
  assert.equal(image.formulas.length,0);
  const task=billFor({...common,billing_unit:'task',task_plugin:'demo',image_count:3,historical_tier:'base',
    task_counts:{seconds:10},task_rates:{seconds:'0.2'}},{currency:'USD'});
  assert.deepEqual(Object.fromEntries(task.rules),{'计费方式':'任务','计费图片数':'3','任务插件':'demo','日志档位':'base'});
  assert.equal(task.unit,'USD');
  assert.deepEqual(Array.from(task.items[0]),['seconds','10','0.2']);
  assert.equal(task.formulas.length,0);
});
test('tooltip keeps sub-minimum charges at source precision in either currency',()=>{
  const row={username:'tester',model_name:'gpt',amount:'0.000002',cost_formula:{mode:'unknown'}};
  assert.equal(billFor(row,{currency:'USD',rate:'7.3'}).actual,'$ 0.000002');
  assert.equal(billFor(row,{currency:'CNY',rate:'7.3'}).actual,'¥ 0.0000146');
});
test('bad log metadata explains retained charges without a guessed calculation',()=>{
  const bill=billFor({username:'fixture',model_name:'gpt',amount:'1.234567',cost_formula:{mode:'unknown',calculated:null}});
  assert.equal(bill.actual,'¥ 1.234567');
  assert.match(bill.notice,/无法确认/);
  assert.equal(bill.formulas.length,0);
});
function tooltipHarness(){
  const events={};
  function element(){return {children:[],style:{},classList:{add(){}},attrs:{},addEventListener(){},setAttribute(k,v){this.attrs[k]=v;},removeAttribute(k){delete this.attrs[k];},replaceChildren(...c){this.children=c;},contains(){return false;},getBoundingClientRect(){return {top:100,bottom:150,right:200,left:0,width:200,height:100};}};}
  const context={innerWidth:800,innerHeight:800,clearTimeout,setTimeout,document:{createElement:element,body:{append(){}},addEventListener(name,fn){events[name]=fn;}},window:{addEventListener(){}},Scope:{request(){throw new Error('unexpected request');}}};
  vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,'../src/new_api_cockpit/static/report-currency.js'),'utf8'),context);context.window.CockpitReportCurrency.configure({usd_cny_rate:'1'});vm.runInContext(fs.readFileSync(path.join(__dirname,'../src/new_api_cockpit/static/money-tooltip.js'),'utf8'),context);
  return {context,anchor:element(),run:code=>vm.runInContext(code,context)};
}
test('lazy hover fetches the existing snapshot exactly once without recomputation',async()=>{
  const h=tooltipHarness();let calls=0;
  h.context.Scope.request=async(path,options)=>{calls++;assert.equal(path,'/cockpit/api/statistics/usage/details');assert.deepEqual(JSON.parse(options.body),{report_id:'frozen-id',row_ids:[7]});return {ok:true,json:async()=>({rows:[{row_id:7,detail:{cost_formula:{mode:'unknown'}}}]})};};
  h.context.row={report_id:'frozen-id',row_id:7,username:'alice',model_name:'gpt',amount:'1.234567'};
  const [a,b]=await Promise.all([h.run('lazyRowMoneyFormula(row)'),h.run('lazyRowMoneyFormula(row)')]);
  assert.equal(calls,1);assert.deepEqual(a,b);
  assert.equal(a.actual,'$ 1.234567');
});
test('late tooltip content cannot reappear after closing or switching the anchor',async()=>{
  const h=tooltipHarness();let resolve;
  h.context.anchor=h.anchor;h.context.pending=new Promise(r=>{resolve=r;});
  h.run('showMoneyTooltip(anchor,()=>pending)');
  assert.equal(h.run('moneyTip.hidden'),false);
  h.run('hideMoneyTooltip()');resolve(['obsolete']);await Promise.resolve();await Promise.resolve();
  assert.equal(h.run('moneyTip.hidden'),true);
  h.context.anchor2={...h.anchor,attrs:{}};let older;h.context.pending2=new Promise(r=>{older=r;});
  h.run('showMoneyTooltip(anchor,()=>pending2);showMoneyTooltip(anchor2,()=>["new content"])');
  older(['old content']);await Promise.resolve();await Promise.resolve();
  assert.equal(h.run('moneyTip.children[0].textContent'),'new content');
});

test('historical formulas convert prices and money but not Token counts or the group multiplier',()=>{
  const row={username:'tester',model_name:'gpt',amount:'0.0004',request_count:1,total_tokens:100,input_tokens:100,
    output_tokens:0,cache_read_tokens:0,cache_write_tokens:0,cost_formula:{
      mode:'historical',prices:{input_price:'2',output_price:'10',cache_price:'0.1',write_price:null},
      buckets:[{ratio:'2',request_count:1,terms:[{label:'输入',tokens:100,price:'2'}],calculated:'0.0004',actual:'0.0004'}],
      calculated:'0.0004',difference:'0'}};
  const before=JSON.stringify(row);
  const rmb=billFor(row,{rate:'7.2'}),usd=billFor(row,{rate:'7.2',currency:'USD'});
  assert.equal(rmb.actual,'¥ 0.00288');
  assert.equal(usd.actual,'$ 0.0004');
  assert.match(rmb.formulas[0].formula,/100 × 14\.4/);
  assert.match(usd.formulas[0].formula,/100 × 2/);
  assert.match(rmb.formulas[0].formula,/× 2 ÷ 1,000,000/);
  assert.equal(rmb.unit,'RMB / 百万 Token');
  assert.equal(JSON.stringify(row),before);
});
test('switching currency reuses the same lazy raw detail instead of fetching or converting twice',async()=>{
  const h=tooltipHarness();let calls=0;
  h.context.window.CockpitReportCurrency.configure({default_currency:'CNY',usd_cny_rate:'7.2'});
  h.context.Scope.request=async()=>{calls++;return {ok:true,json:async()=>({rows:[{row_id:0,ttl_ms:5000,detail:{cost_formula:{mode:'unknown'}}}]})};};
  h.context.row={report_id:'same-snapshot',row_id:0,username:'fixture',model_name:'model',amount:'1.25'};
  const rmb=await h.run('lazyRowMoneyFormula(row)');assert.equal(rmb.actual,'¥ 9');
  h.context.window.CockpitReportCurrency.select('USD');
  const usd=await h.run('lazyRowMoneyFormula(row)');assert.equal(usd.actual,'$ 1.25');
  assert.equal(calls,1);assert.equal(h.context.row.amount,'1.25');
});
test('tooltip cache respects server lifetime, failed reads, row identity and ledger changes',async()=>{
  const h=tooltipHarness();let now=10,calls=0;
  h.context.Date={now:()=>now};
  h.context.row={report_id:'frozen',row_id:7,username:'alice',model_name:'gpt',amount:2};
  h.context.Scope.epoch=1;
  h.context.Scope.request=async()=>{
    calls++;
    if(calls===3)return {ok:false,json:async()=>({error:'已过期'})};
    return {ok:true,json:async()=>({rows:[{row_id:calls===1?8:7,ttl_ms:100,detail:{cost_formula:{mode:'unknown'}}}]})};
  };
  const read=()=>h.run('lazyRowMoneyFormula(row)');
  await assert.rejects(read(),/不匹配/);
  await read();now=109;await read();assert.equal(calls,2);
  now=110;await assert.rejects(read(),/已过期/);
  await read();await read();assert.equal(calls,4);
  h.context.Scope.epoch=2;await read();assert.equal(calls,5);
});
