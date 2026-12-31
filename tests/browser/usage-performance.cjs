/* Local-only end-to-end: same HTML, JS and CSS as production. The clock starts
 * after JSON decoding; timing includes reflow but not the network or database.
 * Use COCKPIT_USAGE_RUNS=30 for a p95 comparison on a quiet machine.
 */
'use strict';
const assert=require('node:assert/strict');
const path=require('node:path');
const {execFileSync}=require('node:child_process');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../..');
const fixture=JSON.parse(execFileSync(process.env.COCKPIT_PYTHON||path.join(root,'.venv/bin/python'),['-c',`
import json
from flask import g,render_template
from new_api_cockpit.app import app
from new_api_cockpit.statistics_assets import asset_url
with app.test_request_context('/cockpit/statistics/'):
    g.current_user=dict(id=1,username='admin',role=100,session_id='local-fixture',expires_at=4102444800)
    html=render_template('index.html',site_name='测试站点',start='2026-10-01T00:00:00',end='2026-10-01T23:59:59')
    assets={asset_url(ext):app.test_client().get(asset_url(ext)).get_data(as_text=True) for ext in ("css","js")}
    print(json.dumps(dict(html=html,assets=assets)))
`],{cwd:root,env:{...process.env,PYTHONPATH:path.join(root,'src')},encoding:'utf8'}));
const data=Array.from({length:2400},(_,i)=>({
  user_id:1+Math.floor(i/125),username:'员工'+(1+Math.floor(i/125)),display_name:'研发',model_name:'model-'+(i%125),
  request_count:1,total_tokens:100,input_tokens:60,output_tokens:10,cache_read_tokens:20,cache_write_tokens:10,
  write_short_tokens:7,write_1h_tokens:2,write_12h_tokens:1,image_input_tokens:15,audio_output_tokens:3,
  amount:'1',input_price:'0.25',output_price:'0.5',cache_price:'0.1',write_price:null,tier_name:'-',group_ratio:'1',
  write_12h_price:'20',audio_input_price:'8',billing_method:'expression',billing_unit:'token',pricing_status:'已拆分',
  report_id:'00000000-0000-4000-8000-000000000001',row_id:i
}));
function stats(values){
  values.sort((a,b)=>a-b);
  return {median:+values[Math.floor(values.length/2)].toFixed(1),p95:+values[Math.ceil(values.length*0.95)-1].toFixed(1)};
}
async function run(browser){
  const page=await browser.newPage({viewport:{width:1440,height:1024}});
  const errors=[],requests=[],details=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(7000);
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),p=url.pathname;
    if(url.origin!=='http://usage.test'){errors.push('non-local URL');return route.abort();}
    if(p==='/cockpit/statistics/')return route.fulfill({contentType:'text/html',body:fixture.html});
    const asset=fixture.assets[p+url.search];
    if(asset)return route.fulfill({contentType:p.endsWith('.js')?'text/javascript':'text/css',body:asset});
    if(!p.startsWith('/cockpit/api/'))return route.fulfill({status:204});
    requests.push(url);
    if(p.endsWith('/scopes'))return route.fulfill({json:{rows:[{id:1,kind:'all',tag_value:''}]}});
    if(p.endsWith('/balance/status'))return route.fulfill({json:{configured:false}});
    if(p.endsWith('/usage/details')){
      const body=req.postDataJSON();details.push(body.row_ids);
      return route.fulfill({json:{rows:body.row_ids.map(row_id=>({row_id,ttl_ms:899000,detail:{cost_formula:{
        mode:'historical',prices:{write_12h_price:'20',audio_input_price:'8'},
        buckets:[{ratio:1,request_count:1,terms:[{label:'12小时缓存写入',tokens:1,price:'20'}]}],
      }}}))}});
    }
    if(p.endsWith('/export'))return route.fulfill({headers:{'Content-Disposition':'attachment; filename="fixture.xlsx"'},contentType:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',body:'fixture'});
    if(p.includes('/usage'))return route.fulfill({json:{start:url.searchParams.get('start'),end:url.searchParams.get('end'),
      rows:p.endsWith('/usage')?data:[],totals:{duration_seconds:86400},updated_at:'2026-10-01T23:59:59+08:00',
      currency_display:{default_currency:'USD',usd_cny_rate:'7',rate_source:'USDExchangeRate'}}});
    errors.push('unexpected '+p);return route.abort();
  });
  await page.goto('http://usage.test/cockpit/statistics/');
  await page.waitForFunction(()=>!document.querySelector('#export').disabled);
  const runs=Number(process.env.COCKPIT_USAGE_RUNS||3);
  const cdp=await page.context().newCDPSession(page);
  async function retained(){
    await cdp.send('HeapProfiler.collectGarbage');
    const {usedSize}=await cdp.send('Runtime.getHeapUsage');
    return Math.round(usedSize/1024);
  }
  const before=requests.length,initialKiB=await retained();
  const timings=await page.evaluate(async runs=>{
    const render=[],toggle=[],query=document.querySelector('#query'),table=document.querySelector('#usage-table');
    let start;
    const fetch=window.fetch;
    window.fetch=async (...args)=>{
      const result=await fetch(...args);
      const path=new URL(args[0],location.href).pathname;
      if(path.endsWith('/usage')){
        const decode=result.json.bind(result);
        result.json=async()=>{const body=await decode();start=performance.now();return body;};
      }
      return result;
    };
    for(let i=0;i<runs+2;i++){
      const done=new Promise(resolve=>{
        const watcher=new MutationObserver(()=>{
          if(query.getAttribute('aria-busy')!=='false')return;
          watcher.disconnect();void document.body.offsetHeight;
          resolve(performance.now()-start);
        });
        watcher.observe(query,{attributes:true,attributeFilter:['aria-busy']});
      });
      document.querySelector('#submit').click();
      const duration=await done;
      const button=document.querySelector('[data-detail-currency][aria-pressed="false"]');
      const old=table.querySelector('tbody [data-column="amount"]').textContent;
      const now=performance.now();button.click();void table.offsetHeight;
      const change=performance.now()-now;
      if(old===table.querySelector('tbody [data-column="amount"]').textContent)throw Error('currency did not change');
      if(i>=2){render.push(duration);toggle.push(change);}
      await new Promise(resolve=>requestAnimationFrame(resolve));
    }
    return {render,toggle,cells:table.querySelectorAll('td').length};
  },runs);
  const filter=await page.evaluate(count=>{
    const checkbox=document.querySelector('#user-options input[value="2"]');
    const totals=()=>document.querySelector('#totals [data-column=request_count]').innerText;
    const times=[];
    for(let i=0;i<count;i++){
      const start=performance.now();checkbox.click();
      if(totals()!=='125')throw Error('unexpected filter total');
      times.push(performance.now()-start);
      checkbox.click();
      if(totals()!=='2,400')throw Error('unexpected full total');
    }
    return times;
  },runs);
  const metrics={runs,rows:data.length,heap_kiB:[initialKiB,await retained()],filter_ms:stats(filter),render_ms:stats(timings.render),toggle_ms:stats(timings.toggle),cells:timings.cells};
  await cdp.detach();
  console.log(JSON.stringify(metrics));
  assert.equal(requests.length-before,runs+2,'report only; idle pickers and switch actions must not fetch');
  assert.ok(timings.cells<2200,'only the visible page should have cells');
  assert.equal(await page.locator('#rows tr').count(),100);
  assert.match(await page.locator('#usage-page').innerText(),/2,400/);
  await page.locator('[data-detail-currency="USD"]').click();
  assert.equal(await page.locator('#totals [data-column=amount]').innerText(),'2,400');
  const beforePage=requests.length;
  await page.locator('#usage-next').focus();await page.keyboard.press('Enter');
  assert.equal(await page.locator('#rows .username').first().getAttribute('rowspan'),'25');
  assert.equal(await page.locator('#rows [data-column=model_name]').first().innerText(),'model-100');
  assert.equal(await page.locator('#usage-next:focus').count(),1);
  assert.equal(await page.locator('#totals [data-column=amount]').innerText(),'2,400');
  await page.keyboard.press('End');
  assert.equal(await page.locator('#usage-prev:focus').count(),1);
  assert.equal(await page.locator('#rows [data-column=model_name]').first().innerText(),'model-50');
  await page.keyboard.press('Home');await page.keyboard.press('ArrowRight');
  assert.equal(await page.locator('#rows [data-column=model_name]').first().innerText(),'model-100');
  assert.equal(requests.length,beforePage);
  const tokens=page.locator('#rows [data-column=total_tokens]').first(),tip=page.locator('#money-tooltip');
  assert.equal(await page.locator('#usage-table th[data-column$="_tokens"]').count(),1);
  await tokens.hover();
  assert.equal(await tokens.getAttribute('aria-describedby'),'money-tooltip');
  assert.match(await tip.innerText(),/model-100/);
  assert.match(await tip.innerText(),/1 小时写入\s*2/);
  assert.match(await tip.innerText(),/图片输入\s*15/);
  await page.keyboard.press('Escape');
  assert.equal(await tip.isVisible(),false);
  await tokens.click();
  assert.equal(await tip.isVisible(),true);
  await page.locator('#totals [data-column=total_tokens]').focus();
  assert.match(await tip.innerText(),/全部匹配合计/);
  assert.match(await tip.innerText(),/总 Token（去重）\s*240,000/);
  assert.match(await tip.innerText(),/音频输出\s*7,200/);
  await page.keyboard.press('Escape');
  assert.equal(requests.length,beforePage,'token details should only use the current report');
  const target=page.locator('#rows [data-column=amount]').first();
  async function checkPrices(write,audio){
    await target.focus();
    await tip.locator('.bill-items').waitFor();
    assert.match(await tip.innerText(),/model-100/);
    assert.deepEqual(await tip.locator('.bill-items td').allTextContents(),['12小时缓存写入','1',write]);
    await tip.locator('summary').click();
    const more=tip.locator('.bill-more');
    assert.match(await more.innerText(),/表达式计费 · Token/);
    assert.match(await more.innerText(),/已拆分/);
    assert.equal(await more.locator('.detail-pair').filter({hasText:'音频输入'}).locator('strong').innerText(),audio);
    await page.keyboard.press('Escape');
  }
  await checkPrices('20','8');
  await page.locator('[data-detail-currency="CNY"]').click();
  await checkPrices('140','56');
  await page.locator('[data-detail-currency="USD"]').click();
  assert.deepEqual(details,[[100]],'the original snapshot is reused across price currency changes');
  assert.match(await page.locator('#rows .usage-log-link').first().getAttribute('href'),/model-100/);
  const combined=page.locator('#totals [data-column=amount]');
  await combined.focus();
  await page.waitForFunction(()=>document.querySelector('#money-tooltip').innerText.includes('全部 2400 条'));
  await page.keyboard.press('Escape');
  await page.locator('#user-summary').click();await page.locator('#user-options input[value="2"]').check();
  await page.keyboard.press('Escape');
  assert.match(await page.locator('#usage-page').innerText(),/125/);
  assert.equal(await page.locator('#totals [data-column=amount]').innerText(),'125');
  await page.locator('#model-summary').click();await page.getByText('model-84',{exact:true}).filter({visible:true}).first().click();await page.keyboard.press('Escape');
  assert.equal(await page.locator('#rows tr').count(),1);
  assert.equal(await page.locator('#totals [data-column=amount]').innerText(),'1');
  assert.equal(await page.locator('#amount').innerText(),'$ 2,400');
  const download=page.waitForEvent('download');await page.locator('#export-filtered').click();
  const file=await download;assert.equal(await file.failure(),null);await file.delete();
  const filters=requests.at(-1).searchParams;
  assert.equal(filters.get('user_id'),'2');assert.equal(filters.get('model'),'model-84');assert.equal(filters.get('export_scope'),'filtered');
  assert.equal(requests.length,beforePage+2,'one detail plus one export only');
  const picker=page.locator('.column-picker > summary');
  await picker.click();
  for(const name of ['write_12h_price','audio_input_price','pricing_status','billing_method','image_count','task_plugin']){
    assert.equal(await page.locator('[data-column-toggle="'+name+'"],#usage-table [data-column="'+name+'"]').count(),0);
  }
  assert.doesNotMatch(await page.locator('.column-menu').innerText(),/长效缓存单价|多模态单价|其他计费/);
  await picker.click();
  assert.equal(requests.length,beforePage+2,'opening the column menu does not fetch billing details');
  assert.deepEqual(errors,[]);
  if(process.env.COCKPIT_STRICT_PERF==='1'){
    assert.ok(runs>=30);assert.ok(metrics.render_ms.p95<=100);assert.ok(metrics.toggle_ms.p95<=50);
  }
}
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.COCKPIT_BROWSER_EXECUTABLE||undefined});
  try{await run(browser);}finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
