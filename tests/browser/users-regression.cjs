/* Real desktop/mobile hit testing against the rendered application and fixture users only. */
'use strict';
const assert = require('node:assert/strict');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {chromium} = require('playwright');
const root=path.resolve(__dirname,'../..'),assets=path.join(root,'src/new_api_cockpit/static');
const html=execFileSync(process.env.COCKPIT_PYTHON || path.join(root,'.venv/bin/python'),['-c',`
from flask import g, render_template
from new_api_cockpit.app import app
with app.test_request_context('/cockpit/users/'):
    g.current_user=dict(id=1,username='admin',role=100,session_id='fixture-session',expires_at=4102444800)
    print(render_template('users.html',site_name='测试站点'))
`],{cwd:root,env:{...process.env,PYTHONPATH:path.join(root,'src')}});
const rows=[1,2,3].map(id=>({id,username:'name-'+id,display_name:'',status:id===3?2:1,
  user_group:id===1?'A':'B',quota:500000,used_quota:0,token_count:1,remark:''}));
async function check(browser,width){
  const page=await browser.newPage({viewport:{width,height:844},hasTouch:width<701});
  page.setDefaultTimeout(5000);
  const errors=[],requests=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',route=>{
    const req=route.request(),url=new URL(req.url());
    if(url.origin!=='http://users.test'||req.method()!=='GET'){errors.push('unexpected request');return route.abort();}
    if(url.pathname==='/cockpit/users/')return route.fulfill({contentType:'text/html',body:html});
    if(url.pathname.startsWith('/cockpit/static/')){
      const file=path.resolve(assets,url.pathname.slice('/cockpit/static/'.length));
      assert.ok(file.startsWith(assets+path.sep));return route.fulfill({path:file});
    }
    requests.push(url.pathname);
    if(url.pathname==='/cockpit/api/users')return route.fulfill({json:{rows,currency_display:{default_currency:'CNY',usd_cny_rate:'7.2',quota_per_unit:'500000'}}});
    return route.fulfill({status:404});
  });
  try{
    await page.goto('http://users.test/cockpit/users/');
    const group=page.locator('#group-options input').first();
    await page.locator('#group-summary').click();await group.waitFor();
    for(const [selector,expected] of [['#group-options input',true],['#status-disabled',true]]){
      if(selector==='#status-disabled')await page.locator('#status-summary').click();
      const input=page.locator(selector).first();
      await input.waitFor();
      const hit=await input.evaluate(el=>{
        const r=el.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2,top=document.elementFromPoint(x,y);
        return {matched:top===el,interceptedBy:top?.closest('aside,header,nav')?.className||top?.tagName,x,y};
      });
      assert.ok(hit.matched,JSON.stringify({width,...hit}));
      if(width<701)await input.tap();else await input.click();
      assert.equal(await input.isChecked(),expected);
      await page.keyboard.press('Escape');
    }
    await page.click('#select-groups');
    assert.equal(await page.locator('#selected-count').textContent(),'1');
    assert.equal(await page.locator('#users input:checked').count(),1);
    assert.equal(await page.locator('#users tr').count(),3);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false);
    assert.deepEqual(errors,[]);assert.deepEqual(requests,['/cockpit/api/users']);
    console.log(JSON.stringify({width,checkboxes:'hit',selected:1,requests:requests.length}));
  }finally{await page.close();}
}
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.COCKPIT_BROWSER_EXECUTABLE||undefined});
  try{for(const width of [390,320,700,1440])await check(browser,width);}
  finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
