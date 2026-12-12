/* Balance settings and archives belong to the current ledger; notification settings are global. */
let balanceData=null,balanceVersion=null;
let channelVersion=null,channelDirty=false,channelBusy=false;
let channelLoaded=null,channelRequest=0;
const channelInputs=['channel-enabled','channel-app-id','channel-secret','channel-receive-type','channel-receive-id','channel-webhook-url','channel-signing-enabled','channel-signing-secret',
  'channel-wecom-webhook-url','channel-wecom-mentioned-list','channel-wecom-mentioned-mobile-list',
  'channel-email-host','channel-email-port','channel-email-security','channel-email-auth-enabled','channel-email-username','channel-email-password','channel-email-from-address','channel-email-from-name','channel-email-recipients'];
let historyPreview=null,budgetSettings=null,historySaving=false;
const budgetFields=['budget','threshold'];
const budgetEdits=new Map();
const ledgerFormat=new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const ledgerDetail=new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:12});
const inputFormat=new Intl.NumberFormat('en-US',{useGrouping:false,minimumFractionDigits:2,maximumFractionDigits:2});
// Each dialog keeps its own selection. A click never fetches, checks or saves.
function ledgerSelector(area,render){
  const units=window.CockpitReportCurrency.create();
  const sync=units.bind(area,render,()=> 'detail');
  return {
    get currency(){return units.currency;},
    oppositeDraft:units.oppositeDraft,
    configure(display){
      units.configure(display);
      sync();
      $(area+'-rate').textContent=units.rate===null?'本站汇率无效，仅显示 USD':
        '1 USD = '+display.usd_cny_rate+' RMB'+(units.source==='new_api_default'?'（New API 默认）':'');
    },
    format(row,key){
      const value=row?.amounts?.[units.currency]?.[key];
      if(value==null)return '—';
      const magnitude=Math.abs(Number(value));
      if(area!=='history'&&magnitude>=0.0001&&magnitude<1)return units.formatValue(value,units.currency);
      const precise=area==='history'||magnitude<0.0001;
      return units.symbol+' '+(precise?ledgerDetail:ledgerFormat).format(value);
    },
  };
}
const ledgerView=ledgerSelector('balance',renderBalance);
const historyView=ledgerSelector('history',renderHistory);
const budgetView=ledgerSelector('budget',showBudgetInputs);
const balanceTime=value=>value?new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'—';
async function balanceRequest(path,options={}){
  const root=!path||path.startsWith('?')?'/cockpit/api/statistics/balance/status':'/cockpit/api/statistics/balance';
  const globalChannel=path.startsWith('/channel');
  const response=await (globalChannel?fetch(root+path,options):Scope.request(root+path,options));
  let data;try{data=await response.json();}catch(error){if(error.name==='AbortError')throw error;throw new Error('监控服务暂不可用，请稍后重试。');}
  if(!response.ok)throw new Error(data.error||'监控请求失败。');
  return data;
}
function balanceWrite(method,body){return {method,headers:{'Content-Type':'application/json','X-Statistics-Request':'1'},body:JSON.stringify(body)};}
// Keep the typed decimal and its unit, not the rounded text shown after a switch.
for(const key of budgetFields){
  const field=$('balance-'+key);
  field.addEventListener('input',()=>{
    budgetEdits.set(key,{amount:field.value,currency:budgetView.currency});
  });
}
function showBudgetInputs(){
  if(!budgetSettings)return;
  const unit=budgetView.currency;
  for(const key of budgetFields){
    const field=$('balance-'+key);
    const name=key==='budget'?'总额度':'剩余额度报警阈值';
    $('balance-'+key+'-label').textContent=name+'（'+(unit==='CNY'?'RMB':'USD')+'）';
    const edit=budgetEdits.get(key);
    if(!edit)field.value=inputFormat.format(budgetSettings.settings.amounts[unit][key]);
    else if(edit.amount===''||edit.currency===unit)field.value=edit.amount;
    else field.value=budgetView.oppositeDraft(edit);
  }
}
function balanceSettingsBody(){
  const {quota_per_unit,usd_cny_rate}=budgetSettings.currency_display;
  return {enabled:$('balance-enabled').checked,start_month:$('balance-start').value,version:balanceVersion,
    budget:budgetEdits.get('budget')??null,threshold:budgetEdits.get('threshold')??null,
    quote:{quota_per_unit,usd_cny_rate}};
}
function renderBalance(){
  const data=balanceData;
  $('balance-summary').replaceChildren();$('balance-months').replaceChildren();$('balance-alert-list').replaceChildren();
  if(!data?.configured){$('balance-status').textContent='余额监控数据库尚未配置。';return;}
  ledgerView.configure(data.currency_display);
  const s=data.settings,state=data.state;
  $('balance-bell').classList.toggle('alert-active',s.enabled&&data.alerts.some(a=>!a.resolved_at));
  $('balance-bell').setAttribute('aria-label',s.enabled&&data.alerts.some(a=>!a.resolved_at)?'余额警报：余额不足':'余额警报');
  $('balance-status').className=data.stale&&s.enabled?'error':'';
  $('balance-status').textContent=!s.enabled?'监控未启用':!data.valid?'等待定时任务更新':
    `截至 ${balanceTime(state.checked_at)}（北京时间）${data.stale?' · 数据更新延迟':''}`;
  if(s.enabled&&state?.last_error)$('balance-status').textContent+=' · '+state.last_error;
  const checked=data.valid?state:null;
  for(const [label,row,key] of [['总额度',s,'budget'],['报警阈值',s,'threshold'],['已归档消费',checked,'archived_amount'],['本月消费',checked,'current_amount'],['累计消费',checked,'spent'],['剩余额度',checked,'remaining']]){
    const div=document.createElement('div'),dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=label;dd.textContent=ledgerView.format(row,key);div.append(dt,dd);$('balance-summary').append(div);
  }
  for(const a of (s.enabled?data.alerts:[])){
    const div=document.createElement('div');div.className='balance-alert';
    const title=document.createElement('strong');title.textContent=a.resolved_at?'余额不足 · 已解除':'余额不足 · 活动中';
    const detail=document.createElement('p');detail.textContent=`剩余 ${ledgerView.format(a,'remaining')}，${a.resolved_at?'报警阈值':'低于阈值'} ${ledgerView.format(a,'threshold')}`;
    const time=document.createElement('p');time.textContent=`检查时间：${balanceTime(a.updated_at)}`;
    div.append(title,detail,time);
    $('balance-alert-list').append(div);
  }
  for(const m of data.months){const tr=document.createElement('tr');cell(tr,m.month.slice(0,7));cell(tr,ledgerView.format(m,'amount'));$('balance-months').append(tr);}
  if(!data.months.length){const tr=document.createElement('tr');cell(tr,'暂无月度归档').colSpan=2;$('balance-months').append(tr);}
}
async function refreshBalance(live=false){
  const ticket=Scope.epoch;
  try{
    const data=await balanceRequest(live?'?live=1':'');Scope.guard(ticket);
    balanceData=data;renderBalance();$('balance-bell').title='余额警报';return data;
  }catch(e){if(ticket===Scope.epoch){$('balance-status').textContent=e.message;$('balance-status').className='error';$('balance-bell').title='余额监控查询失败';}throw e;}
}
const settingsTabs=[...document.querySelectorAll('[data-settings-tab]')];
function setSettingsTab(tab){
  settingsTabs.forEach(button=>{
    const active=button.dataset.settingsTab===tab;
    button.setAttribute('aria-selected',String(active));button.tabIndex=active?0:-1;
    $(`settings-panel-${button.dataset.settingsTab}`).hidden=!active;
  });
}
settingsTabs.forEach((button,index)=>{
  button.addEventListener('click',()=>setSettingsTab(button.dataset.settingsTab));
  button.addEventListener('keydown',event=>{
    const length=settingsTabs.length;
    const next={ArrowRight:(index+1)%length,ArrowLeft:(index+length-1)%length,Home:0,End:length-1}[event.key];
    if(typeof next!=='number')return;
    event.preventDefault();settingsTabs[next].focus();settingsTabs[next].click();
  });
});
function renderUsageChannels(rows){
  $('usage-channel-options').replaceChildren();
  if(!rows.length){const empty=document.createElement('span');empty.className='usage-channel-empty';empty.textContent='当前账本暂无渠道';$('usage-channel-options').append(empty);return;}
  for(const row of rows){
    const label=document.createElement('div'),name=document.createElement('span'),status=document.createElement('span');
    label.className='channel-row';
    name.className='usage-channel-name';name.textContent=`ID ${row.channel_id} · ${row.channel_name}`;
    status.className='usage-channel-status '+(row.deleted?'deleted':Number(row.channel_status)===1?'enabled':'disabled');
    status.textContent=row.deleted?'已删除':Number(row.channel_status)===1?'已启用':'已禁用';
    label.append(name,status);$('usage-channel-options').append(label);
  }
}
async function loadUsageChannels(){
  const ticket=Scope.epoch;
  const data=await balanceRequest('/usage-channels');Scope.guard(ticket);renderUsageChannels(data.rows||[]);
}
async function openBalanceSettings(){
  if(!Scope.current)return;
  const ticket=Scope.epoch;
  balanceVersion=null;budgetSettings=null;budgetEdits.clear();
  setSettingsTab('balance');$('balance-settings').showModal();
  $('balance-save').disabled=true;$('balance-recalculate').disabled=true;
  $('balance-settings-status').textContent='正在读取当前账本设置…';
  $('usage-channel-options').replaceChildren();
  $('balance-enabled').checked=false;
  for(const id of ['balance-budget','balance-threshold','balance-start']){
    $(id).value='';$(id).disabled=true;
  }
  // Global notification form is not reset by ledger changes.
  if(channelVersion===null)loadChannel();
  try{
    const data=await refreshBalance();Scope.guard(ticket);
    if(!data?.configured){$('balance-settings-status').textContent='余额监控数据库尚未配置，请稍后重试。';return;}
    const settings=data.settings;balanceVersion=settings.version;
    budgetSettings=data;
    budgetView.configure(data.currency_display);
    showBudgetInputs();
    $('balance-enabled').checked=settings.enabled;$('balance-start').value=(settings.start_month||'').slice(0,7);
    for(const id of ['balance-budget','balance-threshold','balance-start'])$(id).disabled=false;
    await loadUsageChannels();Scope.guard(ticket);
    $('balance-settings-status').textContent='';$('balance-save').disabled=false;$('balance-recalculate').disabled=false;
  }catch(e){if(ticket===Scope.epoch)$('balance-settings-status').textContent=e.message;}
}
$('balance-gear').addEventListener('click',openBalanceSettings);
$('balance-bell').addEventListener('click',async()=>{
  if(!Scope.current)return;
  const ticket=Scope.epoch;
  $('balance-alerts').showModal();$('balance-bell').disabled=true;
  $('balance-status').className='';$('balance-status').textContent='正在读取当前账本…';
  try{
    // Read enabled state first. Disabled ledgers must never trigger a check/notification.
    const data=await refreshBalance();Scope.guard(ticket);
    if(data.configured&&data.settings.enabled){
      balanceData=await balanceRequest('/check',balanceWrite('POST',{}));Scope.guard(ticket);renderBalance();
    }
  }catch(e){if(ticket===Scope.epoch){$('balance-status').textContent=e.message;$('balance-status').className='error';}}
  finally{if(ticket===Scope.epoch)$('balance-bell').disabled=false;}
});
document.querySelectorAll('[data-close]').forEach(button=>button.addEventListener('click',()=>$(button.dataset.close).close()));
$('balance-form').addEventListener('submit',async event=>{
  event.preventDefault();if(!Scope.current||balanceVersion===null||$('balance-save').disabled)return;const ticket=Scope.epoch;$('balance-save').disabled=true;
  $('balance-settings-status').textContent='正在保存设置并归档历史月份…';
  try{
    await balanceRequest('/settings',balanceWrite('PUT',balanceSettingsBody()));
    Scope.guard(ticket);$('balance-settings').close();$('balance-alerts').showModal();await refreshBalance();
  }catch(e){if(ticket===Scope.epoch)$('balance-settings-status').textContent=e.message;}
  finally{if(ticket===Scope.epoch)$('balance-save').disabled=false;}
});
function historyRows(id,rows,label){
  $(id).replaceChildren();
  for(const row of rows){
    const tr=document.createElement('tr');
    cell(tr,label(row));
    for(const [key,label] of [['before','原归档金额'],['after','日志重算金额'],['difference','差额']]){
      cell(tr,historyView.format(row,key)).dataset.label=label;
    }
    $(id).append(tr);
  }
}
function renderHistory(){
  historyRows('balance-history-preview-rows',historyPreview?.rows||[],row=>row.month);
  historyRows('history-ledgers',historyPreview?.ledgers||[],row=>row.month+' · '+row.scope_name);
  historyRows('history-channels',historyPreview?.channels||[],row=>
    row.month+' · '+(row.channel_id==null?'':('#'+row.channel_id+' '))+row.channel_name+' · '+row.scope_name);
  $('history-impact').hidden=!historyPreview?.channels?.length;
}
$('balance-recalculate').addEventListener('click',async()=>{
  if(!budgetSettings||historySaving||$('balance-recalculate').disabled||$('balance-save').disabled)return;
  const ticket=Scope.epoch,form=budgetSettings;
  $('balance-recalculate').disabled=true;$('balance-save').disabled=true;
  $('balance-settings-status').textContent='正在核对历史消费…';
  try{
    const settings=balanceSettingsBody();
    const result=await balanceRequest('/recalculate-history/preview',balanceWrite('POST',settings));
    Scope.guard(ticket);
    if(!$('balance-settings').open||form!==budgetSettings)return;
    historyPreview={...result,settings};
    historyView.configure(result.currency_display);
    renderHistory();
    const canApply=Boolean(result.review_token&&result.channels?.length&&!result.reason);
    $('history-apply').hidden=!canApply;$('history-apply').disabled=!canApply;
    $('history-status').textContent=canApply?
      '预览有效至 '+balanceTime(result.expires_at*1000)+'（北京时间）。只更新上述归档，不保存表单设置，不改用户余额。':
      (result.reason||'仅供核对。');
    $('balance-settings-status').textContent='';
    $('balance-history-preview').showModal();
  }catch(e){if(ticket===Scope.epoch)$('balance-settings-status').textContent=e.message;}
  finally{if(ticket===Scope.epoch){$('balance-recalculate').disabled=false;$('balance-save').disabled=false;}}
});
$('history-apply').addEventListener('click',async()=>{
  if(historySaving||!historyPreview?.review_token||$('history-apply').disabled||!$('balance-history-preview').open)return;
  const ticket=Scope.epoch,review=historyPreview;
  historySaving=true;$('history-apply').disabled=true;
  $('history-status').textContent='正在重新核对并更新归档…';
  try{
    const data=await balanceRequest('/recalculate-history',balanceWrite('POST',{settings:review.settings,review_token:review.review_token}));
    Scope.guard(ticket);
    const text='已更新 '+data.months+' 个月的归档。记录编号：'+data.revision_id+'。';
    if(historyPreview===review)$('history-status').textContent=text;
    $('balance-settings-status').textContent=text;
    await refreshBalance().catch(()=>{$('balance-settings-status').textContent=text+'请刷新余额。';});
  }catch(e){
    if(ticket===Scope.epoch){
      const text=e.message+' 请重新核对后再操作。';
      if(historyPreview===review)$('history-status').textContent=text;
      $('balance-settings-status').textContent=text;
    }
  }finally{historySaving=false;}
});
$('balance-history-preview').addEventListener('close',()=>{historyPreview=null;});
function channelButtons(){
  for(const id of channelInputs){
    $(id).disabled=channelBusy||channelVersion===null;
  }
  $('channel-type').disabled=channelBusy;
  $('channel-save').disabled=channelBusy||channelVersion===null;
  $('channel-test').disabled=channelBusy||channelVersion===null||channelDirty;
}
function channelFields(channel,receiveType){
  for(const [name,id] of [['feishu_app','channel-feishu-fields'],['dingtalk_webhook','channel-dingtalk-fields'],['wecom_webhook','channel-wecom-fields'],['email','channel-email-fields']])$(id).hidden=channel!==name;
  const options=[['chat_id','群聊（chat_id）'],['user_id','个人（user_id）']];
  $('channel-receive-type').replaceChildren(...options.map(([value,label])=>new Option(label,value)));
  if(options.some(([value])=>value===receiveType))$('channel-receive-type').value=receiveType;
}
function emailFields(){
  $('channel-email-auth-fields').hidden=!$('channel-email-auth-enabled').checked;
  $('channel-email-warning').hidden=$('channel-email-security').value!=='smtp';
}
function renderChannel(data){
  channelVersion=data.version;channelLoaded=data.channel;channelDirty=false;
  $('channel-enabled').checked=data.enabled;$('channel-type').value=data.channel;
  channelFields(data.channel,data.receive_id_type);
  $('channel-app-id').value=data.app_id||'';$('channel-secret').value='';
  $('channel-secret').placeholder=data.secret_configured?'已保存；留空保持不变':'未配置';
  $('channel-receive-type').value=data.receive_id_type||'chat_id';$('channel-receive-id').value=data.receive_id||'';
  $('channel-webhook-url').value='';$('channel-webhook-url').placeholder=data.webhook_configured?'已保存；留空保持不变':'未配置';
  $('channel-signing-enabled').checked=Boolean(data.signing_enabled);$('channel-signing-secret').value='';
  $('channel-signing-secret').placeholder=data.signing_secret_configured?'已保存；留空保持不变':'未配置';
  $('channel-signing-secret-field').hidden=!$('channel-signing-enabled').checked;
  $('channel-wecom-webhook-url').value='';$('channel-wecom-webhook-url').placeholder=data.channel==='wecom_webhook'&&data.webhook_configured?'已保存；留空保持不变':'未配置';
  $('channel-wecom-mentioned-list').value=(data.mentioned_list||[]).join('\n');
  $('channel-wecom-mentioned-mobile-list').value=(data.mentioned_mobile_list||[]).join('\n');
  $('channel-email-host').value=data.smtp_host||'';$('channel-email-port').value=data.smtp_port??587;
  $('channel-email-security').value=data.smtp_security||'starttls';
  $('channel-email-auth-enabled').checked=Boolean(data.auth_enabled);
  $('channel-email-username').value=data.username||'';$('channel-email-password').value='';
  $('channel-email-password').placeholder=data.password_configured?'已保存；留空保持不变':'未配置';
  $('channel-email-from-address').value=data.from_address||'';$('channel-email-from-name').value=data.from_name||'';
  $('channel-email-recipients').value=(data.recipients||[]).join('\n');emailFields();
  $('channel-status').textContent=data.last_error?`最近发送失败：${data.last_error}`:
    data.last_success_at?`最近发送成功：${balanceTime(data.last_success_at)}`:'';
  channelButtons();
}
async function loadChannel(channel=$('channel-type').value||'feishu_app'){
  const ticket=++channelRequest;channelBusy=true;channelVersion=null;channelLoaded=null;channelDirty=false;
  channelButtons();$('channel-status').textContent='正在读取渠道配置…';
  try{
    const data=await balanceRequest('/channel?channel='+encodeURIComponent(channel));
    if(ticket!==channelRequest)return;
    if(data.channel!==channel||!Number.isInteger(data.version))throw new Error('渠道配置不匹配，请重新选择渠道。');
    renderChannel(data);
  }catch(e){if(ticket===channelRequest)$('channel-status').textContent=e.message;}
  finally{if(ticket===channelRequest){channelBusy=false;channelButtons();}}
}
$('channel-type').addEventListener('change',()=>loadChannel($('channel-type').value));
$('channel-form').addEventListener('input',()=>{channelDirty=true;channelButtons();});
$('channel-signing-enabled').addEventListener('change',()=>{$('channel-signing-secret-field').hidden=!$('channel-signing-enabled').checked;});
$('channel-email-auth-enabled').addEventListener('change',emailFields);
$('channel-email-security').addEventListener('change',()=>{
  const defaults={smtp:25,starttls:587,smtps:465},port=Number($('channel-email-port').value);
  if(!port||Object.values(defaults).includes(port))$('channel-email-port').value=defaults[$('channel-email-security').value];
  emailFields();
});
$('channel-form').addEventListener('submit',async event=>{
  event.preventDefault();if(channelBusy||channelVersion===null||channelLoaded!==$('channel-type').value)return;
  channelBusy=true;channelButtons();$('channel-status').textContent='正在保存渠道…';
  try{
    const body={version:channelVersion,enabled:$('channel-enabled').checked,channel:$('channel-type').value};
    if(body.channel==='dingtalk_webhook')Object.assign(body,{webhook_url:$('channel-webhook-url').value,
      signing_enabled:$('channel-signing-enabled').checked,signing_secret:$('channel-signing-secret').value});
    else if(body.channel==='wecom_webhook')Object.assign(body,{webhook_url:$('channel-wecom-webhook-url').value,
      mentioned_list:$('channel-wecom-mentioned-list').value.split(/[\n,;，；]+/).map(value=>value.trim()).filter(Boolean),
      mentioned_mobile_list:$('channel-wecom-mentioned-mobile-list').value.split(/[\n,;，；]+/).map(value=>value.trim()).filter(Boolean)});
    else if(body.channel==='email')Object.assign(body,{smtp_host:$('channel-email-host').value,smtp_port:Number($('channel-email-port').value),
      smtp_security:$('channel-email-security').value,auth_enabled:$('channel-email-auth-enabled').checked,
      username:$('channel-email-username').value,password:$('channel-email-password').value,
      from_address:$('channel-email-from-address').value,from_name:$('channel-email-from-name').value,
      recipients:$('channel-email-recipients').value.split(/[\n,;，；]+/).map(value=>value.trim()).filter(Boolean)});
    else Object.assign(body,{app_id:$('channel-app-id').value,app_secret:$('channel-secret').value,
      receive_id_type:$('channel-receive-type').value,receive_id:$('channel-receive-id').value});
    const data=await balanceRequest('/channel',balanceWrite('PUT',body));
    renderChannel(data);$('channel-status').textContent='渠道已保存。';
  }catch(e){$('channel-status').textContent=e.message;}
  finally{channelBusy=false;channelButtons();}
});
$('channel-test').addEventListener('click',async()=>{
  if(channelBusy||channelDirty||channelVersion===null||channelLoaded!==$('channel-type').value)return;
  channelBusy=true;channelButtons();$('channel-status').textContent='正在发送测试消息…';
  try{
    await balanceRequest('/channel/test',balanceWrite('POST',{channel:channelLoaded,version:channelVersion}));
    $('channel-status').textContent='测试消息已发送。';
  }catch(e){$('channel-status').textContent=e.message;}
  finally{channelBusy=false;channelButtons();}
});
window.addEventListener('scopechange',()=>{
  balanceData=null;balanceVersion=null;historyPreview=null;budgetSettings=null;budgetEdits.clear();
  for(const id of ['balance-settings','balance-alerts','balance-history-preview'])$(id).close();
  for(const id of ['balance-summary','balance-months','balance-alert-list','usage-channel-options','balance-history-preview-rows'])$(id).replaceChildren();
  const name=Scope.name(Scope.current);
  $('balance-settings-title').textContent='设置';$('balance-scope-label').textContent='当前账本：'+name+'（独立额度与监控设置）';
  $('balance-alerts-title').textContent=name+' · 余额与警报';
  $('balance-history-preview-title').textContent=name+' · 历史计费对比';
  $('balance-bell').classList.remove('alert-active');$('balance-bell').setAttribute('aria-label','余额警报');
  $('balance-bell').disabled=false;$('balance-gear').disabled=false;
  $('balance-save').disabled=true;
  $('balance-status').textContent='正在读取当前账本…';
  refreshBalance().catch(()=>{});
});
$('balance-bell').disabled=true;$('balance-gear').disabled=true;
channelButtons();
