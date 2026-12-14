/* Both pages share this form. Synthetic catalogue only, no external fetches. */
'use strict';
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const { readFileSync } = require('node:fs');
const { resolve } = require('node:path');
const base = resolve(__dirname, '../../src/new_api_cockpit');
const partial = readFileSync(resolve(base, 'templates/partials/model_settings.html'), 'utf8');

async function run(browser, feature, width) {
  const page = await browser.newPage({viewport: {width, height: 810}});
  const requests = [], errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', async route => {
    if (route.request().url() === 'https://settings.test/') {
      return route.fulfill({contentType: 'text/html',body:
        '<!doctype html><meta charset="utf-8"><input value="7" id="token"><input value="bird" id="model"><button id="model-preferences-open">模型设置</button>'+partial});
    }
    if (route.request().resourceType()==='font'||route.request().url()==='https://settings.test/icons/chevron-down.svg') return route.abort();
    const input=route.request();
    assert.equal(input.url(), 'https://settings.test/cockpit/api/model-settings');
    assert.equal(input.method(),'POST');
    assert.equal(input.headers()['x-cockpit-settings'],'1');
    const req=input.postDataJSON();requests.push(req);
    if (req.settings) return route.fulfill({json:{saved:true}});
    return route.fulfill({json:{site_editable: feature==='image',
      models:[{id:'bird', detected:[], personal:{},site:{},revision:'rev'}]}});
  });
  await page.goto('https://settings.test/');
  for (const css of ['ui','model-settings']) await page.addStyleTag({path:resolve(base,'static/'+css+'.css')});
  await page.addScriptTag({path:resolve(base,'static/model-settings.js')});
  await page.evaluate(name=>window.CockpitModelSettings(name, document.querySelector('#token'),
    document.querySelector('#model'),model=>{window.refreshed=model;}),feature);
  assert.equal(requests.length,0);
  await page.click('#model-preferences-open');
  await page.locator('#pref-save:enabled').waitFor();
  assert.equal(await page.locator('#pref-scope-label').isVisible(),feature==='image');
  const field=name=>page.locator('#pref-options [name='+name+']');
  if(feature==='chat'){
    await field('protocol').selectOption('responses');
    await field('effort').selectOption('high');
    await field('max_output_tokens').fill('8192');
    assert.equal(await field('output_token_parameter').isVisible(),false);
  }else{
    await page.selectOption('#pref-scope','site');
    await field('generation').selectOption('true');
    await field('edit').selectOption('native-mask');
    await field('sizes').fill('1024x1024， 1536x1024');
  }
  assert.ok(await page.locator('dialog').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await page.click('#pref-save');
  await page.waitForFunction(()=>window.refreshed==='bird');
  assert.equal(requests.length,2);
  assert.deepEqual(requests[0],{feature,token_id:7});
  assert.deepEqual(requests[1],{...requests[0],model:'bird',revision:'rev',scope:feature==='chat'?'personal':'site',
    settings:feature==='chat'?{protocol:'responses',effort:'high',max_output_tokens:8192}:
      {generation:true,edit:'native-mask',sizes:['1024x1024','1536x1024']}});
  assert.deepEqual(errors,[]);
  await page.close();
}
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.COCKPIT_BROWSER_EXECUTABLE||undefined});
 try {for(const size of [360,1360])for(const page of ['chat','image'])await run(browser,page,size);}
 finally {await browser.close();}
 console.log('Model settings: personal and site, mobile and desktop, no polling');
})().catch(e=>{console.error(e);process.exitCode=1;});
