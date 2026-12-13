/* Real desktop/mobile hit testing against the rendered application and fixture users only. */
'use strict';
const assert = require('node:assert/strict');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {chromium} = require('playwright');
const root=path.resolve(__dirname,'../..'),assets=path.join(root,'src/new_api_cockpit/static');
const grouped=require('../fixtures/key-groups.json');
const html=JSON.parse(execFileSync(process.env.COCKPIT_PYTHON || path.join(root,'.venv/bin/python'),['-c',`
import json
from flask import g, render_template
from new_api_cockpit.app import app
with app.test_request_context('/cockpit/users/'):
    g.current_user=dict(id=1,username='admin',role=100,session_id='fixture-session',expires_at=4102444800)
    print(json.dumps({name:render_template(name+'.html',site_name='测试站点') for name in ['users','keys']}))
`],{cwd:root,env:{...process.env,PYTHONPATH:path.join(root,'src')}}));
const rows=[1,2,3].map(id=>({id,username:id===3?'manager':'很长的显示名称'.repeat(25)+'-'+id,display_name:'',status:id===2?2:1,
  user_group:id===1?'A':'B',quota:500000,used_quota:0,token_count:id===3?0:1,remark:''}));
async function check(browser,width){
  const page=await browser.newPage({viewport:{width,height:844},hasTouch:width<701});
  page.setDefaultTimeout(5000);
  const errors=[],requests=[],writes=[],queries=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',route=>{
    const req=route.request(),url=new URL(req.url());
    if(url.origin!=='http://users.test'){errors.push('unexpected request');return route.abort();}
    if(url.pathname==='/cockpit/users/')return route.fulfill({contentType:'text/html',body:html.users});
    if(url.pathname==='/cockpit/keys/')return route.fulfill({contentType:'text/html',body:html.keys});
    if(url.pathname==='/cockpit/api/keys/options')return route.fulfill({json:{groups:['A','B'],operator:{id:1},persistence:true}});
    if(url.pathname==='/cockpit/api/keys/query/grouped'){
      queries.push(req.postDataJSON());
      if(!writes.length)return route.fulfill({json:grouped.empty});
      const first={...grouped.matched.rows[0].tokens[0],id:31,user_id:3,name:'first',token_group:'B'};
      return route.fulfill({json:{...grouped.matched,total_keys:1,rows:[{...rows[2],token_count:1,tokens:[first]}]}});
    }
    if(url.pathname==='/cockpit/api/keys/3/action'&&req.method()==='POST'){
      writes.push(req.postDataJSON());return route.fulfill({json:{ok:true}});
    }
    if(req.method()!=='GET'){errors.push('unexpected mutation '+url.pathname);return route.abort();}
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
    for(const route of ['statistics','users','keys','operations']){
      const href=await page.locator('a[href="/cockpit/'+route+'/"]').first().evaluate(link=>link.href);
      assert.equal(href,'http://users.test/cockpit/'+route+'/');
    }
    const mode=page.locator('#mode');
    await mode.focus();assert.equal(await page.locator('#mode:focus').count(),1);
    await mode.selectOption('subtract');await page.keyboard.press('Tab');
    assert.equal(await mode.inputValue(),'subtract');
    assert.equal(await page.locator('#amount:focus').count(),1);
    await mode.scrollIntoViewIfNeeded();
    const layout=await mode.evaluate(select=>{
      const box=select.getBoundingClientRect(),next=document.querySelector('#amount').getBoundingClientRect();
      const brush=document.createElement('canvas').getContext('2d');brush.font=getComputedStyle(select).font;
      return {intersects:!(box.right<=next.left||box.left>=next.right||box.top>=next.bottom||box.bottom<=next.top),
        clipped:box.left<0||box.right>innerWidth||box.width<brush.measureText(select.selectedOptions[0].text).width+16,
        hit:document.elementFromPoint(box.left+box.width/2,box.top+box.height/2)===select};
    });
    assert.deepEqual(layout,{intersects:false,clipped:false,hit:true});
    // Start at the zero count, not an impossible empty owner on the KEY page.
    const link=page.locator('#users a[href="/cockpit/keys/?user_id=3"]');
    assert.equal(await link.innerText(),'0');
    await link.click();
    await page.locator('#management-rows .empty-key').waitFor();
    assert.match(await page.locator('#management-rows').innerText(),/没有符合筛选条件/);
    assert.equal(queries.length,1);assert.equal(queries[0].user_id,3);
    await page.locator('#new-key').click();
    assert.equal(await page.locator('#edit-fields [name=user_id]').inputValue(),'3');
    await page.fill('#edit-fields [name=name]','first');
    await page.selectOption('#edit-fields [name=group]','B');
    await page.check('#edit-fields [name=unlimited_quota]');
    await page.click('#edit-save');
    await page.locator('#management-rows tr').filter({hasText:'first'}).waitFor();
    assert.equal(writes.length,1);assert.equal(writes[0].action,'create');
    const change=writes[0].changes;
    assert.deepEqual([change.name,change.group,change.unlimited_quota],['first','B',true]);
    for(const field of ['user_id','amount','currency','quote'])assert.equal(field in change,false);
    assert.deepEqual(queries.map(q=>q.user_id),[3,3]);
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({width,checkboxes:'hit',selected:1,first_key_writes:writes.length,keyboard:true}));
  }finally{await page.close();}
}
(async()=>{
  const browser=await chromium.launch({headless:true,executablePath:process.env.COCKPIT_BROWSER_EXECUTABLE||undefined});
  try{for(const width of [390,320,700,1440])await check(browser,width);}
  finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
