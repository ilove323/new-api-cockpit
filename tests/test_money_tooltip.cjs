const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function formulaLines(row,{rate='1',currency='CNY'}={}) {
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
  const lines=formulaLines({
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
  assert(lines.includes('档位：low · 2 次请求'));
  assert(lines.includes('(20 × 2 + 3 × 10 + 47 × 0.2 + 0) × 3.4 ÷ 1,000,000'));
  assert(lines.includes('实际消费金额：¥ 0.00027'));
  assert(lines.includes('试算合计：¥ 0.00026996'));
  assert(lines.includes('差额（实际 − 试算）：¥ 0.00000004'));
});
test('unsupported snapshots keep the charge but cannot show a speculative formula',()=>{
  for(const cost_formula of [{mode:'future'},{mode:'historical',buckets:[]},null]){
    const lines=formulaLines({username:null,model_name:null,amount:'0.01',cost_formula},{rate:'7.2'});
    assert(lines.some(line=>line.includes('¥ 0.072')));
    assert(!lines.some(line=>line.includes('×')));
    assert(!lines.join('').includes('null'));
  }
});
test('tooltip keeps sub-minimum charges at source precision in either currency',()=>{
  const row={username:'tester',model_name:'gpt',amount:'0.000002',cost_formula:{mode:'unknown'}};
  assert(formulaLines(row,{currency:'USD',rate:'7.3'}).includes('实际消费金额：$ 0.000002'));
  assert(formulaLines(row,{currency:'CNY',rate:'7.3'}).includes('实际消费金额：¥ 0.0000146'));
});
test('bad log metadata explains retained charges without a guessed calculation',()=>{
  const lines=formulaLines({username:'fixture',model_name:'gpt',amount:'1.234567',cost_formula:{mode:'unknown',calculated:null}});
  assert(lines.some(line=>line.includes('¥ 1.234567')));
  assert(lines.some(line=>line.includes('无法确认')));
  assert(!lines.some(line=>line.includes('×')));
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
  assert.equal(calls,1);assert.deepEqual(Array.from(a),Array.from(b));
  assert(a.some(line=>line.includes('1.234567')));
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
  const rmb=formulaLines(row,{rate:'7.2'}),usd=formulaLines(row,{rate:'7.2',currency:'USD'});
  assert(rmb.includes('实际消费金额：¥ 0.00288'));
  assert(usd.includes('实际消费金额：$ 0.0004'));
  assert(rmb.some(line=>line.includes('100 × 14.4')));
  assert(usd.some(line=>line.includes('100 × 2')));
  assert(rmb.some(line=>line.includes('× 2 ÷ 1,000,000')));
  assert(rmb.some(line=>line.includes('RMB / 百万 Token')));
  assert.equal(JSON.stringify(row),before);
});
test('switching currency reuses the same lazy raw detail instead of fetching or converting twice',async()=>{
  const h=tooltipHarness();let calls=0;
  h.context.window.CockpitReportCurrency.configure({default_currency:'CNY',usd_cny_rate:'7.2'});
  h.context.Scope.request=async()=>{calls++;return {ok:true,json:async()=>({rows:[{row_id:0,ttl_ms:5000,detail:{cost_formula:{mode:'unknown'}}}]})};};
  h.context.row={report_id:'same-snapshot',row_id:0,username:'fixture',model_name:'model',amount:'1.25'};
  const rmb=await h.run('lazyRowMoneyFormula(row)');assert(rmb.some(line=>line.includes('¥ 9')));
  h.context.window.CockpitReportCurrency.select('USD');
  const usd=await h.run('lazyRowMoneyFormula(row)');assert(usd.some(line=>line.includes('$ 1.25')));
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
