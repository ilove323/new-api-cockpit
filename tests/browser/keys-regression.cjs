/* Offline Chromium: real keys template, dialogs, session wrapper and fetch bodies.
 * NODE_PATH=<playwright modules> COCKPIT_BROWSER_EXECUTABLE=<chromium> node tests/browser/keys-regression.cjs
 */
'use strict';
const assert=require('node:assert/strict');
const path=require('node:path');
const {execFileSync}=require('node:child_process');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../..'),assets=path.join(root,'src/new_api_cockpit/static');
const html=execFileSync(process.env.COCKPIT_PYTHON||path.join(root,'.venv/bin/python'),['-c',`
from flask import g, render_template
from new_api_cockpit.app import app
with app.test_request_context('/cockpit/keys/'):
    g.current_user=dict(id=1,username='admin',role=100,session_id='fixture-session',expires_at=4102444800)
    print(render_template('keys.html',site_name='KEY test'))
`],{cwd:root,env:{...process.env,PYTHONPATH:path.join(root,'src')},encoding:'utf8'});
const origin='http://keys.test',base='/cockpit/api/keys/';
const token={id:10,user_id:2,name:'original',status:1,effective_status:1,masked_key:'test***',
  group:'auto',token_group:'auto',available_groups:['A','B'],cross_group_retry:true,auto_groups:['A','B'],
  model_limits_enabled:true,model_limits:'model-a',allow_ips:'127.0.0.1\r\n::1',unlimited_quota:true,
  expired_time:Date.parse('2030-02-28T15:59:37Z')/1000};
const row={id:2,username:'alice',user_group:'A',status:1,tokens:[token]};
async function run(browser){
  const page=await browser.newPage({timezoneId:'America/Los_Angeles'});
  page.setDefaultTimeout(6000);
  const a=Promise.withResolvers();
  const errors=[],actions=[],previews=[],applies=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url()),pathname=url.pathname;
    if(url.origin!==origin){errors.push('unexpected origin');return route.abort();}
    if(pathname==='/cockpit/keys/')return route.fulfill({contentType:'text/html',body:html});
    if(pathname.startsWith('/cockpit/static/')){
      const file=path.resolve(assets,pathname.slice('/cockpit/static/'.length));
      assert(file.startsWith(assets+path.sep));
      return route.fulfill({path:file});
    }
    if(!pathname.startsWith(base))return route.fulfill({status:404});
    const api=pathname.slice(base.length),body=req.postDataJSON();
    if(req.headers()['x-cockpit-session']!=='fixture-session')errors.push('session not bound');
    if(api==='options')return route.fulfill({json:{groups:['A','B'],operator:{id:1},persistence:true}});
    if(api==='query/grouped')return route.fulfill({json:{rows:[row],total:1,total_keys:1,
      currency_display:{default_currency:'CNY',usd_cny_rate:'7',quota_per_unit:'500000'}}});
    if(api==='10')return route.fulfill({json:token});
    if(api==='10/action'){actions.push(body);return route.fulfill({json:{ok:true}});}
    if(api==='groups/preview'){
      previews.push(body);
      const group=body.target_group;
      if(group==='A')await a.promise;
      return route.fulfill({json:{operation_id:'frozen-'+group,operator_id:1,target_group:group,
        all_filtered:false,count:1,preview_truncated:false,
        rows:[{id:10,user_id:2,username:'alice',before_group:'auto',after_group:group}]}});
    }
    if(api.endsWith('/apply')){
      applies.push({api,body});
      return route.fulfill({json:{results:[{id:10,state:'success',message:''}],done:true,remaining:0}});
    }
    errors.push(api);return route.abort();
  });
  await page.goto(origin+'/cockpit/keys/');
  const edit=page.locator('#management-rows button[aria-label="编辑"]'),expiry=page.locator('[name=expired_time]');
  await edit.click();
  assert.equal(await expiry.inputValue(),'2030-02-28T23:59:37');
  await page.locator('#edit-fields [name=name]').fill('develop');
  await page.click('#edit-save');await page.waitForSelector('#edit-dialog',{state:'hidden'});
  assert.deepEqual(actions,[{action:'edit',changes:{name:'develop'}}]);
  await edit.click();await expiry.fill('2030-03-01T00:00:01');
  await page.click('#edit-save');await page.waitForSelector('#edit-dialog',{state:'hidden'});
  assert.deepEqual(actions[1],{action:'edit',changes:{expired_time:Date.parse('2030-02-28T16:00:01Z')/1000}});
  await page.check('#management-rows input[type=checkbox]');
  const waiting=page.waitForRequest(r=>r.url().endsWith('/groups/preview')&&r.postDataJSON().target_group==='A');
  await page.selectOption('#batch-target-group','A');await page.click('#batch-preview');await waiting;
  await page.selectOption('#batch-target-group','B');await page.click('#batch-preview');
  await page.waitForSelector('#batch-dialog[open]');
  const late=page.waitForResponse(r=>r.url().endsWith('/groups/preview')&&r.request().postDataJSON().target_group==='A');
  a.resolve();await (await late).finished();
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.deepEqual(previews.map(r=>[r.target_group,r.token_ids]),[['A',[10]],['B',[10]]]);
  assert.match(await page.textContent('#batch-summary'),/改为 B/);
  assert.equal(await page.textContent('#batch-rows td:nth-child(4)'),'B');
  assert.deepEqual(applies,[]);
  await page.click('#batch-apply');
  await page.locator('#batch-progress').filter({hasText:'改组完成'}).waitFor();
  assert.deepEqual(applies,[{api:'operations/frozen-B/apply',body:{}}]);
  assert.deepEqual(errors,[]);
  console.log('KEY browser regression passed: Beijing seconds, rename-only edit and late A after B.');
}
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.COCKPIT_BROWSER_EXECUTABLE||undefined});
  try{await run(browser);}finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
