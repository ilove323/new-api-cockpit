/* Offline statistics UI: channel tab, range refresh, caching and responsive layout.
 * NODE_PATH=<playwright modules> COCKPIT_BROWSER_EXECUTABLE=<chromium> node tests/browser/channel-flow-regression.cjs
 */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const {spawnSync}=require('node:child_process');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../..'),staticRoot=path.join(root,'src/new_api_cockpit/static');
const rendered=spawnSync(process.env.COCKPIT_PYTHON||path.join(root,'.venv/bin/python'),['-c',
  'import json\nfrom flask import render_template\nfrom new_api_cockpit.app import app\nfrom new_api_cockpit.statistics_assets import asset_url\n'
  +'with app.test_request_context("/cockpit/statistics/"):\n'
  +' from flask import g\n'
  +' g.current_user={"id":1,"username":"fixture-admin","role":100,"session_id":"fixture-session","expires_at":4102444800}\n'
  +' html=render_template("index.html",site_name="渠道分流离线验证",start="2026-10-01T00:00:00",end="2026-10-01T23:59:59")\n'
  +' assets={asset_url(ext):app.test_client().get(asset_url(ext)).get_data(as_text=True) for ext in ("css","js")}\n'
  +' print(json.dumps(dict(html=html,assets=assets)))'],
  {cwd:root,env:{...process.env,PYTHONPATH:path.join(root,'src')},encoding:'utf8'});
assert.equal(rendered.status,0,rendered.stderr);
const fixture=JSON.parse(rendered.stdout);
const prices={input_price:'2',output_price:'4',cache_price:'0.0049',write_price:'2.5'};
const record={user_id:12,username:'账号甲',display_name:'',model_name:'fixture-model',request_count:4,amount:'2',total_tokens:100,input_tokens:50,output_tokens:50,cache_read_tokens:0,cache_write_tokens:0,group_ratio:'1',...prices,
  cost_formula:{mode:'historical',prices,calculated:'0.0003',
    buckets:[{ratio:'1',request_count:4,terms:[{label:'计价输入',tokens:50,price:'2'},{label:'输出',tokens:50,price:'4'},{label:'缓存读',tokens:0,price:'0.0049'}],calculated:'0.0003',actual:'2'}]}};
const channelRows=[
  {channel_id:1,channel_name:'渠道 A',amount:'2',user_count:2,request_count:4,users:[
    {user_id:12,username:'账号甲',display_name:'',amount:'1.5',percentage:'75',request_count:3},
    {user_id:28,username:'历史用户乙',display_name:'',amount:'0.5',percentage:'25',request_count:1},
  ]},
  {channel_id:2,channel_name:'渠道 B',amount:'0',user_count:0,request_count:0,users:[]},
  {channel_id:3,channel_name:'渠道 C',amount:'0',user_count:1,request_count:1,users:[
    {user_id:36,username:'零金额用户',display_name:'',amount:'0',percentage:null,request_count:1},
  ]},
];
const mime={'.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.woff2':'font/woff2'};

async function verify(browser,viewport){
  const context=await browser.newContext({viewport}),page=await context.newPage(),calls=[],errors=[],usageCalls=[];
  let siteCurrency='CNY',release;
  const ledgerReads=[],notifications=[];
  page.setDefaultTimeout(6000);
  const slowFilters=new Promise(resolve=>{release=resolve;});
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/*',async route=>{
    const url=new URL(route.request().url());assert.equal(url.origin,'http://channel-flow.test');
    if(url.pathname==='/cockpit/statistics/')return route.fulfill({contentType:'text/html',body:fixture.html});
    const asset=fixture.assets[url.pathname+url.search];
    if(asset)return route.fulfill({contentType:mime[path.extname(url.pathname)],body:asset});
    if(url.pathname.startsWith('/cockpit/api/statistics/balance/')){
      assert.equal(route.request().method(),'GET','opening settings must not send notifications or modify data');
      if(url.pathname.endsWith('/channel')){
        assert.equal(url.searchParams.has('scope_id'),false);
        const channel=url.searchParams.get('channel');
        notifications.push(channel);
        return route.fulfill({json:{channel,version:4,enabled:channel==='wecom_webhook',webhook_configured:true}});
      }
      const id=url.searchParams.get('scope_id');
      ledgerReads.push([url.pathname.split('/').at(-1),id]);
      if(url.pathname.endsWith('/usage-channels'))return route.fulfill({json:{rows:[{channel_id:13,channel_name:'<b>当前渠道</b>',channel_status:1}]}});
      assert(url.pathname.endsWith('/status'));
      return route.fulfill({json:{configured:true,valid:false,currency_display:{default_currency:'CNY',quota_per_unit:'500000',usd_cny_rate:'7'},
        settings:{enabled:false,start_month:'2026-01',version:1,amounts:{USD:{budget:'100',threshold:'5'},CNY:{budget:'700',threshold:'35'}}},months:[],alerts:[]}});
    }
    if(url.pathname.startsWith('/cockpit/static/')){
      const file=path.resolve(staticRoot,decodeURIComponent(url.pathname.slice('/cockpit/static/'.length)));
      assert(file.startsWith(staticRoot+path.sep)&&fs.existsSync(file));
      return route.fulfill({contentType:mime[path.extname(file)]||'application/octet-stream',body:fs.readFileSync(file)});
    }
    if(url.pathname==='/cockpit/api/statistics/scopes')return route.fulfill({json:{rows:[{id:1,kind:'all',tag_value:''},{id:3,kind:'tag',tag_value:'部门甲'}]}});
    if(url.pathname==='/cockpit/api/statistics/channel-flow'){
      assert.deepEqual([...url.searchParams.keys()],['start','end']);calls.push(url);
      return route.fulfill({json:{start:url.searchParams.get('start'),end:url.searchParams.get('end'),rows:channelRows}});
    }
    if(url.pathname.startsWith('/cockpit/api/statistics/usage')){
      usageCalls.push(url.pathname);
      if(url.pathname.endsWith('/tokens')||url.pathname.endsWith('/groups'))await slowFilters;
      const scope=url.searchParams.get('scope_id');
      ledgerReads.push([url.pathname.split('/').at(-1),scope]);
      const rows=url.pathname.endsWith('/tokens')?[]:url.pathname.endsWith('/groups')?[]:[scope==='3'?{...record,amount:'3'}:record];
      return route.fulfill({json:{start:url.searchParams.get('start'),end:url.searchParams.get('end'),rows,currency_display:{default_currency:siteCurrency,usd_cny_rate:'7.2',rate_source:'USDExchangeRate'},totals:{duration_seconds:86400},updated_at:'2026-10-01T23:59:59+08:00'}});
    }
    if(url.pathname==='/favicon.ico')return route.fulfill({status:204});
    throw new Error('Unexpected fixture request: '+url.pathname);
  });
  try{
    await page.goto('http://channel-flow.test/cockpit/statistics/');
    await page.waitForFunction(()=>document.getElementById('export').disabled===false);
    assert.equal(await page.locator('#amount').innerText(),'¥ 14.4','Do not wait for filter responses');
    assert.deepEqual(usageCalls,['/cockpit/api/statistics/usage']);
    await page.locator('#token-summary').click();
    await page.waitForFunction(()=>document.getElementById('token-options').getAttribute('aria-busy')==='true');
    await page.locator('#token-summary').click();
    release();
    await page.waitForFunction(()=>['token','group'].every(k=>document.getElementById(k+'-options').getAttribute('aria-busy')==='false'));
    await page.locator('#token-summary').click();
    await page.locator('#token-summary').click();
    assert.deepEqual(usageCalls,['/cockpit/api/statistics/usage','/cockpit/api/statistics/usage/tokens']);
    assert.equal(calls.length,0,'No channel query on ordinary statistics load');
    await page.locator('.column-picker > summary').click();
    await page.locator('[data-column-toggle="amount_per_million"]').check();
    await page.locator('.column-picker > summary').click();
    const perMillion=page.locator('#rows [data-column="amount_per_million"]');
    const amount=page.locator('#rows [data-column="amount"]');
    async function checkAmountPrices(actual,input,output,read,write,keyboard=false){
      if(keyboard)await amount.focus();else await amount.hover();
      const panel=page.locator('#money-tooltip');
      assert.equal(await panel.locator('.bill-actual strong').innerText(),actual);
      assert.deepEqual(await panel.locator('.bill-items td').allTextContents(),['输入','50',input,'输出','50',output]);
      assert.equal(await panel.locator('.bill-formula').isVisible(),false);
      if(keyboard){
        await amount.press('Enter');
        assert.equal(await panel.locator('summary:focus').count(),1);
        await page.keyboard.press('Enter');
      }else await panel.locator('summary').click();
      await panel.locator('.bill-formula').waitFor();
      assert.deepEqual(await panel.locator('.bill-more .detail-pair strong').allTextContents(),[read,write]);
      assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
      await page.keyboard.press('Escape');
      assert.equal(await panel.isVisible(),false);
      if(keyboard)assert.equal(await amount.evaluate(el=>document.activeElement===el),true);
    }
    for(const key of Object.keys(prices)){
      assert.equal(await page.locator(`[data-column-toggle="${key}"],#usage-table [data-column="${key}"]`).count(),0);
    }
    assert.equal(await page.locator('[data-detail-currency="CNY"]').getAttribute('aria-pressed'),'true');
    assert.equal(await amount.innerText(),'14.4');assert.equal(await perMillion.innerText(),'144,000');
    await checkAmountPrices('¥ 14.4','14.4','28.8','0.03528','18');
    assert.equal(await page.locator('#amount').innerText(),'¥ 14.4');
    const requestsBeforeSwitch=usageCalls.length;
    const originalCell=await amount.elementHandle();
    await page.locator('[data-detail-currency="USD"]').click();
    assert.equal(await amount.innerText(),'2');assert.equal(await perMillion.innerText(),'20,000');
    await checkAmountPrices('$ 2','2','4','0.0049','2.5',true);
    assert.equal(await page.locator('#amount').innerText(),'¥ 14.4');
    await page.locator('[data-detail-currency="CNY"]').click();
    assert.equal(await originalCell.evaluate(cell=>cell.isConnected),true);
    await page.locator('[data-summary-currency="USD"]').click();
    assert.equal(await page.locator('#amount').innerText(),'$ 2');
    assert.equal(await page.locator('#chart .bar-value').innerText(),'¥ 14.4');
    await page.locator('[data-ranking-currency="USD"]').click();
    assert.equal(await page.locator('#chart .bar-value').innerText(),'$ 2');
    assert.equal(await amount.innerText(),'14.4');assert.equal(usageCalls.length,requestsBeforeSwitch);

    assert.deepEqual(await page.locator('[data-ranking]').allTextContents(),['模型消费','用户 Token','用户消费','渠道分流']);
    await page.locator('#tab-model').focus();await page.keyboard.press('End');
    await page.locator('.channel-flow-channel').nth(2).waitFor();
    assert.equal(calls.length,1);assert.match(await page.locator('.channel-flow-total').first().innerText(),/合计 ¥ 14\.4 ·/);assert.equal(await page.locator('#chart').getAttribute('aria-labelledby'),'tab-channel-flow');
    assert.deepEqual(await page.locator('.channel-flow-percentage').allTextContents(),['75.00%','25.00%','—']);
    assert.match(await page.locator('#chart').innerText(),/所选时间内暂无消费/);
    assert.equal(await page.locator('.channel-flow-user').first().locator('.bar').evaluate(el=>el.style.width),'75%');
    const firstUser=page.locator('.channel-flow-value > span:first-child').first();
    assert.equal(await firstUser.innerText(),'¥ 10.8');
    await page.locator('[data-ranking-currency="USD"]').click();
    assert.equal(await firstUser.innerText(),'$ 1.5');
    assert.match(await page.locator('.channel-flow-total').first().innerText(),/合计 \$ 2 ·/);
    assert.deepEqual(await page.locator('.channel-flow-percentage').allTextContents(),['75.00%','25.00%','—']);
    assert.equal(calls.length,1);assert.equal(usageCalls.length,requestsBeforeSwitch);
    await page.locator('#tab-token').click();
    assert.equal(await page.locator('#ranking-currency').isVisible(),false);
    await page.locator('#tab-model').click();await page.locator('#tab-channel-flow').click();
    assert.equal(calls.length,1,'Reopening the tab uses the existing result');
    // Native datetime-local inputs normalize a zero seconds field away.
    await page.locator('#start').fill('2026-10-02T00:00');
    await page.locator('#tab-amount').click();await page.locator('#tab-channel-flow').click();
    assert.equal(calls.length,1,'Unsubmitted dates do not replace the current report range');
    if(process.env.COCKPIT_CHANNEL_FLOW_SCREENSHOTS){
      fs.mkdirSync(process.env.COCKPIT_CHANNEL_FLOW_SCREENSHOTS,{recursive:true});
      await page.locator('.chart-section').screenshot({path:path.join(process.env.COCKPIT_CHANNEL_FLOW_SCREENSHOTS,`channel-flow-${viewport.width}.png`)});
    }
    await page.locator('#end').fill('2026-10-02T23:59:59');await page.locator('#submit').click();
    await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('2026-10-02')&&document.querySelectorAll('.channel-flow-channel').length===3&&document.querySelector('#chart').getAttribute('aria-busy')==='false');
    assert.equal(calls.length,2);assert.equal(calls[1].searchParams.get('start'),'2026-10-02T00:00');
    assert.equal(calls[1].searchParams.get('end'),'2026-10-02T23:59:59');
    const overflow=await page.locator('#chart').evaluate(el=>el.scrollWidth>el.clientWidth+1);assert.equal(overflow,false);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false);
    await page.reload();
    await page.waitForFunction(()=>!document.getElementById('export').disabled);
    assert.equal(await page.locator('#amount').innerText(),'¥ 14.4','A reload must drop the manual choice');
    siteCurrency='USD';
    await page.reload();
    await page.waitForFunction(()=>!document.getElementById('export').disabled);
    assert.equal(await page.locator('#amount').innerText(),'$ 2');
    assert.equal(await amount.innerText(),'2');
    assert.equal(await page.locator('#chart .bar-value').innerText(),'$ 2');
    await page.locator('[data-detail-currency="CNY"]').click();
    assert.equal(await amount.innerText(),'14.4');
    assert.equal(await page.locator('#amount').innerText(),'$ 2');
    assert.equal(calls.length,2);
    const tabs=page.locator('#scope-tabs button');
    await tabs.first().focus();await page.keyboard.press('ArrowRight');
    await page.waitForFunction(()=>document.querySelector('#amount').textContent==='$ 3');
    assert.equal(new URL(page.url()).searchParams.get('scope_id'),'3');
    await page.locator('#balance-gear').click();
    await page.locator('#balance-save:enabled').waitFor();
    assert.equal(await page.locator('#balance-enabled').isChecked(),false);
    assert.match(await page.locator('#balance-scope-label').innerText(),/部门甲/);
    assert.equal(await page.locator('#usage-channel-options input,#usage-channel-options b').count(),0);
    assert.match(await page.locator('#usage-channel-options').innerText(),/<b>当前渠道<\/b>/);
    assert.deepEqual(ledgerReads.filter(([kind])=>kind==='usage-channels'),[['usage-channels','3']]);
    assert(!ledgerReads.some(([,id])=>!['1','3'].includes(id)));
    await page.locator('#settings-tab-balance').focus();await page.keyboard.press('ArrowRight');
    await page.locator('#settings-panel-notification:visible').waitFor();
    assert.equal(await page.locator('#settings-tab-notification:focus').count(),1);
    for(const [channel,id] of [['wecom_webhook','wecom'],['email','email']]){
      await page.selectOption('#channel-type',channel);
      await page.locator('#channel-'+id+'-fields:visible').waitFor();
      await page.locator('#channel-type:enabled').waitFor();
      assert.equal(await page.isChecked('#channel-enabled'),channel==='wecom_webhook');
      assert.equal(await page.locator('#balance-enabled').isChecked(),false);
      const toSwitch=await page.evaluate(()=>{
        const select=document.getElementById('channel-type'),toggle=document.getElementById('channel-enabled');
        return {order:select.getBoundingClientRect().bottom<=toggle.getBoundingClientRect().top,
          unique:new Set([...document.querySelectorAll('[id]')].map(n=>n.id)).size===document.querySelectorAll('[id]').length};
      });
      assert.deepEqual(toSwitch,{order:true,unique:true});
    }
    assert.deepEqual(notifications,['feishu_app','wecom_webhook','email']);
    await page.keyboard.press('Escape');
    await page.locator('#balance-settings').waitFor({state:'hidden'});
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({offline:true,width:viewport.width,channels:3,channel_queries:2,tab_cache:true,range_refresh:true,zero_and_empty:true,no_horizontal_overflow:true}));
  }finally{release();await context.close();}
}

(async()=>{
  const browser=await chromium.launch({headless:true,...(process.env.COCKPIT_BROWSER_EXECUTABLE?{executablePath:process.env.COCKPIT_BROWSER_EXECUTABLE}:{})});
  try{for(const viewport of [{width:1440,height:1100},{width:390,height:900}])await verify(browser,viewport);}
  finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
