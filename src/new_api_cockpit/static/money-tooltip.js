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
  if(!f)return [row.model_name,'暂无计算信息'];
  if(f.mode==='unknown')return [`${row.username} · ${row.model_name}`,`实际消费金额：${moneyAmount(row.amount)}`,'日志元数据损坏，缓存用量或倍率无法确认，不能完整试算。'];
  if(f.mode==='historical'){
    const lines=[`${row.username} · ${row.model_name}`,
      `${f.matched_tier?'历史价格匹配当前档位':'请求发生时的价格'}；单位：${moneyUnit()} / 百万 Token`,
      `档位：${row.tier_name||'-'} · ${moneyNumber(row.request_count)} 次请求`,
      `总 Token ${moneyNumber(row.total_tokens)}；输入 ${moneyNumber(row.input_tokens)}；输出 ${moneyNumber(row.output_tokens)}；缓存读 ${moneyNumber(row.cache_read_tokens)}；缓存写 ${moneyNumber(row.cache_write_tokens)}`];
    for(const [label,key] of [['输入','input_price'],['输出','output_price'],['缓存读','cache_price'],['缓存写（5 分钟）','write_price']])
      lines.push(`${label}价格：${moneyValue(f.prices[key])}`);
    for(const b of f.buckets){
      lines.push(`请求倍率 ${moneyNumber(b.ratio)} · ${moneyNumber(b.request_count)} 次请求`);
      if(b.terms.length){
        const terms=b.terms.map(t=>t.tokens===0&&t.price===null?'0':`${moneyNumber(t.tokens)} × ${moneyValue(t.price)}`);
        lines.push(`(${terms.join(' + ')}) × ${moneyNumber(b.ratio)} ÷ 1,000,000`);
      }
      lines.push(`试算：${b.calculated===null?'无法计算':moneyAmount(b.calculated)}；日志实际：${moneyAmount(b.actual)}`);
    }
    lines.push(`试算合计：${f.calculated===null?'无法完整计算':moneyAmount(f.calculated)}`);
    lines.push(`实际消费金额：${moneyAmount(row.amount)}`);
    if(f.difference!==null)lines.push(`差额（实际 − 试算）：${moneyAmount(f.difference)}`);
    lines.push('实际金额来自消费日志；逐请求配额取整可能产生微小尾差。');
    return lines;
  }
  if(f.mode==='expression'){
    const lines=[`${row.username} · ${row.model_name}`,`当前表达式价格；单位：${moneyUnit()} / 百万 Token`];
    if(!f.tiers.length)lines.push('表达式含复杂规则，无法安全拆分为固定 Token 单价。');
    for(const t of f.tiers){
      lines.push(`${t.name}${t.condition?`（${t.condition}）`:''}`);
      for(const [label,key] of [['输入','input_price'],['输出','output_price'],['缓存读','cache_price'],['缓存写（按 5 分钟档）','write_price']]){
        if(t[key]!==null)lines.push(`${label}：${moneyValue(t[key])}`);
      }
    }
    lines.push(`档位：${row.tier_name||'-'} · ${moneyNumber(row.request_count)} 次请求`);
    lines.push(`总 Token ${moneyNumber(row.total_tokens)}；输入 ${moneyNumber(row.input_tokens)}；输出 ${moneyNumber(row.output_tokens)}；缓存读 ${moneyNumber(row.cache_read_tokens)}；缓存写 ${moneyNumber(row.cache_write_tokens)}`);
    for(const b of f.buckets||[]){
      if(f.buckets.length>1)lines.push(`倍率 ${moneyNumber(b.ratio)}：${moneyNumber(b.request_count)} 次请求`);
      if(b.terms.length){
        const terms=b.terms.map(t=>t.tokens===0&&t.price===null?'0':`${moneyNumber(t.tokens)} × ${moneyValue(t.price)}`);
        lines.push(`(${terms.join(' + ')}) × ${moneyNumber(b.ratio)} ÷ 1,000,000`);
      }
      lines.push(`该倍率试算：${b.calculated===null?'无法计算（档位或单价不匹配）':moneyAmount(b.calculated)}；日志实际：${moneyAmount(b.actual)}`);
    }
    lines.push(`当前价格试算合计：${f.calculated===null?'无法完整计算':moneyAmount(f.calculated)}`);
    lines.push(`实际消费金额：${moneyAmount(row.amount)}`);
    if(f.difference!==null)lines.push(`差额（实际 − 计算）：${moneyAmount(f.difference)}`);
    lines.push('缓存写入统一按 5 分钟档试算；当前价格试算不等于历史计费重放。');
    return lines;
  }
  const lines=[`${row.username} · ${row.model_name}`,`单价单位：${moneyUnit()} / 百万 Token`];
  for(const t of f.terms)lines.push(`${t.label}：${moneyNumber(t.tokens)} × ${moneyValue(t.price)}${t.tokens===0&&t.price===null?'（用量为 0，不计费）':''}`);
  const terms=f.terms.map(t=>t.tokens===0&&t.price===null?'0':`${moneyNumber(t.tokens)} × ${moneyValue(t.price)}`);
  lines.push(`(${terms.join(' + ')}) × ${moneyNumber(f.ratio)} ÷ 1,000,000`);
  lines.push(`计算金额：${f.calculated===null?'无法完整计算（缺少单价或倍率）':moneyAmount(f.calculated)}`);
  lines.push(`实际消费金额：${moneyAmount(row.amount)}`);
  if(f.difference!==null)lines.push(`差额（实际 − 计算）：${moneyAmount(f.difference)}`);
  lines.push('试算使用展示单价和日志倍率；实际金额来自消费日志汇总。');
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
  return ['当前明细消费金额合计',...rows.map((r,i)=>`${i+1}. ${r.username} · ${r.model_name}：${moneyAmount(r.amount)}`),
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
