(function(root){
  'use strict';
  const states={preview:'待确认',running:'执行中',completed:'全部成功',partial:'部分完成',cancelled:'已取消',sending:'请求中（中断需核对）',success:'成功',failed:'失败',unknown:'结果不明确',conflict:'配置冲突'};
  const tokenStates={1:'启用',2:'禁用',3:'已过期',4:'额度耗尽'};
  function groupName(value){return value===''?'跟随用户组':value==='auto'?'自动分组':value||'—';}
  function keywordMatch(label,term){return String(label).toLowerCase().includes(String(term).toLowerCase());}
  function groupChange(group){return {group};}
  function groupChoices(groups){return [...new Set(['','auto',...groups])];}
  function expiryInput(seconds){
    if(seconds===-1||seconds==null)return '';
    const date=new Date((seconds+8*3600)*1000);
    return Number.isNaN(date.getTime())?'':date.toISOString().slice(0,19);
  }
  function expirySeconds(value){
    if(value==='')return -1;
    const full=value.length===16?value+':00':value;
    const seconds=Date.parse(full+'+08:00')/1000;
    if(!Number.isSafeInteger(seconds)||seconds<0||expiryInput(seconds)!==full){
      throw new Error('请填写有效的北京时间，或留空表示永不过期。');
    }
    return seconds;
  }
  function safeHistory(value){const copy={...value};for(const key of ['password','password_confirm','key','access_token'])delete copy[key];return copy;}
  const helpers={groupName,keywordMatch,groupChange,groupChoices,safeHistory};
  if(typeof module!=='undefined'&&module.exports)module.exports=helpers;
  if(typeof document==='undefined')return;
  const $=id=>document.getElementById(id);
  const el=(tag,text,className)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=String(text);if(className)n.className=className;return n;};
  let page=1,total=0,totalKeys=0,rows=[],selected=new Set(),allFiltered=false,userId=null,queryVersion=0,preview=null,running=false,edit=null;
  let pendingGroupChange=null,groupSaving=false,managementWritable=false;
  let operatorId=null,previewVersion=0,editVersion=0;
  const status=(message,error=false)=>{$('management-status').textContent=message;$('management-status').classList.toggle('error',error);};
  async function api(path,body){const init=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Management-Action':'confirm'},body:JSON.stringify(body)};let response;try{response=await fetch('/cockpit/api/keys/'+path,init);}catch{throw new Error('连接中断；已提交的修改可能成功，请核对操作记录，不要重复提交。');}let data;try{data=await response.json();}catch{throw new Error('响应无法读取，请核对实际结果，不要重复提交。');}if(!response.ok)throw new Error(data.error||'请求失败，请核对结果。');return data;}
  const checked=id=>Array.from($(id).querySelectorAll('input[type=checkbox]:checked')).map(n=>n.value);
  function filters(){const ug=checked('user-group-options'),tg=checked('token-group-options');return {page,page_size:50,search:$('management-keyword').value,user_statuses:checked('user-status-options').map(Number),user_groups:ug.length?ug:null,token_groups:tg.length?tg:null,token_statuses:checked('token-status-options').map(Number),...(userId===null?{}:{user_id:userId})};}
  function invalidatePreview(){
    previewVersion++;
    if(preview&&$('batch-dialog').open)$('batch-dialog').close();
    preview=null;
    $('batch-apply').disabled=true;
    $('batch-preview').disabled=running||!managementWritable||!operatorId;
  }
  function invalidate(){
    invalidatePreview();selected.clear();allFiltered=false;selectionLabel();
    if($('key-group-dialog').open&&!groupSaving)$('key-group-dialog').close();
  }
  function selectionLabel(){$('token-selection-count').textContent=allFiltered?`已选全部筛选结果（${totalKeys} 个 KEY）`:`已选 ${selected.size} 个 KEY`;}
  function time(value,epoch=false){if(value===-1||value===null||value===undefined)return '永不过期';const d=new Date(epoch?Number(value)*1000:value);return Number.isNaN(d.valueOf())?'—':d.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});}
  function actionButton(label,callback,danger=false){
    const icons={'详情':'info','编辑':'pencil','额度':'wallet','查看 / 复制':'eye','启用':'power','禁用':'power-off','删除':'trash-2'};
    const icon=icons[label],n=el('button',label,(icon?'action-icon':'button-small')+(danger?' danger':''));n.type='button';
    if(icon){n.dataset.icon=icon;n.setAttribute('aria-label',label);n.title=label;}
    n.addEventListener('click',()=>Promise.resolve(callback()).catch(e=>status(e.message,true)));return n;
  }
  function cell(tr,value,className){const n=el('td',value,className);tr.append(n);return n;}
  const currency=window.CockpitReportCurrency;
  let settings=null;
  const keyAmounts=new Map();
  const syncCurrency=currency.bind('detail',updateAmounts);
  function updateAmounts(){
    const suffix=settings?`（${currency.unit}）`:'';
    const headers=$('management-head').firstChild.children;
    headers[7].textContent='KEY 剩余额度'+suffix;
    headers[8].textContent='KEY 已用额度'+suffix;
    for(const [node,usd] of keyAmounts)node.textContent=settings?currency.format(usd,'detail',false):'—';
  }
  async function query(){
    if(!operatorId)return;
    editVersion++;
    const seq=++queryVersion;try{status('正在读取…');const data=await api('query/grouped',filters());if(seq!==queryVersion)return;rows=data.rows;total=data.total;totalKeys=data.total_keys;
    settings=data.currency_display;
    currency.configure(settings);syncCurrency();$('key-list-currency').hidden=!settings;
    render();$('page-info').textContent=`第 ${page} 页 / ${Math.max(1,Math.ceil(total/50))} 页，共 ${total} 个用户 / ${totalKeys} 个 KEY（按用户分页）`;$('page-prev').disabled=page===1;$('page-next').disabled=page*50>=total;selectionLabel();status(!settings?'站点每美元额度无效，无法换算 KEY 限额。':currency.rate===null?'站点汇率无效，KEY 限额仅显示 USD。':'列表已更新；KEY 只显示脱敏信息。',!settings);}catch(e){if(seq===queryVersion)status(e.message,true);}}
  const visibleTokens=()=>rows.flatMap(user=>user.tokens);
  function keyGroupPicker(row,user){
    const picker=el('details',undefined,'key-group-picker');
    const trigger=el('summary',groupName(row.token_group),'key-group-trigger');
    trigger.title='点击切换分组';
    trigger.setAttribute('aria-label',`切换 KEY ${row.id} 的分组（${groupName(row.token_group)}）`);
    const menu=el('div',undefined,'key-group-menu');menu.setAttribute('role','group');menu.setAttribute('aria-label','选择目标 KEY 分组');
    picker.append(trigger,menu);let version=0;
    trigger.addEventListener('click',event=>{if(running||groupSaving)event.preventDefault();});
    function position(){
      const rect=trigger.getBoundingClientRect(),width=Math.min(280,window.innerWidth-16);
      const below=window.innerHeight-rect.bottom-8,above=rect.top-8,up=below<160&&above>below;
      menu.style.width=width+'px';menu.style.left=Math.max(8,Math.min(rect.left,window.innerWidth-width-8))+'px';
      menu.style.top=up?'auto':Math.max(8,rect.bottom+6)+'px';menu.style.bottom=up?Math.max(8,window.innerHeight-rect.top+6)+'px':'auto';
      menu.style.maxHeight=Math.max(0,Math.min(320,(up?above:below)-6))+'px';
    }
    picker.addEventListener('toggle',async()=>{
      const seq=++version;if(!picker.open)return;
      menu.replaceChildren(el('p','正在读取可用分组…','hint'));position();
      try{
        const data=await api(row.id+'/groups');
        if(seq!==version||!picker.open||!picker.isConnected)return;
        if(data.user_status!==1){menu.replaceChildren(el('p','所属用户已禁用，不能更改 KEY 分组。','error'));return;}
        if(!managementWritable){menu.replaceChildren(el('p','未配置监控数据库，只可查询，不能保存分组修改。','error'));return;}
        menu.replaceChildren(el('p','当前分组：'+groupName(data.group),'hint'));
        const search=el('input');search.type='search';search.autocomplete='off';search.placeholder='输入关键词筛选分组';search.setAttribute('aria-label','筛选目标 KEY 分组');menu.append(search);
        const options=[];
        for(const group of groupChoices(data.available_groups)){
          const button=el('button',groupName(group),'key-group-option');button.type='button';button.dataset.group=group;button.disabled=group===data.group;
          if(button.disabled){button.classList.add('is-current');button.title='当前分组';}
          button.addEventListener('click',()=>{
            if(running||groupSaving||group===data.group)return;
            picker.open=false;pendingGroupChange={id:row.id,group,trigger,submitted:false};
            $('key-group-summary').textContent=`用户 ${user.username} · KEY ${row.name||'（未命名）'}（ID ${row.id}，${row.masked_key}）\n${groupName(data.group)} → ${groupName(group)}`;
            $('key-group-error').textContent='';$('key-group-save').disabled=false;$('key-group-cancel').disabled=false;
            $('key-group-dialog').showModal();$('key-group-cancel').focus();
          });
          menu.append(button);options.push(button);
        }
        const empty=el('p','没有匹配的分组。','hint');empty.hidden=true;menu.append(empty);
        search.addEventListener('input',()=>{for(const button of options)button.hidden=!keywordMatch(button.textContent,search.value);empty.hidden=options.some(button=>!button.hidden);});
        search.focus();
      }catch(error){if(seq===version&&picker.open&&picker.isConnected)menu.replaceChildren(el('p',error.message,'error'));}
    });
    return picker;
  }
  function userCell(tr,user,count){
    const owner=cell(tr,'','user-cell');owner.rowSpan=count;
    owner.append(el('strong',user.username,'user-name'));
    if(user.display_name)owner.append(el('span',user.display_name,'display-name'));
    owner.append(el('span',`ID ${user.id} · ${user.status===1?'启用':'禁用'} · 用户组：${user.user_group||'—'}`,'user-meta'));
    owner.append(el('span',`KEY：${user.tokens.length} 个匹配结果`,'user-meta'));
    const actions=el('div',undefined,'user-actions');
    actions.append(actionButton('新增 KEY',()=>openEdit(user.id,'create')));
    owner.append(actions);return owner;
  }
  function render(){
    keyAmounts.clear();
    const columns=['用户','选择','KEY ID','KEY 名称','KEY','分组','KEY 状态','KEY 剩余额度','KEY 已用额度','到期时间（北京时间）','KEY 操作'];
    const head=el('tr');for(const text of columns)head.append(el('th',text));
    const pageKeys=visibleTokens();const checkbox=el('input');checkbox.type='checkbox';checkbox.setAttribute('aria-label','选择本页用户下的 KEY');checkbox.disabled=pageKeys.length===0;checkbox.checked=pageKeys.length>0&&(allFiltered||pageKeys.every(r=>selected.has(r.id)));
    checkbox.addEventListener('change',()=>{invalidatePreview();allFiltered=false;for(const row of pageKeys){if(checkbox.checked)selected.add(row.id);else selected.delete(row.id);}render();selectionLabel();});head.children[1].replaceChildren(checkbox);
    $('management-head').replaceChildren(head);const fragment=document.createDocumentFragment();
    for(const user of rows){
      const keys=user.tokens.length?user.tokens:[null];
      keys.forEach((row,index)=>{
        const tr=el('tr',undefined,index===0?'user-group-start':'');tr.dataset.userId=user.id;
        if(index===0)userCell(tr,user,keys.length);
        if(!row){const empty=cell(tr,'暂无 KEY','empty-key');empty.colSpan=columns.length-1;fragment.append(tr);return;}
        const n=el('input');n.type='checkbox';n.checked=allFiltered||selected.has(row.id);n.setAttribute('aria-label',`选择 ${user.username} 的 KEY ${row.id}`);
        n.addEventListener('change',()=>{invalidatePreview();if(allFiltered){allFiltered=false;selected=new Set(visibleTokens().map(r=>r.id));}if(n.checked)selected.add(row.id);else selected.delete(row.id);selectionLabel();});cell(tr,'').append(n);
        cell(tr,row.id);cell(tr,row.name);cell(tr,row.masked_key);cell(tr,'','user-group').append(keyGroupPicker(row,user));cell(tr,tokenStates[row.effective_status]||'未知状态',row.effective_status===1?'status-enabled':'status-disabled');
        if(row.unlimited_quota)cell(tr,'无限额度','money');
        else keyAmounts.set(cell(tr,'','money'),row.remain_quota_usd);
        keyAmounts.set(cell(tr,'','money'),row.used_quota_usd);
        cell(tr,time(row.expired_time,true));
        const actions=cell(tr,'','row-actions');actions.append(actionButton('详情',()=>showTokenInfo(row)),actionButton('编辑',()=>openEdit(row.id,'edit')),actionButton('额度',()=>openEdit(row.id,'quota')),actionButton('查看 / 复制',()=>reveal(row.id)),actionButton(row.status===2?'启用':'禁用',()=>simpleAction('token',row.id,row.status===2?'enable':'disable')),actionButton('删除',()=>simpleAction('token',row.id,'delete'),true));
        fragment.append(tr);
      });
    }
    if(!rows.length){const tr=el('tr');const empty=cell(tr,'没有符合筛选条件的用户或 KEY。','empty-key');empty.colSpan=columns.length;fragment.append(tr);}
    $('management-rows').replaceChildren(fragment);updateAmounts();
  }
  function showTokenInfo(row){$('token-info').replaceChildren();for(const [label,value] of [['KEY ID',row.id],['名称',row.name],['所属用户',row.username+'（ID '+row.user_id+'）'],['KEY 分组',groupName(row.token_group)],['创建时间',time(row.created_time,true)],['最近访问时间',time(row.accessed_time,true)],['到期时间',time(row.expired_time,true)],['模型限制',row.model_limits_enabled?row.model_limits||'空列表':'未启用'],['IP 限制',row.allow_ips||'不限制'],['跨组重试',row.cross_group_retry?'开启':'关闭']])$('token-info').append(el('dt',label),el('dd',value));$('token-info-dialog').showModal();}
  function groupPicker(id,groups){const wrap=$(id);wrap.replaceChildren();const search=el('input');search.type='search';search.placeholder='输入关键词筛选选项';search.setAttribute('aria-label','筛选分组选项');wrap.append(search);const labels=[];for(const group of groups){const label=el('label');const input=el('input');input.type='checkbox';input.value=group;label.append(input,el('span',groupName(group)));input.addEventListener('change',()=>{page=1;invalidate();query();});wrap.append(label);labels.push([label,groupName(group)]);}search.addEventListener('input',()=>{for(const [label,name] of labels)label.hidden=!keywordMatch(name,search.value);});}
  function selectOptions(node,values,value,includeInherited=true){node.replaceChildren();for(const name of [...(includeInherited?['','auto']:[]),...values.filter(v=>v!==''&&v!=='auto')]){const option=el('option',groupName(name));option.value=name;node.append(option);}if(value!==undefined){if(!Array.from(node.options).some(o=>o.value===value)){const option=el('option',value+'（当前配置）');option.value=value;node.append(option);}node.value=value;}}
  function field(name,label,value,type='text',full=false){const wrap=el('label',label,full?'full':'');const input=el(type==='textarea'?'textarea':type==='select'?'select':'input');input.name=name;if(type!=='textarea'&&type!=='select')input.type=type;if(type==='checkbox'){input.checked=Boolean(value);wrap.classList.add('check');}else input.value=value??'';if(type==='number'){input.step=name==='amount'?'any':'1';input.min=name==='amount'?'0':'1';}input.autocomplete='off';wrap.append(input);$('edit-fields').append(wrap);return input;}
  function amountFields(mode,creating){
    const amount=field('amount',creating?'有限剩余额度':'金额',creating?'0':'','number');
    const unit=field('currency','限额币种','','select');
    currency.inputUnits(unit,edit.settings);
    function sync(){
      const unlimited=creating?mode.checked:mode.value==='unlimited';
      amount.disabled=unlimited;
      amount.required=!unlimited;
      unit.disabled=unlimited||!edit.settings;
    }
    unit.addEventListener('change',()=>{amount.value='';});
    mode.addEventListener('change',()=>{amount.value='';sync();});
    sync();
  }
  function editValues(){
    const values={};
    for(const field of $('edit-fields').querySelectorAll('[name]')){
      if(!field.disabled)values[field.name]=field.type==='checkbox'?field.checked:field.value;
    }
    return values;
  }
  async function openEdit(id,action){
    const version=++editVersion;
    const creating=action==='create';
    const initial=creating?{group:'',expired_time:-1,available_groups:window.managementGroups}:await api(id);
    if(version!==editVersion||!operatorId)return;
    edit={id,action,settings};
    $('edit-title').textContent=creating?'新增 KEY':action==='quota'?'修改 KEY 剩余额度':'编辑 KEY';
    $('edit-fields').replaceChildren();$('edit-error').textContent='';
    if(action==='quota'){
      const mode=field('mode','操作','','select');
      for(const [value,label] of [['set','设置有限剩余额度'],['add','增加剩余额度（非原子）'],['subtract','减少剩余额度（非原子）'],['unlimited','设为无限额度']]){
        const option=el('option',label);option.value=value;mode.append(option);
      }
      mode.value='set';amountFields(mode,false);
    }else{
      if(creating)field('user_id','所属用户 ID',id||userId||'','number');
      field('name','KEY 名称',initial.name||'');
      selectOptions(field('group','KEY 分组','','select'),initial.available_groups||[],initial.group);
      const expiry=field('expired_time','到期时间（北京时间，留空永不过期）','','datetime-local');
      expiry.step='1';expiry.value=expiryInput(initial.expired_time);
      field('model_limits_enabled','启用模型限制',initial.model_limits_enabled,'checkbox');
      field('model_limits','允许模型（英文逗号分隔）',initial.model_limits||'','textarea',true);
      field('allow_ips','允许 IP（每行一个，留空不限制）',initial.allow_ips||'','textarea',true);
      field('cross_group_retry','自动分组跨组重试',initial.cross_group_retry,'checkbox');
      field('auto_groups','自动分组范围（英文逗号分隔，留空跟随全局）',(initial.auto_groups||[]).join(','),'text',true);
      if(creating)amountFields(field('unlimited_quota','无限额度',false,'checkbox'),true);
      // Compare against what the browser rendered (e.g. normalized newlines), not the raw API fields.
      else edit.initial=editValues();
    }
    $('edit-warning').textContent='改组、编辑或额度调整前请暂停该 KEY 的并发调用。New API 为覆盖更新，不保证与并发消费原子执行；不会给用户账户充值。';
    $('edit-dialog').showModal();
  }
  $('edit-form').addEventListener('submit',async event=>{
    event.preventDefault();
    if(!edit||$('edit-save').disabled||!operatorId)return;
    const {action,initial,settings:quote}=edit;
    let id=edit.id;
    const changes=editValues();
    if(action==='edit'){
      for(const name of Object.keys(changes))if(changes[name]===initial[name])delete changes[name];
      if(!Object.keys(changes).length){$('edit-dialog').close();return;}
    }
    if('amount' in changes){
      if(!quote||!changes.currency||changes.amount===''){
        $('edit-error').textContent='请检查站点额度设置并填写金额。';return;
      }
      const {quota_per_unit,usd_cny_rate}=quote;
      changes.quote={quota_per_unit,usd_cny_rate};
    }
    if(action==='create'){id=Number(changes.user_id);delete changes.user_id;}
    $('edit-save').disabled=true;
    try{
      if('expired_time' in changes)changes.expired_time=expirySeconds(changes.expired_time);
      if('auto_groups' in changes)changes.auto_groups=changes.auto_groups.split(',').map(v=>v.trim()).filter(Boolean);
      await api(id+'/action',{action,changes});
      $('edit-dialog').close();invalidate();await query();status('修改已提交，请以刷新后的实际数据为准。');
    }catch(e){$('edit-error').textContent=e.message;}
    finally{$('edit-save').disabled=false;}
  });
  $('key-group-form').addEventListener('submit',async event=>{
    event.preventDefault();if(!pendingGroupChange||pendingGroupChange.submitted||groupSaving)return;
    const change=pendingGroupChange;change.submitted=true;groupSaving=true;$('key-group-save').disabled=true;$('key-group-cancel').disabled=true;
    try{
      await api(change.id+'/action',{action:'group',changes:groupChange(change.group)});
      $('key-group-dialog').close();invalidate();await query();status('KEY 分组修改已提交，请以刷新后的实际数据为准。');
    }catch(error){$('key-group-error').textContent=error.message+' 请关闭窗口并刷新核对；此窗口不会重复发送修改。';}
    finally{groupSaving=false;$('key-group-cancel').disabled=false;}
  });
  $('key-group-dialog').addEventListener('cancel',event=>{if(groupSaving)event.preventDefault();});
  $('key-group-dialog').addEventListener('close',()=>{const trigger=pendingGroupChange?.trigger;pendingGroupChange=null;$('key-group-error').textContent='';if(trigger?.isConnected)trigger.focus();});
  const closeKeyMenus=event=>{for(const picker of document.querySelectorAll('.key-group-picker[open]'))if(!event.target||!picker.contains(event.target))picker.open=false;};
  window.addEventListener('scroll',closeKeyMenus,true);window.addEventListener('resize',()=>closeKeyMenus({}));
  async function simpleAction(kind,id,action){if(!confirm(`确认${{enable:'启用',disable:'禁用',delete:'删除'}[action]} ${kind==='user'?'用户':'KEY'} ID ${id}？`))return;if(action==='delete'&&!confirm('删除可能不可恢复。用户删除会影响其关联 KEY，确认继续？'))return;await api(id+'/action',{action,changes:{}});invalidate();await query();}
  async function reveal(id){if(!confirm('查看完整 KEY 属于敏感操作，确认继续？'))return;const data=await api(id+'/action',{action:'reveal',changes:{}});$('revealed-key').value=data.result.key;$('revealed-key').type='password';$('reveal-dialog').showModal();}
  $('reveal-dialog').addEventListener('close',()=>{$('revealed-key').value='';$('revealed-key').type='password';});$('show-key').addEventListener('click',()=>{$('revealed-key').type=$('revealed-key').type==='password'?'text':'password';});$('copy-key').addEventListener('click',async()=>{try{await navigator.clipboard.writeText($('revealed-key').value);status('已复制 KEY，请注意保密。');}catch{status('浏览器不允许复制，请手动复制。',true);}});
  function validatePreview(plan,request,ids){
    const valid=plan && plan.operator_id===operatorId && plan.target_group===request.target_group &&
      plan.all_filtered===request.all_filtered && typeof plan.operation_id==='string' && plan.operation_id &&
      Number.isSafeInteger(plan.count) && plan.count>0 && (!ids||plan.count===ids.size) &&
      Array.isArray(plan.rows) && plan.rows.length===Math.min(plan.count,100) &&
      plan.preview_truncated===(plan.count>100) &&
      plan.rows.every(row=>Number.isSafeInteger(row.id) && row.id>0 &&
        row.after_group===plan.target_group && (!ids||ids.has(row.id))) &&
      new Set(plan.rows.map(row=>row.id)).size===plan.rows.length;
    if(!valid)throw new Error('改组预览与当前选择不一致，请刷新后重新预览。');
  }
  $('batch-preview').addEventListener('click',async()=>{
    if(running||!operatorId||!managementWritable||$('batch-preview').disabled)return;
    const version=++previewVersion;
    const ids=allFiltered?null:new Set(selected);
    if(ids&&!ids.size){status('请至少选择一个 KEY。',true);return;}
    const request={target_group:$('batch-target-group').value,all_filtered:allFiltered,
      ...(ids?{token_ids:[...ids]}:{filters:filters()})};
    $('batch-preview').disabled=true;
    try{
      const plan=await api('groups/preview',request);
      if(version!==previewVersion)return;
      validatePreview(plan,request,ids);
      const scope=plan.all_filtered?'全部筛选结果':'手动选择';
      $('batch-summary').textContent=scope+'：将 '+plan.count+' 个 KEY 改为 '+groupName(plan.target_group)+'。'+
        (plan.preview_truncated?'仅展示前 100 个，确认后按完整名单执行。':'');
      $('batch-rows').replaceChildren();
      for(const row of plan.rows){
        const tr=el('tr');
        for(const value of [row.id,row.username,groupName(row.before_group),groupName(row.after_group),'待执行'])cell(tr,value);
        tr.dataset.id=row.id;$('batch-rows').append(tr);
      }
      $('batch-progress').textContent='预览有效期 15 分钟；确认后才执行。';
      $('batch-dialog').showModal();
      const expected=ids||(!plan.preview_truncated?new Set(plan.rows.map(row=>row.id)):null);
      preview={version,operationId:plan.operation_id,count:plan.count,ids:expected};
      $('batch-apply').disabled=false;
    }catch(e){if(version===previewVersion)status(e.message,true);}
    finally{if(version===previewVersion)$('batch-preview').disabled=false;}
  });
  $('batch-apply').addEventListener('click',async()=>{
    if(!preview||running||!$('batch-dialog').open)return;
    const {version,operationId,count,ids}=preview;
    preview=null;running=true;
    $('batch-preview').disabled=true;$('batch-apply').disabled=true;$('batch-cancel').disabled=true;
    const received=new Set();
    const progress=$('batch-progress');
    try{
      // Each call takes the next wave. Never retry a lost or inconsistent response.
      while(version===previewVersion){
        const data=await api('operations/'+operationId+'/apply',{});
        if(version!==previewVersion)break;
        const results=data.results;
        if(!Array.isArray(results)||results.length>5||typeof data.done!=='boolean'){
          throw new Error('改组回执不完整，已停止后续批次。请查看操作记录。');
        }
        for(const result of results){
          if(!Number.isSafeInteger(result.id)||result.id<=0||received.has(result.id)||(ids&&!ids.has(result.id))){
            throw new Error('改组回执与预览名单不一致，已停止后续批次。请查看操作记录。');
          }
          received.add(result.id);
          const tr=$('batch-rows').querySelector('[data-id="'+result.id+'"]');
          if(tr)tr.lastChild.textContent=(states[result.state]||'结果不明确')+(result.message?'：'+result.message:'');
        }
        progress.textContent='本次已收到 '+received.size+' 个结果，共 '+count+' 个 KEY。';
        if(results.some(r=>r.state!=='success')){
          progress.textContent+='已停止后续批次，请查看操作记录。';break;
        }
        if(data.done){
          progress.textContent+=received.size===count&&data.remaining===0?'改组完成。':'操作已结束，请查看操作记录。';break;
        }
        if(!results.length||received.size>=count||data.remaining!==count-received.size){
          throw new Error('改组回执不完整，已停止后续批次。请查看操作记录。');
        }
      }
    }catch(e){progress.textContent=e.message;}
    finally{
      running=false;$('batch-cancel').disabled=false;
      if(version===previewVersion){invalidate();await query();}
      else if(operatorId){
        progress.textContent='已停止后续批次，请查看操作记录。';
        invalidatePreview();
      }
    }
  });
  $('batch-dialog').addEventListener('cancel',event=>{
    if(running)event.preventDefault();else invalidatePreview();
  });
  $('batch-cancel').addEventListener('click',()=>{
    if(!running){invalidatePreview();if($('batch-dialog').open)$('batch-dialog').close();}
  });
  $('batch-target-group').addEventListener('change',invalidatePreview);
  for(const n of document.querySelectorAll('[data-close]'))n.addEventListener('click',()=>{
    if(n.dataset.close==='key-group-dialog'&&groupSaving)return;
    $(n.dataset.close).close();
  });
  for(const id of ['user-status-options','token-status-options'])$(id).addEventListener('change',()=>{page=1;invalidate();query();});
  $('management-search').addEventListener('submit',e=>{e.preventDefault();page=1;invalidate();query();});
  $('management-keyword').addEventListener('input',invalidate);
  $('management-refresh').addEventListener('click',()=>{invalidate();query();});
  $('page-prev').addEventListener('click',()=>{invalidatePreview();page--;query();});
  $('page-next').addEventListener('click',()=>{invalidatePreview();page++;query();});
  $('select-filtered').addEventListener('click',()=>{invalidatePreview();allFiltered=true;selected.clear();render();selectionLabel();});
  $('clear-token-selection').addEventListener('click',()=>{invalidate();render();});
  $('clear-user-filter').addEventListener('click',()=>{userId=null;$('clear-user-filter').hidden=true;page=1;invalidate();query();});
  $('new-key').addEventListener('click',()=>openEdit(userId||0,'create').catch(e=>status(e.message,true)));
  $('edit-dialog').addEventListener('close',()=>{$('edit-fields').replaceChildren();edit=null;});
  window.addEventListener('cockpit-auth-changed',()=>{
    operatorId=null;queryVersion++;editVersion++;invalidate();
    if($('edit-dialog').open)$('edit-dialog').close();
    if($('batch-dialog').open)$('batch-dialog').close();
  });
  window.addEventListener('pagehide',invalidatePreview);
  window.addEventListener('beforeunload',e=>{if(running||groupSaving){e.preventDefault();e.returnValue='';}});
  (async()=>{
    try{
      const raw=new URLSearchParams(root.location?.search||'').get('user_id');
      if(raw&&/^[1-9][0-9]*$/.test(raw)){
        userId=Number(raw);$('clear-user-filter').hidden=false;
        for(const n of $('user-status-options').querySelectorAll('input'))n.checked=true;
      }
      const version=queryVersion;
      const data=await api('options');
      if(version!==queryVersion)return;
      operatorId=data.operator.id;
      managementWritable=Boolean(data.persistence);
      window.managementGroups=data.groups;
      groupPicker('user-group-options',data.groups.filter(g=>g!==''&&g!=='auto'));
      groupPicker('token-group-options',groupChoices(data.groups));
      selectOptions($('batch-target-group'),data.groups);
      invalidatePreview();
      if(!data.persistence)status('未配置监控数据库：只可查询，写操作需操作审计。',true);
      await query();
    }catch(e){status(e.message,true);}
  })();
})(typeof globalThis!=='undefined'?globalThis:this);
