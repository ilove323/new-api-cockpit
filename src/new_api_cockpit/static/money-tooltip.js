/* Amounts and token counts share one tooltip for hover, keyboard focus and touch. */
const moneyTip=document.createElement('div');
moneyTip.id='money-tooltip';moneyTip.className='money-tooltip';moneyTip.role='tooltip';moneyTip.tabIndex=-1;moneyTip.hidden=true;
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
const methodLabels={ratio:'倍率计费',expression:'表达式计费',fixed:'固定价格'};
const billingLabels={token:'Token',image:'按张',request:'按次',task:'任务',dynamic:'动态计价'};
const tokenPriceLabels={
  input_price:'输入',output_price:'输出',cache_price:'缓存读',write_price:'普通缓存写入',
  write_1h_price:'1小时缓存写入',write_12h_price:'12小时缓存写入',image_input_price:'图片输入',
  image_cache_price:'图片缓存读',image_output_price:'图片输出',audio_input_price:'音频输入',audio_output_price:'音频输出',
};
function rowMoneyFormula(row){
  const f=row.cost_formula;
  const bill={
    title:`${row.username||'未知用户'} · ${row.model_name||'未知模型'}`,
    actual:moneyAmount(row.amount),
    meta:[row.request_count!=null&&moneyNumber(row.request_count)+' 次请求',row.total_tokens!=null&&moneyNumber(row.total_tokens)+' Token'].filter(Boolean).join(' · '),
    facts:[],items:[],otherPrices:[],rules:[],formulas:[],
  };
  // Only request-time snapshots can explain historical charges.
  if(f?.mode!=='historical'||!f.prices||!Array.isArray(f.buckets)||!f.buckets.length||
      f.buckets.some(bucket=>!Array.isArray(bucket?.terms))){
    bill.notice=Number(row.request_count)===0?'本行没有消费请求。':
      f?.metadata_error_count?'缓存用量或倍率缺失，无法完整试算。':'历史计价信息不完整，无法确认单价。';
    return bill;
  }
  const perToken=!['task','image','request','dynamic'].includes(row.billing_unit);
  bill.unit=moneyUnit()+(perToken?' / 百万 Token':row.billing_unit==='image'?' / 张':row.billing_unit==='request'?' / 次':'');
  const method=methodLabels[row.billing_method],unit=billingLabels[row.billing_unit];
  if(method||unit)bill.rules.push(['计费方式',[method,unit].filter(Boolean).join(' · ')]);
  if(row.image_count!=null&&!(row.billing_unit==='image'&&row.fixed_price!=null)){
    bill.rules.push(['计费图片数',moneyNumber(row.image_count)]);
  }
  if(row.tier_name&&row.tier_name!=='-')bill.facts.push(['档位',row.tier_name]);
  const ratios=new Set(f.buckets.map(b=>b.ratio==null?'未记录':moneyNumber(b.ratio)+'×'));
  bill.facts.push(['分组倍率',ratios.size===1?[...ratios][0]:'多档']);
  if(row.rule_multiplier!=null)bill.facts.push(['规则倍率',moneyNumber(row.rule_multiplier)+'×']);
  if(row.pricing_status==='已拆分')bill.rules.push(['单价说明',row.pricing_status]);
  else if(row.pricing_status)bill.notice=row.pricing_status;
  if(row.historical_tier&&row.historical_tier!==row.tier_name)bill.rules.push(['日志档位',row.historical_tier]);
  if(row.price_condition)bill.rules.push(['适用条件',row.price_condition]);
  if(row.rule_summary)bill.rules.push(['请求规则',row.rule_summary]);
  if(row.task_plugin)bill.rules.push(['任务插件',row.task_plugin]);
  if(row.task_rule||row.pricing_rule){
    const rule=row.task_rule||row.pricing_rule;
    if(row.billing_unit==='dynamic'||row.task_rule){
      bill.rules.push(['计价规则','('+rule+')'+(row.billing_unit==='dynamic'?' ÷ 1,000,000':'')+' × '+moneyValue(1)+'（'+moneyUnit()+'）']);
    }else bill.rules.push(['附加规则',rule]);
  }
  if(row.fixed_price!=null){
    const image=row.billing_unit==='image',qty=image?row.image_count:row.request_count;
    bill.items.push([image?'计费图片':'按次计费',qty==null?'未记录':moneyNumber(qty),moneyValue(row.fixed_price)]);
  }
  for(const [key,value] of Object.entries(row.task_counts||{})){
    bill.items.push([key,moneyNumber(value),moneyValue(row.task_rates?.[key])]);
  }
  // Billed quantities may differ from raw usage. Keep different rates separate
  // and never derive a charge or a difference from the formatted numbers.
  const used=new Map();
  for(const b of f.buckets){
    const terms=[];
    for(const [i,t] of b.terms.entries()){
      if(Number(t.tokens)===0)continue;
      const label=t.label==='计价输入'?'输入':t.label||Object.values(tokenPriceLabels)[i]||'其他';
      const key=JSON.stringify([label,t.price]);
      if(!used.has(key))used.set(key,{label,qty:0,price:t.price});
      used.get(key).qty+=Number(t.tokens);
      terms.push(`${t.label||label} ${moneyNumber(t.tokens)} × ${moneyValue(t.price)}`);
    }
    const factor=moneyNumber(b.ratio)+(row.rule_multiplier!=null?' × '+moneyNumber(row.rule_multiplier):'');
    const formula=terms.length&&b.ratio!=null?'('+terms.join(' + ')+') × '+factor+' ÷ 1,000,000':'';
    if(formula||f.buckets.length>1)bill.formulas.push({
      formula,group:f.buckets.length>1?`${moneyNumber(b.request_count)} 次请求 · 倍率 ${moneyNumber(b.ratio)}×`:'',
      subtotal:f.buckets.length>1?'试算 '+(b.calculated==null?'无法计算':moneyAmount(b.calculated))+' · 实扣 '+moneyAmount(b.actual):'',
    });
  }
  const active=new Set();
  for(const {label,qty,price} of used.values()){
    bill.items.push([label,moneyNumber(qty),moneyValue(price)]);
    active.add(label);
  }
  for(const [key,label] of Object.entries(tokenPriceLabels)){
    if(f.prices[key]!=null&&!active.has(label))bill.otherPrices.push([label,moneyValue(f.prices[key])]);
  }
  bill.source=f.matched_tier?'请求时单价与当前档位一致':'按请求时的计价记录展示';
  bill.trial=f.calculated==null?'无法完整试算':moneyAmount(f.calculated);
  if(f.difference!=null)bill.difference=moneyAmount(f.difference);
  return bill;
}
function totalMoneyFormula(rows,total){
  const parts=[];
  // Keep large totals bounded and include matches beyond the current page.
  if(rows.length>100){
    const step=Math.max(100,Math.ceil(rows.length/30));
    for(let first=0;first<rows.length;first+=step){
      const end=Math.min(first+step,rows.length);
      let subtotal=0;
      for(let i=first;i<end;i++)subtotal=window.CockpitReportCurrency.addAmounts(subtotal,rows[i].amount);
      parts.push([`第 ${first+1}–${end} 条`,moneyAmount(subtotal)]);
    }
  }else{
    for(const r of rows)parts.push([`${r.username||'未知用户'} · ${r.model_name||'未知模型'}`,moneyAmount(r.amount)]);
  }
  return {title:'消费金额合计',meta:`全部 ${rows.length} 条`,actual:moneyAmount(total),parts};
}
function billNode(tag,cls,text){
  const el=document.createElement(tag);
  if(cls)el.className=cls;
  if(text!=null)el.textContent=text;
  return el;
}
function billPair(label,value,cls='detail-pair'){
  const pair=billNode('div',cls);
  pair.append(billNode('span','',label),billNode('strong','',value));
  return pair;
}
function renderBill(bill){
  const panel=billNode('div','bill');
  const header=billNode('div','bill-head'),identity=billNode('div');
  identity.append(billNode('strong','bill-title',bill.title),billNode('div','bill-meta',bill.meta));
  header.append(identity,billPair('实际消费',bill.actual,'bill-actual'));
  panel.append(header);
  if(bill.parts){
    for(const part of bill.parts)panel.append(billPair(...part));
    return panel;
  }
  if(bill.facts.length){
    const facts=billNode('div','bill-facts');
    for(const pair of bill.facts)facts.append(billPair(...pair,'bill-fact'));
    panel.append(facts);
  }
  if(bill.notice)panel.append(billNode('div','bill-notice',bill.notice));
  if(bill.items.length){
    const table=billNode('table','bill-items');
    const head=table.createTHead().insertRow();
    for(const label of ['计费项','计费用量','单价（'+bill.unit+'）'])head.append(billNode('th','',label));
    const body=table.createTBody();
    for(const item of bill.items){
      const tr=body.insertRow();
      for(const value of item)tr.insertCell().textContent=value;
    }
    panel.append(table);
  }
  if(bill.trial){
    const check=billNode('div','bill-check');
    check.append(billPair('试算金额',bill.trial,'bill-metric'));
    if(bill.difference!=null)check.append(billPair('差额（实扣 − 试算）',bill.difference,'bill-metric'));
    panel.append(check);
  }
  if(!bill.source)return panel;
  const more=billNode('details','bill-more');
  more.append(billNode('summary','',bill.otherPrices.length?'计费详情与其他单价':'计费详情'));
  more.append(billNode('div','bill-meta',bill.source));
  for(const rule of bill.rules)more.append(billPair(...rule,'bill-rule'));
  for(const {group,formula,subtotal} of bill.formulas){
    if(group)more.append(billNode('strong','bill-group',group));
    if(formula)more.append(billNode('div','bill-formula',formula));
    if(subtotal)more.append(billNode('div','bill-meta',subtotal));
  }
  if(bill.otherPrices.length){
    more.append(billNode('strong','bill-group','其他单价（'+bill.unit+'）'));
    for(const part of bill.otherPrices)more.append(billPair(...part));
  }
  if(bill.difference!=null)more.append(billNode('div','bill-meta','实扣以消费日志为准，逐笔取整可能产生尾差。'));
  panel.append(more);
  return panel;
}
function hideMoneyTooltip(){
  moneyTipVersion++;clearTimeout(moneyHideTimer);
  moneyAnchor?.removeAttribute('aria-describedby');
  moneyAnchor?.removeAttribute('aria-expanded');
  moneyAnchor?.removeAttribute('aria-controls');
  moneyAnchor=null;moneyTip.hidden=true;
}
function placeMoneyTooltip(){
  if(!moneyAnchor)return;
  const rect=moneyAnchor.getBoundingClientRect(),tip=moneyTip.getBoundingClientRect(),gap=8;
  let left=Math.max(gap,Math.min(rect.right-tip.width,innerWidth-tip.width-gap));
  let top=rect.bottom;
  // Touch the anchor edge so the pointer can reach the disclosure without
  // crossing another row. Prefer the side if neither vertical space fits.
  if(rect.top>=tip.height+gap)top=rect.top-tip.height;
  else if(rect.bottom+tip.height+gap>innerHeight){
    top=Math.max(gap,innerHeight-tip.height-gap);
    if(rect.left>=tip.width+gap)left=rect.left-tip.width;
    else if(rect.right+tip.width+gap<=innerWidth)left=rect.right;
  }
  moneyTip.style.left=`${left}px`;moneyTip.style.top=`${top}px`;
}
function showMoneyTooltip(anchor,content){
  clearTimeout(moneyHideTimer);
  if(moneyAnchor===anchor)return;
  hideMoneyTooltip();moneyAnchor=anchor;
  const version=moneyTipVersion;
  const fill=result=>{
    if(version!==moneyTipVersion||moneyAnchor!==anchor)return;
    const bill=!Array.isArray(result),interactive=bill&&!!result.source;
    moneyTip.className=anchor.dataset?.column==='total_tokens'?'money-tooltip token-tooltip':'money-tooltip';
    if(bill)moneyTip.replaceChildren(renderBill(result));
    else moneyTip.replaceChildren(...result.map((line,i)=>Array.isArray(line)
      ?billPair(...line):billNode('p',i===0?'money-title':'',line)));
    moneyTip.role=interactive?'dialog':'tooltip';
    if(interactive){
      moneyTip.setAttribute('aria-label','消费明细');
      anchor.removeAttribute('aria-describedby');
      anchor.setAttribute('aria-controls',moneyTip.id);anchor.setAttribute('aria-expanded','true');
    }else{
      moneyTip.removeAttribute('aria-label');
      anchor.setAttribute('aria-describedby',moneyTip.id);
    }
    moneyTip.hidden=false;moneyTip.scrollTop=0;placeMoneyTooltip();
  };
  try{
    const result=content();
    if(result&&typeof result.then==='function'){
      fill(['正在加载计算详情…']);
      result.then(fill,error=>fill([error.message||'详情加载失败，请重新查询。']));
    }else fill(result);
  }catch(error){fill([error.message||'详情加载失败，请重新查询。']);}
}
function leaveDetail(){
  clearTimeout(moneyHideTimer);
  if(!moneyTip.contains(document.activeElement))moneyHideTimer=setTimeout(hideMoneyTooltip,200);
}
function bindDetailTooltip(anchor,content){
  anchor.classList.add('detail-cell');anchor.tabIndex=0;
  // Paging or scrolling can put a new row under a stationary pointer and fire
  // pointerenter. Only an actual hover, focus or click should fetch a bill.
  anchor.addEventListener('pointermove',e=>{
    if(e.pointerType!=='touch')showMoneyTooltip(anchor,content);
  });
  for(const event of ['focus','click'])anchor.addEventListener(event,()=>showMoneyTooltip(anchor,content));
  anchor.addEventListener('pointerleave',e=>{if(e.pointerType!=='touch'&&moneyAnchor===anchor)leaveDetail();});
  anchor.addEventListener('blur',e=>{if(moneyAnchor===anchor&&!moneyTip.contains(e.relatedTarget))hideMoneyTooltip();});
  anchor.addEventListener('keydown',e=>{
    if(e.key!=='Enter'&&e.key!==' ')return;
    e.preventDefault();showMoneyTooltip(anchor,content);
    moneyTip.querySelector('summary')?.focus({preventScroll:true});
  });
}
moneyTip.addEventListener('pointerenter',()=>clearTimeout(moneyHideTimer));
moneyTip.addEventListener('pointerleave',e=>{if(e.pointerType!=='touch')leaveDetail();});
moneyTip.addEventListener('toggle',placeMoneyTooltip,true);
moneyTip.addEventListener('focusout',e=>{
  if(!moneyTip.contains(e.relatedTarget)&&e.relatedTarget!==moneyAnchor)hideMoneyTooltip();
});
document.addEventListener('keydown',e=>{
  if(e.key!=='Escape'||!moneyAnchor)return;
  if(moneyTip.contains(document.activeElement))moneyAnchor.focus({preventScroll:true});
  hideMoneyTooltip();
});
document.addEventListener('pointerdown',e=>{if(moneyAnchor&&!moneyTip.contains(e.target)&&!moneyAnchor.contains(e.target))hideMoneyTooltip();});
document.addEventListener('scroll',e=>{
  if(e.target===moneyTip||!moneyAnchor)return;
  const rect=moneyAnchor.getBoundingClientRect();
  if(rect.bottom<0||rect.top>innerHeight||rect.right<0||rect.left>innerWidth)hideMoneyTooltip();
  else placeMoneyTooltip();
},true);
window.addEventListener('resize',hideMoneyTooltip);
