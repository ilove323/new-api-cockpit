/* One viewport-positioned tooltip supports hover, keyboard focus and touch. */
const moneyTip=document.createElement('div');
moneyTip.id='money-tooltip';moneyTip.className='money-tooltip';moneyTip.role='tooltip';moneyTip.hidden=true;
document.body.append(moneyTip);
let moneyAnchor=null,moneyHideTimer,moneyTipVersion=0;
const moneyDetails=new WeakMap();
async function lazyRowMoneyFormula(row){
  if(row.cost_formula||!row.report_id)return rowMoneyFormula(row);
  const start=Date.now(),cached=moneyDetails.get(row);
  if(!cached||cached.epoch!==Scope.epoch||cached.expires<=start){
    const entry={epoch:Scope.epoch,expires:Infinity};
    const promise=(async()=>{
      const response=await Scope.request('/cockpit/api/statistics/usage/details',{method:'POST',headers:{'Content-Type':'application/json','X-Statistics-Request':'1'},body:JSON.stringify({report_id:row.report_id,row_ids:[row.row_id]})});
      const body=await response.json();
      if(!response.ok)throw new Error(body.error||'详情加载失败，请重新查询。');
      const item=body.rows?.[0];
      if(item?.row_id!==row.row_id||!item.detail)throw new Error('报表详情不匹配，请重新查询。');
      entry.expires=start+Math.max(0,Math.min(900000,Number(item.ttl_ms)||0));
      return item.detail;
    })();
    entry.promise=promise;
    moneyDetails.set(row,entry);
    promise.catch(()=>{if(moneyDetails.get(row)===entry)moneyDetails.delete(row);});
  }
  const detail=await moneyDetails.get(row).promise;
  return rowMoneyFormula({...row,...detail});
}
const moneyFormatter=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:9});
const moneyNumber=n=>n===null||n===undefined?'未配置':moneyFormatter.format(n);
const moneyValue=n=>moneyNumber(window.CockpitReportCurrency.convert(n));
const moneyAmount=n=>window.CockpitReportCurrency.symbol+' '+moneyValue(n);
const moneyUnit=()=>window.CockpitReportCurrency.unit;
function rowMoneyFormula(row){
  const f=row.cost_formula;
  const title=`${row.username||'未知用户'} · ${row.model_name||'未知模型'}`;
  const actual=`实际消费金额：${moneyAmount(row.amount)}`;
  // Only request-time snapshots can explain historical charges. An older
  // or incomplete response must not fall back to the current tariff.
  if(f?.mode!=='historical'||!f.prices||!Array.isArray(f.buckets)||!f.buckets.length||
      f.buckets.some(bucket=>!Array.isArray(bucket?.terms))){
    const reason=Number(row.request_count)===0?'本行没有消费请求。':
      f?.metadata_error_count?'日志中的缓存用量或倍率无法确认，不能完整试算。':
      '历史计价信息不完整，无法确认单价。';
    return [title,actual,reason];
  }
  const lines=[title,
    `${f.matched_tier?'历史价格匹配当前档位':'请求发生时的价格'}；单位：${moneyUnit()} / 百万 Token`,
    `档位：${row.tier_name||'-'} · ${moneyNumber(row.request_count)} 次请求`,
    `总 Token ${moneyNumber(row.total_tokens)}；输入 ${moneyNumber(row.input_tokens)}；输出 ${moneyNumber(row.output_tokens)}；缓存读 ${moneyNumber(row.cache_read_tokens)}；缓存写 ${moneyNumber(row.cache_write_tokens)}`];
  if(['task','image','request','dynamic'].includes(row.billing_unit))lines[1]='请求发生时的计费规则 · '+moneyUnit();
  if(row.pricing_status && row.pricing_status!=='已拆分')lines.push(row.pricing_status);
  if(row.historical_tier && row.historical_tier!==row.tier_name)lines.push('日志档位：'+row.historical_tier);
  if(row.price_condition)lines.push('适用条件：'+row.price_condition);
  if(row.rule_summary)lines.push('请求规则：'+row.rule_summary);
  if(row.task_plugin)lines.push('任务插件：'+row.task_plugin);
  if(row.fixed_price!=null){
    const perImage=row.billing_unit==='image';
    lines.push('固定价格：'+moneyAmount(row.fixed_price)+(perImage?' / 张':' / 次'));
    if(perImage)lines.push('计费图片：'+(row.image_count??'未记录'));
  }
  if(row.task_rule||row.pricing_rule){
    const rule=row.task_rule||row.pricing_rule;
    lines.push((row.billing_unit==='dynamic'||row.task_rule)?'计价规则：('+rule+')'+(row.billing_unit==='dynamic'?' ÷ 1,000,000':'')+' × '+moneyValue(1)+'（'+moneyUnit()+'）':'附加规则：'+rule);
  }
  for(const [key,value] of Object.entries(row.task_counts||{})){
    const price=row.task_rates?.[key];
    lines.push(key+'：'+moneyNumber(value)+(price!=null?' × '+moneyAmount(price):''));
  }
  for(const [label,key] of [['输入','input_price'],['输出','output_price'],['缓存读','cache_price'],['普通缓存写入','write_price'],
      ['1小时缓存写入','write_1h_price'],['12小时缓存写入','write_12h_price'],['图片输入','image_input_price'],
      ['图片缓存读','image_cache_price'],['图片输出','image_output_price'],['音频输入','audio_input_price'],['音频输出','audio_output_price']]){
    if(f.prices[key]!=null)lines.push(label+'价格：'+moneyValue(f.prices[key]));
  }
  for(const b of f.buckets){
    lines.push(`请求倍率 ${moneyNumber(b.ratio)} · ${moneyNumber(b.request_count)} 次请求`);
    if(b.terms.length){
      const terms=b.terms.map(t=>t.tokens===0&&t.price===null?'0':`${t.label?t.label+' ':''}${moneyNumber(t.tokens)} × ${moneyValue(t.price)}`);
      lines.push(`(${terms.join(' + ')}) × ${moneyNumber(b.ratio)}${row.rule_multiplier!=null?' × '+moneyNumber(row.rule_multiplier):''} ÷ 1,000,000`);
    }
    lines.push(`试算：${b.calculated===null?'无法计算':moneyAmount(b.calculated)}；日志实际：${moneyAmount(b.actual)}`);
  }
  lines.push(`试算合计：${f.calculated===null?'无法完整计算':moneyAmount(f.calculated)}`);
  lines.push(actual);
  if(f.difference!=null)lines.push(`差额（实际 − 试算）：${moneyAmount(f.difference)}`);
  lines.push('实际金额来自消费日志；逐请求配额取整可能产生微小尾差。');
  return lines;
}
function totalMoneyFormula(rows,total){
  // Bound both DOM size and formatted strings. Large selections are
  // itemized in contiguous ranges, including rows outside the current page.
  if(rows.length>100){
    const lines=['当前明细消费金额合计'],step=Math.max(100,Math.ceil(rows.length/30));
    for(let first=0;first<rows.length;first+=step){
      const end=Math.min(first+step,rows.length);
      let subtotal=0;
      for(let i=first;i<end;i++)subtotal=window.CockpitReportCurrency.addAmounts(subtotal,rows[i].amount);
      lines.push(`第 ${first+1}–${end} 条：${moneyAmount(subtotal)}`);
    }
    lines.push(`全部 ${rows.length} 条：${moneyAmount(total)}`);
    return lines;
  }
  return ['当前明细消费金额合计',...rows.map((r,i)=>`${i+1}. ${r.username||'未知用户'} · ${r.model_name||'未知模型'}：${moneyAmount(r.amount)}`),
    `${rows.length?rows.map(r=>moneyValue(r.amount)).join(' + '):'0'} = ${moneyAmount(total)}`];
}
function hideMoneyTooltip(){
  moneyTipVersion++;clearTimeout(moneyHideTimer);
  moneyAnchor?.removeAttribute('aria-describedby');moneyAnchor=null;moneyTip.hidden=true;
}
function placeMoneyTooltip(){
  if(!moneyAnchor)return;
  const rect=moneyAnchor.getBoundingClientRect(),tip=moneyTip.getBoundingClientRect(),gap=8;
  const left=Math.max(gap,Math.min(rect.right-tip.width,innerWidth-tip.width-gap));
  const top=rect.top-tip.height-gap>=gap?rect.top-tip.height-gap:Math.max(gap,Math.min(rect.bottom+gap,innerHeight-tip.height-gap));
  moneyTip.style.left=`${left}px`;moneyTip.style.top=`${top}px`;
}
function showMoneyTooltip(anchor,content){
  hideMoneyTooltip();moneyAnchor=anchor;
  const version=moneyTipVersion;
  const fill=lines=>{
    if(version!==moneyTipVersion||moneyAnchor!==anchor)return;
    moneyTip.replaceChildren(...lines.map((line,i)=>{const p=document.createElement('p');p.textContent=line;if(i===0)p.className='money-title';return p;}));
    moneyTip.hidden=false;moneyTip.scrollTop=0;anchor.setAttribute('aria-describedby',moneyTip.id);placeMoneyTooltip();
  };
  try{
    const result=content();
    if(result&&typeof result.then==='function'){
      fill(['正在加载计算详情…']);
      result.then(fill,error=>fill([error.message||'详情加载失败，请重新查询。']));
    }else fill(result);
  }catch(error){fill([error.message||'详情加载失败，请重新查询。']);}
}
function bindMoneyTooltip(anchor,content){
  anchor.classList.add('money-cell');anchor.tabIndex=0;
  anchor.addEventListener('pointerenter',()=>showMoneyTooltip(anchor,content));
  anchor.addEventListener('focus',()=>showMoneyTooltip(anchor,content));
  anchor.addEventListener('click',()=>showMoneyTooltip(anchor,content));
  anchor.addEventListener('pointerleave',()=>{moneyHideTimer=setTimeout(hideMoneyTooltip,200);});
  anchor.addEventListener('blur',hideMoneyTooltip);
}
moneyTip.addEventListener('pointerenter',()=>clearTimeout(moneyHideTimer));
moneyTip.addEventListener('pointerleave',()=>{moneyHideTimer=setTimeout(hideMoneyTooltip,200);});
document.addEventListener('keydown',e=>{if(e.key==='Escape')hideMoneyTooltip();});
document.addEventListener('pointerdown',e=>{if(moneyAnchor&&!moneyTip.contains(e.target)&&!moneyAnchor.contains(e.target))hideMoneyTooltip();});
document.addEventListener('scroll',e=>{
  if(e.target===moneyTip||!moneyAnchor)return;
  const rect=moneyAnchor.getBoundingClientRect();
  if(rect.bottom<0||rect.top>innerHeight||rect.right<0||rect.left>innerWidth)hideMoneyTooltip();
  else placeMoneyTooltip();
},true);
window.addEventListener('resize',hideMoneyTooltip);
