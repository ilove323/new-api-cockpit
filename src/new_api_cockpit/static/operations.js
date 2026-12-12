/* Unified, read-only paginated audit view. No mutation or credential endpoint. */
(() => {
  'use strict';
  const $=id=>document.getElementById(id);
  const states={running:'执行中',completed:'全部成功',partial:'部分完成',sending:'请求中（需核对）',success:'成功',failed:'失败',unknown:'结果不明确',conflict:'配置冲突'};
  const labels={'user.create':'新增用户','user.edit':'编辑用户','user.group':'用户改组','user.password':'重置密码','user.enable':'启用用户','user.disable':'禁用用户','user.delete':'删除用户','user.pat_create':'补建用户 PAT','token.create':'新增 KEY','token.edit':'编辑 KEY','token.quota':'KEY 额度调整','token.enable':'启用 KEY','token.disable':'禁用 KEY','token.delete':'删除 KEY','token.reveal':'查看 KEY','token.group':'KEY 改组','token.batch_group':'批量 KEY 改组','quota.add':'增加用户额度','quota.subtract':'减少用户额度','schedule.create':'新增定时规则','schedule.edit':'编辑定时规则','schedule.enable':'启用定时规则','schedule.disable':'停用定时规则','schedule.delete':'删除定时规则','schedule.execute':'定时额度执行'};
  const currency=window.CockpitReportCurrency;
  const switches=document.querySelectorAll('[data-record-currency]');
  const headers=new Map(),details=new Map();
  let unit=null,siteUnit=null;
  function switchTo(next){
    unit=next;
    for(const button of switches)button.setAttribute('aria-pressed',String(button.dataset.recordCurrency===unit));
    for(const fields of [headers,details])for(const [cell,format] of fields)cell.textContent=format();
  }
  for(const button of switches)button.addEventListener('click',()=>switchTo(button.dataset.recordCurrency));
  const time=value=>value?new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'—';
  let cursors=[null],page=0,next=null,busy=false,epoch=0,detailBusy=false,detailEpoch=0,current=null,after=null;
  function node(tag,text){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;}
  function cell(tr,text){const td=node('td',text);tr.append(td);return td;}
  function userIdentity(user={}){
    const hasId=user.id!==undefined&&user.id!==null&&Number(user.id)>0;
    return user.username?`${user.username}（${hasId?'ID '+user.id:'ID 未返回'}）`:hasId?`用户 ID ${user.id}`:'目标用户未知（ID 未返回）';
  }
  function ruleIdentity(rule){
    const groups=(rule.groups||[]).map(group=>group||'未分组');
    return `规则 ID ${rule.id}（${groups.length?'用户组 '+groups.join('、'):'用户组未记录'}）`;
  }
  function actionLabel(row){
    let target;
    if(row.target_rule)target=ruleIdentity(row.target_rule);
    else{
      const users=row.target_users||[];
      target=users.length?users.map(userIdentity).join('、'):'目标用户未知';
      if(row.target_user_count>users.length)target+=`等 ${row.target_user_count} 位用户`;
    }
    return (labels[row.action]||row.action)+' · '+target;
  }
  function safe(value){const v={...value};for(const k of ['password','password_confirm','key','access_token','target_user'])delete v[k];return v;}
  function historical(units,quote){
    const divisor=Number(quote?.quota_per_unit),rate=Number(quote?.usd_cny_rate);
    const original=Number(units).toLocaleString('zh-CN')+' 额度';
    if(!(divisor>0)||!Number.isFinite(divisor))return original+'（未记录换算配置）';
    const usd=Number(units)/divisor;
    if(unit==='CNY'&&(!(rate>0)||rate>1000000))return currency.formatValue(usd,'USD')+'（未记录汇率）';
    return unit==='CNY'?currency.formatAtRate(usd,quote.usd_cny_rate):currency.formatValue(usd,'USD');
  }
  function summary(value,quote,header=false){
    const v=safe(value),parts=[];
    quote=v.quote||quote;
    const op=v.mode||v.operation;
    const sign=op==='add'?'+':op==='subtract'?'−':op==='set'?'设置为 ':'';
    if(v.amount_units!=null){
      const fixed=v.period&&!quote&&!v.currency;
      parts.push(sign+(fixed?'固定 '+Number(v.amount_units).toLocaleString('zh-CN')+' 额度':historical(v.amount_units,quote)));
    }else if(v.amount!=null&&v.currency){
      parts.push(sign+v.amount+' '+(v.currency==='CNY'?'RMB':'USD'));
    }else if(v.amount_yuan!=null){
      parts.push('旧接口输入 '+v.amount_yuan+'（未记录汇率）');
    }
    if(v.quota!=null){parts.push('余额 '+historical(v.quota,quote));delete v.username;}
    if(v.unlimited_quota===true||v.mode==='unlimited')parts.push('无限额度');
    else if(v.remain_quota!=null)parts.push('KEY 剩余 '+historical(v.remain_quota,quote));
    for(const key of ['quote','amount','currency','amount_yuan','amount_units','quota','remain_quota','unlimited_quota'])delete v[key];
    if(parts.length&&header)return parts.join(' · ');
    if(parts.length){
      delete v.mode;delete v.operation;
      if(v.period){
        parts.push(({daily:'每天',weekly:'每周',monthly:'每月'})[v.period]||v.period);
        if(v.enabled!==undefined)parts.push(v.enabled?'已启用':'已停用');
        if(v.groups)parts.push(v.groups.map(g=>g||'未分组').join('、'));
        return parts.join(' · ');
      }
    }
    if(Object.keys(v).length)parts.push(JSON.stringify(v));
    return parts.join(' · ')||'—';
  }
  function amountCell(tr,values,quote,fields,prefix=''){
    const format=()=>prefix+summary(values,quote,fields===headers);
    fields.set(cell(tr,format()),format);
  }
  function scheduleProgress(counts){
    if(!Number.isInteger(counts?.planned))return '';
    const skipped=counts.skipped?'（其中资格变化跳过 '+counts.skipped+' 人）':'';
    return '计划 '+counts.planned+' 人 · 已发起 '+counts.total+' 人 · 未发起 '+counts.unsent+' 人'+skipped;
  }
  function showExecution({counts,message}){
    const label=$('records-execution'),progress=scheduleProgress(counts);
    label.hidden=!progress;
    label.textContent=progress?[progress,'成功 '+counts.success+' 人 · 失败 '+counts.failed+' 人 · 待核对 '+counts.uncertain+' 人',message].filter(Boolean).join('。'):'';
  }
  function showQuote(parameters){
    const {quote,amount,currency,amount_units}=parameters||{};
    const label=$('records-quote');
    label.hidden=!quote;
    if(!quote){label.textContent='';return;}
    const lines=[];
    if(amount!=null)lines.push('原始输入：'+amount+' '+(currency==='CNY'?'RMB':'USD'));
    else if(parameters.amount_yuan!=null)lines.push('旧接口输入：'+parameters.amount_yuan);
    if(quote.usd_cny_rate!=null)lines.push('当时汇率：1 USD = '+quote.usd_cny_rate+' RMB');
    lines.push('每美元额度：'+Number(quote.quota_per_unit).toLocaleString('zh-CN',{maximumFractionDigits:12}));
    if(amount_units!=null)lines.push('每项额度：'+Number(amount_units).toLocaleString('zh-CN'));
    label.textContent=lines.join(' · ');
  }
  async function api(path){const response=await fetch('/cockpit/api/operations'+path,{cache:'no-store'});const data=await response.json();if(!response.ok)throw new Error(data.error||'操作记录读取失败。');return data;}
  function controls(){$('records-prev').disabled=busy||page===0;$('records-next').disabled=busy||!next;$('records-refresh').disabled=busy;$('records-kind').disabled=busy;}
  async function load(){
    if(busy)return;busy=true;controls();const ticket=++epoch;
    try{
      const params=new URLSearchParams({kind:$('records-kind').value||''});if(cursors[page])params.set('before',cursors[page]);
      const data=await api('?'+params);if(ticket!==epoch)return;
      headers.clear();
      const nextSite=data.default_currency==='CNY'?'CNY':'USD';
      if(siteUnit!==nextSite){siteUnit=nextSite;switchTo(nextSite);}
      $('records-rows').replaceChildren();
      for(const row of data.rows){
        const tr=node('tr'),counts=row.counts||{};
        for(const text of [time(row.occurred_at),row.operator_name,actionLabel(row)])cell(tr,text);
        const batch=(counts.planned??row.target_user_count)>1&&['quota.add','quota.subtract','schedule.execute'].includes(row.action);
        amountCell(tr,row.parameters,null,headers,batch?'每人 ':'');
        cell(tr,states[row.state]||row.state);
        const totals=cell(tr,`${counts.success||0} / ${counts.failed||0} / ${counts.uncertain||0}`);
        const progress=scheduleProgress(counts);
        if(progress){
          const summary=node('div',progress);
          summary.className='hint';totals.append(summary);
        }
        const b=node('button','详情');b.type='button';b.addEventListener('click',()=>show(row));
        cell(tr,'').append(b);$('records-rows').append(tr);
      }
      if(!data.rows.length){const tr=node('tr');cell(tr,'暂无操作记录').colSpan=7;$('records-rows').append(tr);}
      next=data.next_before;$('records-page').textContent=`第 ${page+1} 页`;$('records-status').textContent='结果不明确或请求中，请核对 New API 的实际数据，不要直接重试。';
    }catch(e){$('records-status').textContent=e.message;}
    finally{busy=false;controls();}
  }
  async function show(row){current=row;after=null;detailEpoch++;details.clear();showQuote(row.parameters);showExecution(row);$('records-title').textContent=actionLabel(row);$('records-items').replaceChildren();$('records-dialog').showModal();await items(false);}
  async function items(more=true){
    if(more&&detailBusy)return;detailBusy=true;const ticket=++detailEpoch,record=current;$('records-items-more').disabled=true;$('records-detail-status').textContent='正在读取…';
    try{
      const data=await api('/'+record.source+'/'+encodeURIComponent(record.id)+(more&&after!==null?'?after='+after:''));if(ticket!==detailEpoch)return;
      if(data.counts)showExecution(data);
      for(const row of data.rows){const tr=node('tr'),type={user:'用户',token:'KEY',quota_rule:'定时规则'}[row.target_type]||row.target_type,object=type+' / '+(row.target_id>0?'ID '+row.target_id:'ID 未返回'),target=row.target_rule?ruleIdentity(row.target_rule):userIdentity(row.target_user);cell(tr,object);cell(tr,target);
        const quote=data.quote||record.parameters?.quote;
        amountCell(tr,row.before_data,quote,details);
        amountCell(tr,row.after_data,quote,details);
        cell(tr,states[row.state]||row.state);cell(tr,row.message);$('records-items').append(tr);}
      after=data.next_after;$('records-items-more').hidden=after===null;$('records-detail-status').textContent='操作详情已读取。';
    }catch(e){if(ticket===detailEpoch)$('records-detail-status').textContent=e.message;}
    finally{if(ticket===detailEpoch){detailBusy=false;$('records-items-more').disabled=false;}}
  }
  $('records-refresh').addEventListener('click',()=>{if(!busy){cursors=[null];page=0;load();}});
  $('records-kind').addEventListener('change',()=>{if(!busy){cursors=[null];page=0;load();}});
  $('records-prev').addEventListener('click',()=>{if(!busy&&page>0){page--;load();}});
  $('records-next').addEventListener('click',()=>{if(!busy&&next){cursors[++page]=next;load();}});
  $('records-items-more').addEventListener('click',()=>items());
  $('records-close').addEventListener('click',()=>$('records-dialog').close());
  $('records-dialog').addEventListener('close',()=>{detailEpoch++;detailBusy=false;current=null;details.clear();});
  load();
})();
