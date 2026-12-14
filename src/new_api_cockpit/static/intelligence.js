/* One charged streaming request. No retry, background job or result storage. */
(function(){
  'use strict';
  if(typeof document==='undefined')return;
  const $=id=>document.getElementById(id);if(!$('intelligence-test'))return;
  let models=[],result=null,busy=false,frame=null,ticket=0,controller=null;
  let clock=null,started=0,stage='checking',received=0;
  // Only names this page's preview frames, never an auth or model request ID.
  let previewSequence=0;
  let previewWidth=1280,previewHeight=900,previewGrowths=0;
  function fit(){
    if(!frame||frame.tagName==='IMG')return;
    const box=$('intelligence-preview'),width=box.clientWidth,height=box.clientHeight;
    if(!width||!height)return;
    const scale=Math.min(width/previewWidth,height/previewHeight);
    frame.style.width=previewWidth+'px';frame.style.height=previewHeight+'px';frame.style.transform='scale('+scale+')';
    frame.style.left=(width-previewWidth*scale)/2+'px';frame.style.top=(height-previewHeight*scale)/2+'px';
  }
  if(typeof ResizeObserver==='function')new ResizeObserver(fit).observe($('intelligence-preview'));
  window.addEventListener('resize',fit);document.addEventListener('fullscreenchange',fit);
  window.addEventListener('message',event=>{
    const data=event.data;
    if(!frame||event.source!==frame.contentWindow||!data||data.type!=='cockpit-intelligence-size')return;
    if(![data.width,data.height].every(v=>typeof v==='number'&&Number.isFinite(v)&&v>0&&v<=16384))return;
    // Only dimensions from the current sandbox, never markup or commands.
    // Bound feedback from viewport-dependent CSS; ignore subpixel rounding.
    if(previewGrowths>=8||(data.width<=previewWidth+2&&data.height<=previewHeight+2))return;
    previewGrowths++;
    previewWidth=Math.max(previewWidth,Math.ceil(data.width));previewHeight=Math.max(previewHeight,Math.ceil(data.height));fit();
  });
  const status=(message='',error=false)=>{const node=$('intelligence-status');node.textContent=message;node.hidden=!message;node.className=error?'error':'';};
  function stopClock(){if(clock!==null)clearTimeout(clock);clock=null;}
  function progress(next){
    if(next)stage=next;
    const labels={checking:'正在校验模型',key:'正在准备测试 KEY',waiting:'等待模型响应',thinking:'模型正在思考',generating:'正在生成 HTML 动画'};
    status((labels[stage]||labels.waiting)+(received?' · '+received+' 字符':'')+' · 已用 '+Math.floor((Date.now()-started)/1000)+' 秒');
  }
  function startClock(){
    started=Date.now();stage='checking';received=0;
    const current=ticket;
    function tick(){if(current!==ticket||!busy)return;progress();clock=setTimeout(tick,1000);}
    tick();
  }
  function clear(){
    stopClock();discardText();
    $('intelligence-metrics').hidden=true;$('intelligence-details').open=false;
    $('intelligence-log').replaceChildren();
    for(const name of ['input','output','reasoning','first','speed','price','params'])$('intelligence-'+name).textContent='';
    $('intelligence-currency').hidden=true;
    ticket++;controller?.abort();controller=null;result=null;frame=null;$('intelligence-preview').replaceChildren();$('intelligence-source').textContent='';
    $('intelligence-result').hidden=true;$('intelligence-result-info').textContent='';
    $('intelligence-test').setAttribute('aria-busy','false');
  }

  async function consume(response,onEvent){
    if(!(response.headers?.get('Content-Type')||'').toLowerCase().includes('text/event-stream')){
      let data;try{data=await response.json();}catch{throw new Error('生成请求失败（HTTP '+response.status+'）。');}
      if(!response.ok)throw Object.assign(new Error(data.error||'测试失败。'),{details:data});return data;
    }
    if(!response.ok||!response.body)throw new Error('生成连接不可用。');
    const reader=response.body.getReader(),decoder=new TextDecoder('utf-8',{fatal:true});
    let data=[],type='',skipLF=false,terminal=false,output=null,size=0;
    const fragments=[];
    function fragment(text){
      size+=text.length;
      if(size>8*1024*1024)throw new Error('生成状态超过大小限制。');
      if(text)fragments.push(text);
    }
    function endLine(){
      const line=fragments.join('');fragments.length=0;
      if(!line){
        if(data.length){
          let event;try{event=JSON.parse(data.join('\n'));}catch{throw new Error('生成状态格式无效。');}
          if(!event||event.type!==type)throw new Error('生成状态格式无效。');
          if(type==='error')throw Object.assign(new Error(event.error||'模型生成失败。'),{details:event});
          if(type==='result'){output=event.result;terminal=true;}
          else if(type==='status'||type==='text'||type==='heartbeat'||type==='artifact_ready')onEvent(event);
        }
        data=[];type='';size=0;return;
      }
      const split=line.indexOf(':'),field=split<0?line:line.slice(0,split);
      let value=split<0?'':line.slice(split+1);if(value.startsWith(' '))value=value.slice(1);
      if(field==='data')data.push(value);if(field==='event')type=value;
    }
    try{
      while(!terminal){
        const chunk=await reader.read();
        const text=decoder.decode(chunk.value||new Uint8Array(),{stream:!chunk.done});
        let position=0;
        for(const match of text.matchAll(/[\r\n]/g)){
          const piece=text.slice(position,match.index);
          position=match.index+1;
          if(!piece&&skipLF&&match[0]==='\n'){skipLF=false;continue;}
          skipLF=match[0]==='\r';
          fragment(piece);size++;endLine();
          if(terminal)break;
        }
        if(!terminal&&position<text.length){
          skipLF=false;fragment(text.slice(position));
        }
        if(chunk.done)break;
      }
      if(!terminal||!output)throw new Error('生成连接中断，收到的源码已保留。');
      return output;
    }finally{
      try{await reader.cancel();}catch{}reader.releaseLock();
    }
  }
  const names={openai:'Chat Completions',responses:'Responses',anthropic:'Messages'};
  const protocol=$('intelligence-protocol'),effort=$('intelligence-effort'),budget=$('intelligence-budget');
  const stop=$('intelligence-stop'),start=$('intelligence-start');
  const price=window.CockpitReportCurrency?.create();
  const number=n=>Number.isFinite(n)?n.toLocaleString('zh-CN'):'—';
  const seconds=n=>Number.isFinite(n)?(n/1000).toFixed(2)+' 秒':'—';
  const syncCurrency=price?.bind('drawing',renderPrice);
  let limits={standard:600,deep:900,outputs:[8192,16384,32768,65536],margin:94};
  let currentModel='',pendingText=[],flushTimer=null,sourceNode=null;
  function modelRow(){return models.find(row=>row.model===$('intelligence-model').value);}
  function chosen(){
    const row=modelRow();
    const endpoint=protocol.value==='auto'?row?.endpoint:protocol.value;
    return row?.protocols?.[endpoint]||{};
  }
  function fill(node,pairs,keep){
    const value=keep?node.value:'auto';
    node.replaceChildren(...pairs.map(([id,label])=>{
      const item=document.createElement('option');item.value=id;item.textContent=label;return item;
    }));
    node.value=pairs.some(([id])=>id===value)?value:'auto';
    node.disabled=busy||pairs.length<2;
  }
  function timeLimit(){
    const opts=chosen();
    const level=effort.value==='auto'?opts.efforts?.at(-1):effort.value;
    return ['max','xhigh','high'].includes(level)||Number(budget.value)>16384?limits.deep:limits.standard;
  }
  function timeHint(){
    $('intelligence-deadline').textContent=modelRow()?'单次生成最长 '+Math.ceil(timeLimit()/60)+' 分钟。':'';
  }
  function tokenOptions(keep){
    const cap=chosen().limit;
    const depth=effort.value==='auto'?chosen().efforts?.at(-1):effort.value;
    const count=cap?Math.min(cap,['max','xhigh','high'].includes(depth)?32768:16384):null;
    fill(budget,[['auto',count?'自动 · '+number(count):'上游默认'],
      ...limits.outputs.filter(n=>n<=cap).map(n=>[String(n),number(n)])],keep);
    timeHint();
  }
  function protocolOptions(keep){
    const levels=chosen().efforts||[];
    fill(effort,[
      ['auto',levels.length?'最高 · '+levels.at(-1):'模型默认'],
      ...(levels.length?[['default','模型默认']]:[]),
      ...levels.slice(0,-1).reverse().map(e=>[e,e]),
    ],keep);
    tokenOptions(keep);
  }
  function select(){
    const row=modelRow(),keep=currentModel===row?.model;
    currentModel=row?.model||'';
    $('intelligence-group').value=row?.group||'—';
    start.disabled=busy||!row;
    start.hidden=busy;stop.hidden=!busy;
    fill(protocol,[['auto',row?.endpoint?'自动 · '+names[row.endpoint]:'自动'],
      ...Object.keys(row?.protocols||{}).filter(id=>id!==row.endpoint).map(id=>[id,names[id]||id])],keep);
    protocolOptions(keep);
  }
  function options(){
    const previous=$('intelligence-model').value,search=$('intelligence-search').value.toLowerCase();
    const choices=models.filter(row=>row.model.toLowerCase().includes(search));
    const items=choices.map(row=>{const option=document.createElement('option');option.value=row.model;option.textContent=row.model;return option;});
    if(!items.length){const empty=document.createElement('option');empty.value='';empty.textContent='没有可测试的模型';items.push(empty);}
    $('intelligence-model').replaceChildren(...items);
    $('intelligence-model').value=choices.some(row=>row.model===previous)?previous:choices[0]?.model||'';
    $('intelligence-model').disabled=busy||!choices.length;select();
  }
  function renderPrice(){
    const cost=result?.cost;
    $('intelligence-price').textContent=cost?.status==='confirmed'&&price?price.format(cost.amount_usd,'drawing'):cost?.status==='pending'?'待入账':'—';
  }
  function metrics(data){
    const {usage={},settings={},cost={}}=data;
    if(!data.settings&&!data.usage)return;
    $('intelligence-metrics').hidden=false;
    $('intelligence-input').textContent=number(usage.input_tokens);
    $('intelligence-output').textContent=number(usage.output_tokens);
    $('intelligence-reasoning').textContent=number(usage.reasoning_tokens);
    $('intelligence-first').textContent=seconds(data.first_text_ms);
    $('intelligence-speed').textContent=Number.isFinite(data.tokens_per_second)?number(data.tokens_per_second)+' tok/s':'—';
    $('intelligence-currency').hidden=cost.status!=='confirmed'||!price;
    if(price){price.configure(cost.currency_display);syncCurrency();}renderPrice();
    const params=[names[settings.endpoint||data.endpoint],settings.effort?'请求档位 '+settings.effort:'模型默认',
      settings.max_tokens?'上限 '+number(settings.max_tokens)+' Token':'上游默认上限'];
    if(cost.reported_effort&&cost.reported_effort!==settings.effort)params.push('网关记录 '+cost.reported_effort);
    if(data.stop_reason)params.push(data.stop_reason);
    $('intelligence-params').textContent=params.filter(Boolean).join(' · ');
    const log=$('intelligence-log');log.replaceChildren();
    for(const [k,value] of [
      ['请求 ID',data.request_id],['渠道 ID',cost.channel_id??data.channel_id],
      ['用量来源',usage.source==='log'?'New API 消费日志':usage.source==='response'?'模型响应':'未返回'],
      ['首个有效事件',seconds(data.first_event_ms)],['正文结束',seconds(data.last_text_ms)],
      ['生成用时',seconds(data.generation_ms)],['含收尾用时',seconds(data.elapsed_ms)],
      ['网关记录的思考档位',cost.reported_effort],['响应体',Number.isFinite(data.wire_bytes)?number(data.wire_bytes)+' 字节':null],
      ['停止原因',data.stop_reason||data.code],['收尾状态',data.tail_warning],
      ['作品',({svg:'独立 SVG',html:'HTML 文档',unavailable:'无完整预览',oversized:'正文过大'})[data.artifact_status]],
    ]){
      if(value==null)continue;
      const term=document.createElement('dt'),detail=document.createElement('dd');
      term.textContent=k;detail.textContent=String(value);log.append(term,detail);
    }
  }
  function discardText(){
    if(flushTimer!==null)clearTimeout(flushTimer);
    flushTimer=null;pendingText=[];sourceNode=null;
  }
  function flush(){
    if(flushTimer!==null)clearTimeout(flushTimer);
    flushTimer=null;
    if(!pendingText.length)return;
    const part=pendingText.join('');pendingText=[];
    sourceNode.appendData(part);
    progress('generating');
  }
  function appendText(text,model){
    if(!sourceNode){
      sourceNode=document.createTextNode('');
      $('intelligence-source').replaceChildren(sourceNode);
    }
    if(!received&&!text.trim()){
      sourceNode.appendData(text);
      return;
    }
    const first=received===0;
    received+=Array.from(text).length;
    pendingText.push(text);
    if(first){
      $('intelligence-result').hidden=false;
      $('intelligence-result-info').textContent=model+' · 生成中';
      tab(true);flush();
    }else if(flushTimer===null)flushTimer=setTimeout(flush,75);
  }
  function buttons(allowed){
    for(const id of ['intelligence-effect','intelligence-replay','intelligence-fullscreen'])$(id).disabled=!allowed;
  }
  function tab(source){
    $('intelligence-preview').hidden=source;$('intelligence-source').hidden=!source;
    $('intelligence-effect').setAttribute('aria-pressed',String(!source));$('intelligence-source-button').setAttribute('aria-pressed',String(source));
    if(!source)fit();
  }
  async function preview(){
    const current=ticket,html=result?.html,svg=result?.svg;if(!html)return;
    // Generation may outlast the access token. Refresh before the form POST,
    // without replaying inference or accepting a different login account.
    await window.CockpitAuth.ensure();if(current!==ticket||result?.html!==html)return;
    if(svg){
      // Image mode cannot execute SVG scripts or load external resources. Keep
      // model markup out of the parent DOM, URLs sent to the server and files.
      const image=document.createElement('img');image.alt='鹈鹕骑车测试生成的 SVG';image.referrerPolicy='no-referrer';
      frame=image;$('intelligence-preview').replaceChildren(image);
      image.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg);
      try{await image.decode();}catch{if(current===ticket)throw new Error('SVG 预览加载失败，源码已保留。');return;}
      if(current===ticket&&frame===image)tab(false);return;
    }
    frame=document.createElement('iframe');frame.name='cockpit-pelican-'+(++previewSequence);frame.title='鹈鹕骑车 · HTML 动画预览';
    frame.setAttribute('sandbox','allow-scripts');frame.referrerPolicy='no-referrer';
    previewWidth=1280;previewHeight=900;previewGrowths=0;
    $('intelligence-preview').replaceChildren(frame);
    // POST the current in-memory document into the frame. It has a separate
    // HTTP CSP, including sandbox, even when opened outside this iframe.
    const form=document.createElement('form');form.method='POST';form.action='/cockpit/api/intelligence/preview';form.target=frame.name;form.hidden=true;
    const fields={html,session_id:document.querySelector('meta[name="cockpit-session"]')?.content||''};
    for(const [name,value] of Object.entries(fields)){const input=document.createElement('input');input.type='hidden';input.name=name;input.value=value;form.append(input);}
    document.body.append(form);form.submit();form.remove();tab(false);
  }
  async function load(){
    try{
      const response=await fetch('/cockpit/api/intelligence/models',{signal:AbortSignal.timeout(20000)}),data=await response.json();
      if(!response.ok)throw new Error(data.error||'模型列表读取失败');
      models=data.rows||[];limits=data.limits||limits;options();if(!models.length)status('当前用户没有可测试的文本模型。');
    }catch(error){status(error.message,true);$('intelligence-model').replaceChildren();$('intelligence-model').disabled=true;}
  }
  $('intelligence-search').addEventListener('input',options);
  $('intelligence-model').addEventListener('change',select);
  protocol.addEventListener('change',()=>protocolOptions(false));
  effort.addEventListener('change',()=>tokenOptions(true));
  budget.addEventListener('change',timeHint);
  stop.addEventListener('click',()=>{
    if(!busy||stop.disabled)return;
    stop.disabled=true;
    controller?.abort();
  });
  $('intelligence-test').addEventListener('submit',async event=>{
    event.preventDefault();if(busy||!modelRow())return;
    const model=modelRow().model,body={model};
    if(protocol.value!=='auto')body.protocol=protocol.value;
    if(effort.value!=='auto')body.effort=effort.value;
    if(budget.value!=='auto')body.max_tokens=Number(budget.value);
    busy=true;clear();select();stop.disabled=false;
    $('intelligence-model').disabled=true;$('intelligence-search').disabled=true;
    const current=ticket;controller=new AbortController();
    const local=controller,signal=local.signal;
    let watchdog,timedOut=false;
    function arm(seconds){
      clearTimeout(watchdog);
      watchdog=setTimeout(()=>{timedOut=true;local.abort();},(seconds+limits.margin)*1000);
    }
    signal.addEventListener('abort',()=>clearTimeout(watchdog),{once:true});
    // The server rechecks the actual route and profile just before dispatch.
    arm(limits.deep);
    $('intelligence-test').setAttribute('aria-busy','true');
    buttons(false);startClock();
    let rendering=null,renderError='';
    function showDrawing(data){
      result=data;buttons(Boolean(data.html));
      if(!data.html){tab(true);return;}
      if(!rendering)rendering=preview().catch(error=>{
        if(current!==ticket)return;
        renderError=error.message;tab(true);status(renderError,true);
      });
    }
    try{
      const response=await fetch('/cockpit/api/intelligence/test',{method:'POST',headers:{'Content-Type':'application/json','Accept':'text/event-stream','X-Intelligence-Request':'1'},body:JSON.stringify(body),signal});
      const data=await consume(response,event=>{
        if(current!==ticket||signal.aborted)return;
        if(event.type==='status'){
          if(event.settings?.timeout_seconds>0)arm(event.settings.timeout_seconds);
          flush();
          progress(event.stage);
        }
        if(event.type==='text'&&typeof event.text==='string')appendText(event.text,model);
        if(event.type==='artifact_ready'){
          flush();stopClock();stop.disabled=true;
          $('intelligence-result').hidden=false;
          $('intelligence-result-info').textContent=model+' · 正在核对用量';
          status(event.warning||'已收到作品，正在核对用量。',Boolean(event.warning));
          showDrawing(event);
        }
      });
      if(current!==ticket)return;
      if(signal.aborted)throw new Error('已停止生成。');
      stopClock();discardText();stop.disabled=true;
      $('intelligence-source').textContent=data.source||'';$('intelligence-result').hidden=false;
      $('intelligence-result-info').textContent=[data.model,data.group,({html:'HTML 预览',svg:'独立 SVG，未返回 HTML'})[data.artifact_status],seconds(data.elapsed_ms)].filter(Boolean).join(' · ');
      showDrawing(data);metrics(data);
      if(rendering)await rendering;
      if(current===ticket)status(renderError||data.warning||'生成完成。',Boolean(renderError||data.warning));
    }catch(error){if(current===ticket){
      flush();stopClock();
      if(error.details?.usage){
        result=error.details;$('intelligence-result').hidden=false;
        metrics(error.details);
      }
      $('intelligence-result-info').textContent=result?.html?model+' · 收尾中断':received?model+' · 未完成':'';
      const message=timedOut||error.name==='TimeoutError'?'等待超时，收到的源码已保留。':
        signal.aborted?'已停止生成，已产生的用量以网关记录为准。':error.message;
      status(message,true);
    }}
    finally{
      clearTimeout(watchdog);
      if(current===ticket){
        discardText();stopClock();busy=false;controller=null;
        $('intelligence-test').setAttribute('aria-busy','false');
        $('intelligence-search').disabled=false;options();
      }
    }
  });
  $('intelligence-effect').addEventListener('click',()=>tab(false));$('intelligence-source-button').addEventListener('click',()=>tab(true));
  $('intelligence-replay').addEventListener('click',()=>preview().catch(error=>status(error.message,true)));
  $('intelligence-fullscreen').addEventListener('click',async()=>{try{if(frame)await $('intelligence-preview').requestFullscreen();}catch{status('浏览器不允许全屏，请在当前页面查看。',true);}});
  // Back/forward cache must not become an accidental result history.
  window.addEventListener('pagehide',()=>{clear();busy=false;$('intelligence-search').disabled=false;options();});
  window.addEventListener('pageshow',event=>{if(event.persisted){clear();status();options();}});
  load();
})();
