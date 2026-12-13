/* Real quality page, synthetic read-only API. Values from test_quality's small
 * mixed sample: five successes, two failures, one cancellation and one unknown. */
'use strict';
const assert=require('node:assert/strict');
const path=require('node:path');
const {execFileSync}=require('node:child_process');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../..'),assets=path.join(root,'src/new_api_cockpit/static');
const html=execFileSync(process.env.COCKPIT_PYTHON||path.join(root,'.venv/bin/python'),['-c',`
from flask import g, render_template
from new_api_cockpit.app import app
with app.test_request_context('/cockpit/quality/'):
    g.current_user=dict(id=1,username='admin',role=100,session_id='fixture-session',expires_at=4102444800)
    print(render_template('quality.html',site_name='质量测试',start='2026-10-01T00:00:00',end='2026-10-01T23:59:59'))
`],{cwd:root,env:{...process.env,PYTHONPATH:path.join(root,'src')}});
const origin='http://quality.test';
const row={channel_name:'测试渠道',channel_id:7,channel_status:1,model_name:'model-a',amount:'4',
  request_count:9,success_count:5,failure_count:2,success_rate:71.43,failure_codes:{429:1,'流式失败（未记录错误码）':1},
  frt_p50_ms:300,frt_p95_ms:480,duration_p50_ms:4000,duration_p95_ms:6700,avg_duration_ms:4000,avg_tokens_per_second:100};
async function run(browser,width){
  const page=await browser.newPage({viewport:{width,height:900}}),errors=[],queries=[];
  page.setDefaultTimeout(5000);
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/*',route=>{
    const req=route.request(),url=new URL(req.url());
    if(req.method()!=='GET'||url.origin!==origin){errors.push('unexpected request');return route.abort();}
    if(url.pathname==='/cockpit/quality/')return route.fulfill({body:html,contentType:'text/html'});
    if(url.pathname.startsWith('/cockpit/static/')){
      const file=path.resolve(assets,url.pathname.slice('/cockpit/static/'.length));
      assert(file.startsWith(assets+path.sep));return route.fulfill({path:file});
    }
    if(url.pathname==='/favicon.ico')return route.fulfill({status:204});
    if(url.pathname!=='/cockpit/api/quality/summary'){errors.push(url.pathname);return route.abort();}
    queries.push(url);
    return route.fulfill({json:{rows:[row],totals:row,top_models:[row],start_ts:1790784000,end_ts:1790870400,
      options:{channels:[row,{channel_id:8,channel_status:2,channel_name:'停用渠道'}],models:['model-a']},
      currency_display:{default_currency:'CNY',usd_cny_rate:'7.3',quota_per_unit:'500000'}}});
  });
  try{
    await page.goto(origin+'/cockpit/quality/');
    const table=page.getByRole('table');await table.getByRole('link').waitFor();
    const filters=page.getByLabel('质量筛选');
    assert.equal(await filters.count(),1);
    assert((await filters.boundingBox()).y<(await table.boundingBox()).y);
    assert.equal(await table.getByRole('columnheader',{name:'请求次数',exact:true}).count(),1);
    assert.equal(await table.getByRole('columnheader').count(),await table.getByRole('cell').count());
    const read=async label=>{
      const headers=await table.getByRole('columnheader').allTextContents();
      const i=headers.findIndex(text=>text.includes(label));
      assert(i>=0,label);return table.getByRole('cell').nth(i).innerText();
    };
    assert.equal(await read('P50'),'300ms / 4s');
    assert.equal(await read('P95'),'480ms / 6.7s');
    assert.equal(await read('平均 token/s'),'100');
    assert.match(await read('失败 / 错误码'),/429 1次/);
    assert.equal(await page.locator('#quality-health-success').innerText(),'71.43%');
    assert.equal(await page.locator('#quality-health-throughput').innerText(),'100 t/s');
    assert.equal(await page.locator('#quality-total-amount').innerText(),'¥ 29.2');
    await page.locator('[data-detail-currency="USD"]').click();
    assert.equal(await read('日志费用'),'4');
    assert.equal(await page.locator('#quality-total-amount').innerText(),'¥ 29.2');
    assert.equal(queries.length,1);
    const target=new URL(await table.getByRole('link').getAttribute('href'),origin);
    assert.equal(target.pathname,'/usage-logs/common');
    assert.equal(target.searchParams.get('channel'),'7');assert.equal(target.searchParams.get('model'),'model-a');
    await page.getByText('全部渠道',{exact:true}).click();
    assert.equal(await page.getByText(/停用渠道/).count(),0);
    const sent=page.waitForRequest(req=>new URL(req.url()).searchParams.get('channel_id')==='7');
    await page.locator('#quality-filters input[type=checkbox][value="7"]').check();await sent;
    await page.locator('#quality-submit:enabled').waitFor();
    assert.deepEqual(queries.at(-1).searchParams.getAll('channel_id'),['7']);
    assert.equal(queries.length,2);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false);
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({width,sample:9,requests:queries.length,p95:'480ms / 6.7s'}));
  }finally{await page.close();}
}
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.COCKPIT_BROWSER_EXECUTABLE||undefined});
  try{for(const width of [1440,390])await run(browser,width);}finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
