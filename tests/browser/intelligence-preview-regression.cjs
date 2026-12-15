/* Offline preview regression: HTTP/HTTPS, two tabs and sequential frame names.
 * NODE_PATH=<playwright modules> COCKPIT_BROWSER_EXECUTABLE=<chromium> node tests/browser/intelligence-preview-regression.cjs
 * All pages, API responses and preview documents are local synthetic fixtures.
 */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const {spawnSync}=require('node:child_process');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../..');
const staticRoot=path.join(root,'src/new_api_cockpit/static');
const rendered=spawnSync(process.env.COCKPIT_PYTHON||path.join(root,'.venv/bin/python'),['-c',
  'import json\nfrom flask import render_template,g\n'
  +'from new_api_cockpit.app import app\nfrom new_api_cockpit import intelligence\n'
  +'results={}\nimages={}\nfor tab in ("tab-a","tab-b"):\n for number in (1,2,3):\n'
  +'  tag=f"{tab}-{number}"\n'
  +'  html=f\'<html><head><style>@keyframes ride {{ to {{ transform:translateX(140px) }} }}#rider {{animation:ride 3s linear infinite}}</style></head><body><h1>{tag}</h1>\'\n'
  +'  html+=\'<svg width="360" height="200"><circle id="rider" cx="25" cy="25" r="10"/><circle id="wheel" cy="70" r="22"><animate attributeName="cx" from="35" to="260" dur="4s" repeatCount="indefinite"/></circle><rect id="pedal" width="16" height="12" y="115"/></svg>\'\n'
  +'  html+=\'<script>document.body.dataset.ready="yes";function step(t){document.querySelector("#pedal").setAttribute("x", t/16%200);requestAnimationFrame(step)}step(0);</script></body></html>\'\n'
  +'  answer="将以下代码保存为 `pelican.html`：\\n```html\\n"+html+"\\n```\\n用浏览器打开。"\n'
  +'  source,artifact=intelligence._artifact(answer,"stop",False)\n'
  +'  assert source == artifact["html"] == html\n'
  +'  results[tag]={"html":html,"source":source,"preview":intelligence.preview_document(html)}\n'
  +'  svg=f\'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 400"><title>{tag}</title><script>parent.document.body.dataset.svgExecuted="yes"</script><image href="/must-not-load.png"/><rect width="600" height="400" fill="red"/></svg>\'\n'
  +'  source,artifact=intelligence._artifact("```svg\\n"+svg+"\\n```","stop",False)\n'
  +'  assert source == artifact["svg"] == svg\n'
  +'  images[tag]={"html":artifact["html"],"svg":svg,"source":source}\n'
  +'with app.test_request_context("/cockpit/intelligence/"):\n'
  +' g.current_user={"id":1,"username":"fixture","role":100,"session_id":"fixture-session","expires_at":4102444800}\n'
  +' page=render_template("intelligence.html",site_name="Offline fixture",prompt=intelligence.PROMPT)\n'
  +' print(json.dumps({"page":page,"results":results,"images":images,"csp":intelligence.PREVIEW_CSP}))'],
  {cwd:root,env:{...process.env,PYTHONPATH:path.join(root,'src')},encoding:'utf8'});
assert.equal(rendered.status,0,'Fixture render failed: '+rendered.stderr);
const fixture=JSON.parse(rendered.stdout);
const mime={'.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.woff2':'font/woff2'};

async function openPage(context,origin,tab,kind='html'){
  const page=await context.newPage(),state={generations:0,previews:0,errors:[],unexpected:[],tag:null};
  page.on('pageerror',error=>state.errors.push(error.message));
  await page.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url());
    assert.equal(url.origin,origin,'All browser requests must stay inside the fixture');
    if(url.pathname==='/cockpit/intelligence/'){
      await route.fulfill({contentType:'text/html',headers:{'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; frame-src 'self'; connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"},body:fixture.page});return;
    }
    if(url.pathname.startsWith('/cockpit/static/')){
      const file=path.resolve(staticRoot,decodeURIComponent(url.pathname.slice('/cockpit/static/'.length)));
      assert(file.startsWith(staticRoot+path.sep)&&fs.existsSync(file));
      await route.fulfill({contentType:mime[path.extname(file)]||'application/octet-stream',body:fs.readFileSync(file)});return;
    }
    if(url.pathname==='/cockpit/api/intelligence/models'){
      const rows=[{model:'fixture-model',group:'fixture-group'}];
      if(kind==='profile')rows.unshift({model:'profile',group:'test',endpoint:'openai',
        protocols:{openai:{efforts:['medium','high','max'],limit:null},responses:{efforts:['medium','high'],limit:null},
          anthropic:{efforts:['high','max'],limit:128000}}});
      await route.fulfill({json:{rows}});return;
    }
    if(url.pathname==='/cockpit/api/intelligence/test'){
      assert.equal(request.method(),'POST');
      assert.deepEqual(request.postDataJSON(),{model:'fixture-model'});
      state.tag=tab+'-'+(++state.generations);
      const value=kind==='svg'?fixture.images[state.tag]:fixture.results[state.tag];
      const {html,svg}=value,source=value.source||html;
      assert.equal(request.headers().accept,'text/event-stream');
      const events=[
        {type:'status',stage:'waiting'},
        {type:'text',text:source.slice(0,20)},
        {type:'text',text:source.slice(20)},
        {type:'result',result:{model:'fixture-model',group:'fixture-group',elapsed_ms:10,html,svg,source,warning:''}},
      ];
      await route.fulfill({contentType:'text/event-stream',body:events.map(event=>'event: '+event.type+'\ndata: '+JSON.stringify(event)+'\n\n').join('')});return;
    }
    if(url.pathname==='/cockpit/api/intelligence/preview'){
      assert.equal(request.method(),'POST');assert.equal(request.headers().origin,origin);
      const fields=new URLSearchParams(request.postData());
      assert.equal(fields.get('session_id'),'fixture-session');
      assert.equal(fields.get('html'),fixture.results[state.tag].html);
      state.previews++;
      await route.fulfill({contentType:'text/html',headers:{'Content-Security-Policy':fixture.csp},body:fixture.results[state.tag].preview});return;
    }
    if(url.pathname==='/favicon.ico'){await route.fulfill({status:204});return;}
    state.unexpected.push(url.pathname);await route.abort();
  });
  await page.goto(origin+'/cockpit/intelligence/');
  await page.waitForFunction(()=>!document.getElementById('intelligence-start').disabled);
  const secure=await page.evaluate(()=>({secure:isSecureContext,uuid:typeof crypto.randomUUID}));
  assert.equal(secure.secure,origin.startsWith('https:'));
  assert.equal(secure.uuid,secure.secure?'function':'undefined');
  return {page,state};
}

async function expectPreview(target,name,tag){
  const {page}=target,frame=page.locator('#intelligence-preview iframe');
  await frame.waitFor();assert.equal(await frame.getAttribute('name'),name);
  assert.equal(await frame.getAttribute('sandbox'),'allow-scripts');
  assert.equal(await frame.getAttribute('referrerpolicy'),'no-referrer');
  await page.frameLocator('#intelligence-preview iframe').locator('body[data-ready="yes"]').waitFor();
  assert.equal(await page.frameLocator('#intelligence-preview iframe').locator('h1').innerText(),tag);
  assert.equal(await page.locator('.intelligence-prompt').innerText(),'创建一个 HTML，内容是 SVG 绘制一个鹈鹕骑自行车的 2D 动画');
  // Measure rendered geometry, not the presence of animation markup. Verify
  // independent CSS, SVG SMIL and JS playback in a new opaque frame on replay.
  const movement=await page.frameLocator('#intelligence-preview iframe').locator('svg').evaluate(async svg=>{
    const sample=()=>['rider','wheel','pedal'].map(id=>svg.querySelector('#'+id).getBoundingClientRect().x);
    const first=sample();
    const moved=first.map(()=>false);
    for(let i=0;i<20&&!moved.every(Boolean);i++){
      await new Promise(requestAnimationFrame);
      sample().forEach((x,k)=>{if(Math.abs(x-first[k])>0.5)moved[k]=true;});
    }
    return moved;
  });
  assert.deepEqual(movement,[true,true,true]);
  assert.equal(await page.locator('#intelligence-status').innerText(),'生成完成。');
}

// Hold a real ReadableStream open across the preview and its accounting
// trailer. The synthetic stream is independent of the page's parser.
async function expectSettingsAndBilling(context,origin){
  const {page,state}=await openPage(context,origin,'tab-a','profile');
  const el=id=>page.locator('#intelligence-'+id);
  const label=id=>el(id).locator('option:checked').innerText();
  assert.match(await label('effort'),/max/);
  assert.equal(await el('budget').count(),0);
  assert.equal(await el('test').locator('select').count(),3);
  assert.match(await el('deadline').innerText(),/15 分钟/);
  await el('protocol').selectOption('anthropic');
  assert.match(await label('effort'),/max/);
  assert.equal(await el('budget').count(),0);
  await el('protocol').selectOption('responses');
  assert.match(await label('effort'),/high/);
  await el('effort').selectOption('medium');
  assert.match(await el('deadline').innerText(),/10 分钟/);
  await page.evaluate(()=>{
    const original=window.fetch,encoder=new TextEncoder();
    window.draws=[];
    window.fetch=async(url,options)=>{
      if(url!=='/cockpit/api/intelligence/test')return original(url,options);
      const test={payload:JSON.parse(options.body),aborted:false};
      window.draws.push(test);
      return new Response(new ReadableStream({
        start(stream){
          test.emit=event=>stream.enqueue(encoder.encode('event: '+event.type+'\r\ndata: '+JSON.stringify(event)+'\r\n\r\n'));
          options.signal.addEventListener('abort',()=>{test.aborted=true;stream.error(options.signal.reason);});
        },
        cancel(){test.closed=true;},
      }),{headers:{'Content-Type':'text/event-stream'}});
    };
  });
  await el('start').click();
  assert.deepEqual(await page.evaluate(()=>draws[0].payload),
    {model:'profile',protocol:'responses',effort:'medium'});
  const {svg,source,html}=fixture.images['tab-a-1'];
  await page.evaluate(({svg,source,html})=>{
    draws[0].emit({type:'text',text:source});
    draws[0].emit({type:'artifact_ready',svg,html});
  },{svg,source,html});
  await el('preview').locator('img').waitFor();
  assert.equal(await page.evaluate(()=>!!draws[0].closed),false);
  assert.equal(await el('stop').isDisabled(),true);
  const result={model:'profile',group:'test',svg,source,html,elapsed_ms:2000,stop_reason:'completed',
    settings:{endpoint:'responses',effort:'medium',max_tokens:null},
    usage:{input_tokens:60,output_tokens:3000,reasoning_tokens:1234,source:'log'},
    cost:{status:'confirmed',amount_usd:'0.0625',currency_display:{default_currency:'CNY',usd_cny_rate:'6.8'}},
    request_id:'offline-only-test',first_text_ms:1100,tokens_per_second:1500};
  await page.evaluate(result=>draws[0].emit({type:'result',result}),result);
  await el('start').waitFor();
  assert.equal((await el('price').innerText()).replace(/\s/g,''),'¥0.425');
  assert.equal(await el('reasoning').innerText(),'1,234');
  assert.doesNotMatch(await el('params').innerText(),/上限|max_tokens|completed/);
  assert.equal(await el('output').innerText(),'3,000');
  await page.click('[data-drawing-currency="USD"]');
  assert.equal((await el('price').innerText()).replace(/\s/g,''),'$0.0625');
  assert.ok(await page.evaluate(()=>draws[0].closed&&draws.length===1));
  await el('model').selectOption('fixture-model');
  assert.equal(await el('budget').count(),0);
  await el('start').click();
  await page.evaluate(()=>draws[1].emit({type:'text',text:'partial'}));
  await el('source').waitFor();await el('stop').click();await el('start').waitFor();
  assert.match(await el('status').innerText(),/已停止/);
  assert.equal(await el('source').innerText(),'partial');
  assert.equal(await el('price').textContent(),'');
  assert.equal(await el('log').textContent(),'');
  assert.ok(await page.evaluate(()=>draws.length===2&&draws[1].aborted));
  await el('start').click();
  await page.evaluate(result=>draws[2].emit({type:'result',result:{...result,svg:'<svg>',source:'unrenderable',usage:{reasoning_tokens:null},cost:{status:'pending'}}}),result);
  await el('start').waitFor();
  assert.match(await el('status').innerText(),/预览加载失败/);
  assert.equal(await el('source').innerText(),'unrenderable');
  assert.equal(await el('price').innerText(),'待入账');
  assert.equal(await el('reasoning').innerText(),'—');
  assert.equal(await el('currency').isVisible(),false);
  assert.deepEqual(state.errors,[]);assert.deepEqual(state.unexpected,[]);
  assert.ok(await page.evaluate(()=>draws.length===3));
  console.log(JSON.stringify({origin,offline:true,preview_before_billing:true,price_switch:true,stopped:true,render_error:true}));
  await page.close();
}

async function main(){
  const browser=await chromium.launch({headless:true,...(process.env.COCKPIT_BROWSER_EXECUTABLE?{executablePath:process.env.COCKPIT_BROWSER_EXECUTABLE}:{})});
  try{
    for(const origin of ['http://cockpit-preview.test','https://cockpit-preview.test']){
      const context=await browser.newContext();
      try{
        await expectSettingsAndBilling(context,origin);
        const a=await openPage(context,origin,'tab-a'),b=await openPage(context,origin,'tab-b');
        await a.page.click('#intelligence-start');await expectPreview(a,'cockpit-pelican-1','tab-a-1');
        await b.page.click('#intelligence-start');await expectPreview(b,'cockpit-pelican-1','tab-b-1');
        await Promise.all([a.page.click('#intelligence-replay'),b.page.click('#intelligence-replay')]);
        await expectPreview(a,'cockpit-pelican-2','tab-a-1');await expectPreview(b,'cockpit-pelican-2','tab-b-1');
        assert.equal(a.state.generations,1);assert.equal(b.state.generations,1);
        await a.page.click('#intelligence-source-button');
        assert.equal(await a.page.locator('#intelligence-source').innerText(),fixture.results['tab-a-1'].html);
        await a.page.click('#intelligence-start');await expectPreview(a,'cockpit-pelican-3','tab-a-2');
        await expectPreview(b,'cockpit-pelican-2','tab-b-1');
        await a.page.evaluate(()=>{
          window.dispatchEvent(new PageTransitionEvent('pagehide'));
          window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));
        });
        assert.equal(await a.page.locator('#intelligence-preview iframe').count(),0);
        await a.page.click('#intelligence-start');await expectPreview(a,'cockpit-pelican-4','tab-a-3');
        await expectPreview(b,'cockpit-pelican-2','tab-b-1');
        assert.equal(context.pages().length,2,'Preview POST must not open or target another tab');
        assert.deepEqual([a.state.generations,a.state.previews,b.state.generations,b.state.previews],[3,4,1,2]);
        for(const target of [a,b]){assert.deepEqual(target.state.errors,[]);assert.deepEqual(target.state.unexpected,[]);}
        console.log(JSON.stringify({origin,offline:true,tabs:2,tab_a:{generations:3,previews:4},tab_b:{generations:1,previews:2},sandbox:true,no_cross_tab_target:true}));
        await a.page.close();await b.page.close();
        const image=await openPage(context,origin,'tab-a','svg');
        await image.page.click('#intelligence-start');
        await image.page.waitForFunction(()=>{
          const img=document.querySelector('#intelligence-preview > img');
          return img?.complete&&img.naturalWidth>0&&document.getElementById('intelligence-status').textContent==='生成完成。';
        });
        assert.equal(await image.page.locator('#intelligence-preview iframe').count(),0);
        assert.equal(await image.page.locator('#intelligence-preview svg').count(),0,'Never insert SVG markup into the parent DOM');
        assert.equal(await image.page.locator('body').getAttribute('data-svg-executed'),null);
        await image.page.click('#intelligence-replay');
        await image.page.waitForFunction(()=>document.querySelector('#intelligence-preview > img')?.complete);
        await image.page.click('#intelligence-source-button');
        assert.equal(await image.page.locator('#intelligence-source').innerText(),fixture.images['tab-a-1'].source);
        assert.deepEqual([image.state.generations,image.state.previews],[1,0],'SVG replay must not make model or preview API calls');
        assert.deepEqual(image.state.errors,[]);assert.deepEqual(image.state.unexpected,[]);
        console.log(JSON.stringify({origin,svg_image:true,no_script_execution:true,no_external_resources:true,model_calls:1,preview_posts:0}));
      }finally{await context.close();}
    }
  }finally{await browser.close();}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
