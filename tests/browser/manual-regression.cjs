/* Offline model guide: real template/assets, synthetic account and clipboard only.
 * NODE_PATH=<playwright modules> COCKPIT_BROWSER_EXECUTABLE=<chromium> node tests/browser/manual-regression.cjs
 */
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const {spawnSync}=require('node:child_process');
const {chromium}=require('playwright');
const manual=require('../../src/new_api_cockpit/static/manual-guides.js');
const root=path.resolve(__dirname,'../..'),staticRoot=path.join(root,'src/new_api_cockpit/static');
const origin='https://manual.fixture.test:7443',key='sk-offline-fixture-only';
const rendered=spawnSync(process.env.COCKPIT_PYTHON||path.join(root,'.venv/bin/python'),['-c',
  'from flask import render_template,g\nfrom new_api_cockpit.app import app\n'
  +'with app.test_request_context("/cockpit/manual"):\n'
  +' g.current_user={"id":12,"username":"fixture","role":1,"session_id":"fixture-session","expires_at":4102444800}\n'
  +' print(render_template("manual.html",site_name="模型使用离线检查"))'],
  {cwd:root,env:{...process.env,PYTHONPATH:path.join(root,'src')},encoding:'utf8'});
assert.equal(rendered.status,0,rendered.stderr);
const mime={'.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.woff2':'font/woff2','.webp':'image/webp','.png':'image/png'};
async function verify(browser,viewport){
  const context=await browser.newContext({viewport}),page=await context.newPage(),calls=[],errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>{window.fixtureClipboard=text;}}}));
  await page.route('**/*',async route=>{
    const url=new URL(route.request().url());assert.equal(url.origin,origin,'No external network is allowed');
    if(url.pathname==='/cockpit/manual')return route.fulfill({contentType:'text/html',body:rendered.stdout});
    if(url.pathname==='/cockpit/static/auth.js')return route.fulfill({contentType:'text/javascript',body:'window.CockpitAuth={ensure:async()=>{}};'});
    if(url.pathname.startsWith('/cockpit/static/')){
      const file=path.resolve(staticRoot,decodeURIComponent(url.pathname.slice('/cockpit/static/'.length)));
      assert(file.startsWith(staticRoot+path.sep)&&fs.existsSync(file));
      return route.fulfill({contentType:mime[path.extname(file)]||'application/octet-stream',body:fs.readFileSync(file)});
    }
    if(url.pathname.startsWith('/cockpit/api/manual/')){
      calls.push(url.pathname);
      if(url.pathname.endsWith('/tokens'))return route.fulfill({json:{
        currency_display:{default_currency:'CNY',quota_per_unit:'1000000',usd_cny_rate:'7.3'},
        tokens:[{id:1,name:'fixture',key_masked:'sk-***',group:'default',usable:true,
          unlimited_quota:false,remain_quota:350000,remain_quota_usd:'0.35'}]}});
      if(url.pathname.endsWith('/models'))return route.fulfill({json:{models:[{id:'fixture-model'}]}});
      if(url.pathname.endsWith('/key'))return route.fulfill({json:{key}});
    }
    if(url.pathname==='/favicon.ico')return route.fulfill({status:204});
    throw new Error('Unexpected request: '+url.pathname);
  });
  try{
    await page.goto(origin+'/cockpit/manual');
    await page.locator('#manual-token').selectOption('1');
    await page.locator('#manual-model').selectOption('fixture-model');
    assert.equal(await page.locator('#manual-tools option').count(),manual.guides.length);
    const before=calls.length;let cases=0;
    await page.locator('#manual-token-info summary').click();
    assert.equal(await page.locator('#manual-limit-value').innerText(),'¥ 2.56');
    await page.locator('[data-limit-currency="USD"]').click();
    assert.equal(await page.locator('#manual-limit-value').innerText(),'$ 0.35');
    assert.equal(await page.locator('#manual-model').inputValue(),'fixture-model');
    await page.locator('[data-limit-currency="CNY"]').click();
    assert.equal(calls.length,before);
    assert.ok(await page.locator('.manual-limit').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    for(const guide of manual.guides){
      await page.locator('#manual-tools').selectOption(guide.id);
      for(const variant of guide.variants||[{id:''}]){
        if(variant.id)await page.locator('#manual-variant').selectOption(variant.id);
        const targets=guide.id==='cc-switch'?['claude-code','codex']:[undefined];
        for(const target of targets) for(const platform of ['macos','windows','linux']){
          if(target)await page.selectOption('#manual-target',target);
          await page.locator('#manual-platform').selectOption(platform);
          for(const protocol of manual.resolve(guide.id,{variant:variant.id,platform}).protocols){
            await page.locator('#manual-protocol').selectOption(protocol);
            const expected=manual.build(guide.id,{origin,model:'fixture-model',variant:variant.id,platform,protocol,target});
            const tutorial=manual.resolve(guide.id,{variant:variant.id,platform,protocol,target});
            assert.equal(await page.locator('.manual-step-example').count(),expected.length);
            assert.equal(await page.locator('#manual-sources a').count(),tutorial.sources.length,guide.id);
            assert.equal(await page.locator('.manual-step-links a').count(),1+tutorial.steps.filter(s=>s.reference).length,guide.id);
            assert.deepEqual(await page.locator('.manual-screenshot img').evaluateAll(imgs=>imgs.map(i=>i.getAttribute('src'))),
              tutorial.steps.filter(s=>s.image).map(s=>s.image.src),guide.id);
            if(guide.id==='github-copilot'){
              const copy=page.getByRole('button',{name:'复制模型 JSON'});
              assert.ok(await copy.isDisabled(),'no stale model specs on switching protocol');
              const spec=page.locator('.manual-model-spec');
              await spec.locator('[name=contextWindow]').fill('64000');
              await spec.locator('[name=maxOutputTokens]').fill('64000');
              await spec.locator('[name=toolCalling]').selectOption('true');
              await spec.locator('[name=vision]').selectOption('false');
              assert.ok(await copy.isDisabled(),'the output cannot take the whole context');
              await spec.locator('[name=maxOutputTokens]').fill('4096');
              await copy.click();
              const entry=await page.evaluate(()=>JSON.parse(window.fixtureClipboard));
              assert.deepEqual(entry,{...expected[1].copilotModel,contextWindow:64000,maxOutputTokens:4096,toolCalling:true,vision:false});
            }
            assert.equal(await page.locator('.manual-step-example > .manual-copy-actions > button:disabled').count(),0);
            assert.ok(!(await page.locator('body').innerText()).includes(key));
            assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false,`${guide.id}/${platform}/${protocol}: page overflow`);
            cases++;
          }
        }
      }
    }
    assert.equal(cases,129);assert.equal(calls.length,before,'Tool/OS/protocol changes must not request upstream');
    await page.locator('#manual-tools').selectOption('deepseek-harness');
    await page.locator('#manual-protocol').selectOption('responses');
    const fields=page.locator('#manual-example-1 .manual-field-row');
    await fields.filter({has:page.locator('dt',{hasText:'API 地址'})}).getByRole('button').click();
    assert.equal(await page.evaluate(()=>window.fixtureClipboard),origin+'/v1');assert.equal(calls.length,before);
    await fields.filter({has:page.locator('dt',{hasText:'API 密钥'})}).getByRole('button').click();
    await page.waitForFunction(expected=>window.fixtureClipboard===expected,key);
    assert.equal(calls.length,before+1);assert.ok(!(await page.content()).includes(key));
    // Check the actual clipboard payload with independent parsers. Never run
    // a generated command; only the session-local fake clipboard is available.
    async function copyBlock(index){
      await page.evaluate(()=>{window.fixtureClipboard=null;});
      await page.locator('#manual-example-'+index+' > .manual-copy-actions > button').click();
      await page.waitForFunction(()=>typeof window.fixtureClipboard==='string');
      assert(!(await page.content()).includes(key));
      return page.evaluate(()=>window.fixtureClipboard);
    }
    function parse(code,text){
      const result=spawnSync(process.env.COCKPIT_PYTHON||path.join(root,'.venv/bin/python'),
        ['-c','import json,shlex,sys,tomllib; text=sys.stdin.read(); print(json.dumps('+code+'))'],
        {input:text,encoding:'utf8'});
      assert.equal(result.status,0,result.stderr);
      return JSON.parse(result.stdout);
    }
    await page.selectOption('#manual-tools','claude-code');
    await page.selectOption('#manual-variant','cli');
    await page.selectOption('#manual-platform','macos');
    const preview=await page.locator('#manual-example-0').innerText();
    assert(preview.includes("export ANTHROPIC_AUTH_TOKEN='API_KEY'"));
    assert(!preview.includes('unset ANTHROPIC_AUTH_TOKEN'));
    assert.deepEqual(parse('shlex.split(text)',await copyBlock(0)),[
      'unset','ANTHROPIC_API_KEY','export','ANTHROPIC_BASE_URL='+origin,'export','ANTHROPIC_AUTH_TOKEN='+key,
    ]);
    await page.selectOption('#manual-variant','vscode');
    assert(!(await page.locator('#manual-example-0').innerText()).includes('fixture-model'));
    const vars=JSON.parse(await copyBlock(0))['claudeCode.environmentVariables'];
    assert.deepEqual(Object.fromEntries(vars.map(v=>[v.name,v.value])),{
      ANTHROPIC_BASE_URL:origin,ANTHROPIC_AUTH_TOKEN:key,ANTHROPIC_API_KEY:'',
    });
    await page.selectOption('#manual-tools','codex');
    for(const platform of ['windows','linux','macos']){
      await page.selectOption('#manual-platform',platform);
      const count=calls.length,config=parse('tomllib.loads(text)',await copyBlock(0));
      assert.equal(calls.length,count);
      assert.equal(config.model_providers[config.model_provider].base_url,origin+'/v1');
      assert.equal(config.model_providers[config.model_provider].wire_api,'responses');
      assert.equal(config.model_providers[config.model_provider].requires_openai_auth,true);
      assert(!JSON.stringify(config).includes(key));
      assert.deepEqual(JSON.parse(await copyBlock(1)),{auth_mode:'apikey',OPENAI_API_KEY:key});
      assert.equal(calls.length,count+1);
    }
    await page.selectOption('#manual-tools','curl');
    await page.selectOption('#manual-platform','linux');
    for(const [protocol,endpoint] of [['chat','chat/completions'],['responses','responses'],['anthropic','messages']]){
      await page.selectOption('#manual-protocol',protocol);
      const args=parse('shlex.split(text)',await copyBlock(0));
      assert.equal(args[0],'curl');
      assert(args.includes(origin+'/v1/'+endpoint));
      assert(args.includes((protocol==='anthropic'?'x-api-key: ':'Authorization: Bearer ')+key));
      const body=JSON.parse(args[args.indexOf('--data-raw')+1]);
      assert.equal(body.model,'fixture-model');
      assert(protocol==='responses'?body.input:Array.isArray(body.messages));
    }
    await page.selectOption('#manual-tools','github-copilot');
    await page.getByRole('button',{name:'复制 API Key（含 KEY）',exact:true}).click();
    await page.waitForFunction(expected=>window.fixtureClipboard===expected,key);
    assert.ok(!(await page.content()).includes(key));
    const keyReads=calls.filter(call=>call.endsWith('/key')).length;
    assert.equal(keyReads,10); // One each for Harness and Copilot, 2 Claude, 3 Codex, 3 curl.
    async function checkImages(count){
      const shots=page.locator('.manual-screenshot img');
      assert.equal(await shots.count(),count);
      for(const picture of await shots.all()){
        await picture.scrollIntoViewIfNeeded();
        const loaded=await picture.evaluate(async img=>{
          await img.decode();
          const rect=img.getBoundingClientRect();
          return rect.width>0 && rect.height>0 && rect.left>=-1 && rect.right<=innerWidth+1
            && Math.abs(rect.height-rect.width*img.naturalHeight/img.naturalWidth)<2
            && img.naturalWidth===Number(img.getAttribute('width')) && img.naturalHeight===Number(img.getAttribute('height'))
            && img.closest('a').href===img.src && new URL(img.src).origin===location.origin;
        });
        assert(loaded,'reference images fit without distortion and link to the local original');
      }
    }
    await checkImages(2);
    await page.selectOption('#manual-tools','deepseek-harness');
    await checkImages(2);
    await page.selectOption('#manual-tools','cc-switch');
    await page.selectOption('#manual-target','claude-code');
    await page.selectOption('#manual-protocol','responses');
    await checkImages(1);
    await page.selectOption('#manual-target','codex');
    await checkImages(0);
    await page.selectOption('#manual-protocol','anthropic');
    await checkImages(1);
    await page.selectOption('#manual-tools','trae');
    await checkImages(2);
    assert.equal(calls.filter(call=>call.endsWith('/key')).length,keyReads);
    if(process.env.COCKPIT_MANUAL_SCREENSHOTS){
      fs.mkdirSync(process.env.COCKPIT_MANUAL_SCREENSHOTS,{recursive:true});
      await page.evaluate(()=>window.scrollTo(0,0));
      await page.screenshot({path:path.join(process.env.COCKPIT_MANUAL_SCREENSHOTS,`manual-${viewport.width}.png`)});
    }
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({offline:true,width:viewport.width,clients:manual.guides.length,cases,field_copy:true,key_reads:keyReads,parsed_toml:true,parsed_curl:true,no_extra_queries:true,no_overflow:true}));
  }finally{await context.close();}
}
(async()=>{
  const browser=await chromium.launch({headless:true,...(process.env.COCKPIT_BROWSER_EXECUTABLE?{executablePath:process.env.COCKPIT_BROWSER_EXECUTABLE}:{})});
  try{for(const viewport of [{width:1440,height:1100},{width:390,height:900}])await verify(browser,viewport);}
  finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
