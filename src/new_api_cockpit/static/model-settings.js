/* No background polling. An explicit open/save rechecks the selected owner KEY. */
(() => {
  'use strict';
  const names={chat_completions:'Chat Completions',responses:'Responses',anthropic:'Anthropic Messages','image-generation':'图像生成'};
  const pref=id=>document.getElementById('pref-'+id);
  const dialog=document.getElementById('model-preferences');
  const form=document.getElementById('model-preference-form');
  if(!dialog||!form)return;
  window.CockpitModelSettings=(feature,token,model,refresh)=>{
    const open=document.getElementById('model-preferences-open');
    let rows=[],ticket=0,tokenId=0,loading=false;
    const personal=()=>pref('scope').value==='personal';
    const current=()=>rows.find(item=>item.id===pref('model').value);
    const notify=(value='',error=false)=>{
      pref('status').textContent=value;pref('status').classList.toggle('error',error);
    };
    function busy(value){
      loading=value;
      const item=current();
      pref('fields').disabled=value||!item;
      pref('save').disabled=value||!item||item.locked;
      pref('reset').disabled=value||!item||!Object.keys(item[pref('scope').value]||{}).length;
      pref('close').disabled=value&&!!item;
    }
    function option(value,label){return new Option(label,String(value));}
    function field(key,label,values,settings,placeholder=''){
      const row=document.createElement('label');row.textContent=label;
      const input=document.createElement(values?'select':'input');input.name=key;
      if(values){
        input.append(option('','使用默认值'));
        for(const [v,t] of Object.entries(values))input.append(option(v,t));
      }else{
        input.placeholder=placeholder;
        if(key.startsWith('max_')){input.type='number';input.min=1;input.max=key==='max_output_tokens'?32768:2097152;}
      }
      const value=settings[key];
      input.value=Array.isArray(value)?value.join(', '):String(value??'');
      row.append(input);pref('options').append(row);
      return input;
    }
    function render(){
      notify();
      const item=current();
      pref('options').replaceChildren();pref('detected').textContent='';
      busy(false);
      if(!item){notify('当前 KEY 没有可设置的模型。');return;}
      if(item.locked){pref('detected').textContent='此模型已有站点协议或使用限制。';return;}
      const detected=item.detected;
      const settings=item[pref('scope').value]||{};
      const source=detected.length?'自动获取：'+detected.map(id=>names[id]).join('、'):'未提供协议，可在下方补充。';
      const siteDefault=personal()&&Object.keys(item.site).length?' · 已有站点默认配置':'';
      pref('detected').textContent=source+siteDefault;
      const bool={true:'支持',false:'不支持'};
      if(feature==='chat'){
        const choices=detected.length?detected:['chat_completions','responses','anthropic'];
        const protocol=field('protocol','调用协议',Object.fromEntries(choices.map(k=>[k,names[k]])),settings);
        if(choices.length===1){protocol.value=choices[0];protocol.disabled=true;}
        const tools=field('tools','工具调用',bool,settings);
        if(personal()&&item.site.tools===false){tools.value='false';tools.disabled=true;}
        const effort=field('effort','思考参数',{},settings);
        field('max_output_tokens','最大输出 Token',null,settings,'1 – 32768');
        field('max_input_bytes','上下文上限（字节）',null,settings,'1 – 2097152');
        const limit=field('output_token_parameter','输出长度参数',{max_tokens:'max_tokens',max_completion_tokens:'max_completion_tokens'},settings);
        const usage=field('stream_usage','流式返回用量',bool,settings);
        function adapt(){
          const selected=protocol.value||(personal()&&item.site.protocol)||detected[0];
          const levels=selected==='anthropic'?['adaptive']:['none','minimal','low','medium','high','xhigh'];
          effort.replaceChildren(option('','使用默认值'),...levels.map(k=>option(k,k)));
          if(levels.includes(settings.effort))effort.value=settings.effort;
          for(const input of [limit,usage])input.parentElement.hidden=input.disabled=selected!=='chat_completions';
          effort.disabled=!selected;
        }
        protocol.addEventListener('change',adapt);adapt();
      }else{
        const generation=field('generation','文生图',bool,settings);
        if(detected.length){generation.value='true';generation.disabled=true;}
        field('edit','改图',{none:'不支持',unavailable:'基础改图','native-mask':'局部蒙版','reference-only':'参考图引导'},settings);
        field('response','图片返回方式',{b64_json:'请求 Base64',implicit:'上游默认返回 Base64'},settings);
        field('sizes','尺寸（逗号分隔）',null,settings,'1024x1024, 1536x1024');
        field('qualities','质量（逗号分隔）',null,settings,'low, medium, high');
        field('formats','格式（逗号分隔）',null,settings,'png, jpeg, webp');
      }
    }
    async function call(extra={}){
      if(Number(token.value)!==tokenId)throw Error('KEY 已切换，请重新打开。');
      const response=await fetch('/cockpit/api/model-settings',{method:'POST',
        headers:{'Content-Type':'application/json','X-Cockpit-Settings':'1'},
        body:JSON.stringify({feature,token_id:tokenId,...extra}),cache:'no-store',redirect:'error',
        signal:AbortSignal.timeout(30000)});
      const value=await response.json();
      if(!response.ok)throw Error(value.error||'模型设置读取失败。');
      return value;
    }
    async function save(clear){
      const item=current(),stamp=ticket;
      if(!item||loading)return;
      const settings={};
      if(!clear){
        for(const input of pref('options').querySelectorAll('[name]')){
          const v=input.value.trim(),key=input.name;
          if(input.disabled||!v)continue;
          if(['tools','generation','stream_usage'].includes(key))settings[key]=v==='true';
          else if(key.startsWith('max_'))settings[key]=Number(v);
          else if(['qualities','sizes','formats'].includes(key))settings[key]=v.split(/[,，\s]+/).filter(Boolean);
          else settings[key]=v;
        }
      }
      busy(true);notify('正在保存…');
      try{
        await call({model:item.id,scope:pref('scope').value,settings,revision:item.revision});
        if(stamp!==ticket||Number(token.value)!==tokenId)return;
        dialog.close();await refresh(item.id);
      }catch(error){if(stamp===ticket)notify(error.message,true);}
      finally{if(stamp===ticket)busy(false);}
    }
    open.addEventListener('click',async()=>{
      tokenId=Number(token.value);const stamp=++ticket;
      rows=[];pref('scope').value='personal';pref('scope-label').hidden=true;
      pref('model').replaceChildren();pref('options').replaceChildren();pref('detected').textContent='';
      dialog.showModal();busy(true);
      if(!tokenId){notify('请先选择本人 KEY。');return;}
      notify('正在读取可用模型…');
      try{
        const value=await call();
        if(stamp!==ticket)return;
        rows=value.models;
        pref('model').replaceChildren(...rows.map(row=>option(row.id,row.id)));
        if(rows.some(row=>row.id===model.value))pref('model').value=model.value;
        pref('scope-label').hidden=!value.site_editable;
        render();
      }catch(error){if(stamp===ticket){busy(false);notify(error.message,true);}}
    });
    pref('scope').addEventListener('change',render);
    pref('model').addEventListener('change',render);
    pref('close').addEventListener('click',()=>dialog.close());
    pref('reset').addEventListener('click',()=>save(true));
    form.addEventListener('submit',e=>{e.preventDefault();save(false);});
    dialog.addEventListener('cancel',e=>{if(loading&&current())e.preventDefault();});
    dialog.addEventListener('close',()=>{ticket++;rows=[];});
    window.addEventListener('pagehide',()=>{ticket++;dialog.close();});
  };
})();
