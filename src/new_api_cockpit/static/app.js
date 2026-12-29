/* Usage aggregate plus an on-demand channel split; detail filters stay local. */
const $ = id => document.getElementById(id);
let snapshot = null;
let tokenSnapshot = null;
let filteredSelectionSnapshot = null;
const usagePageSize=100;
let detailPage=null;
let detailMode = 'summary';
let modelMode = 'model';
let ranking = 'model_amount';
const tokenLabels = {total_tokens:'总 Token（去重）',input_tokens:'输入（不含缓存）',output_tokens:'输出',cache_read_tokens:'缓存读取',cache_write_tokens:'缓存写入'};
const writeLabels = {write_short_tokens:'普通写入',write_1h_tokens:'1 小时写入',write_12h_tokens:'12 小时写入'};
const mediaLabels = {image_input_tokens:'图片输入',image_cache_tokens:'图片缓存读',image_output_tokens:'图片输出',audio_input_tokens:'音频输入',audio_output_tokens:'音频输出'};
const baseTokenFields = Object.keys(tokenLabels);
const tokenFields = [...baseTokenFields,...Object.keys(writeLabels),...Object.keys(mediaLabels)];
const usageCounts = [...tokenFields,'image_count'];
const tariffNotes = ['billing_method', 'billing_unit', 'rule_multiplier', 'pricing_status', 'historical_tier', 'task_plugin'];
const methodLabels = {ratio:'倍率计费',expression:'表达式计费',fixed:'按次计费'};
const billingLabels = {token:'Token',image:'按张',request:'按次',task:'任务',dynamic:'动态计价'};
const amountOnlyPrices = ['input_price','output_price','cache_price','write_price'];
const priceFields = ['write_1h_price', 'write_12h_price', 'image_input_price', 'image_cache_price', 'image_output_price', 'audio_input_price', 'audio_output_price', 'fixed_price'];
const optionalPricing = new Set(['image_count',...priceFields,...tariffNotes]);
const modelSummaryColumns = ['group_ratio',...priceFields,...tariffNotes];
const numericDetailColumns = ['total_tokens','image_count',...modelSummaryColumns,'amount'];
const detailColumns = new Set(['username','request_count','model_name','tier_name',...numericDetailColumns,'cache_hit_rate','amount_per_million','failure_requests']);
const columnStorageKey = 'new-api-cockpit.visible-columns.v2';
let modelColumnSelection = null;
let snapshotIncludesFailures = false;
const failureMode = () => $('column-failure-requests').checked;
const failureOnly = row => Number(row.request_count)===0&&Number(row.failure_count)>0;
const numberFormats = new Map();
function number(n,digits=6){
  if(n===null||n===undefined)return '—';
  if(!numberFormats.has(digits))numberFormats.set(digits,new Intl.NumberFormat('zh-CN',{maximumFractionDigits:digits}));
  return numberFormats.get(digits).format(Number(n));
}
// Presentation only: never round the source values used by calculations or tooltips.
const currency=window.CockpitReportCurrency;
const tableMoney=value=>currency.format(value,'detail',false);
const detailAmounts=new Map();
function updateSummaryAmount(){
  const card=$('amount');
  card.textContent=currency.format(card.dataset.usd,'summary');
}
function updateRankingAmounts(){
  for(const node of $('chart').querySelectorAll('[data-usd]')){
    node.textContent=currency.format(node.dataset.usd,ranking);
  }
}
const syncSummary=currency.bind('summary',updateSummaryAmount);
const syncRanking=currency.bind('ranking',updateRankingAmounts,()=>ranking);
const syncDetail=currency.bind('detail',()=>{
  hideMoneyTooltip();
  updateDetailUnit();
  // Rates and unit prices recur across many rows. Only touch changed text;
  // retain the original cells, focus, selection and lazy detail bindings.
  const formatted=new Map();
  for(const [cell,value] of detailAmounts){
    let text=formatted.get(value);
    if(text===undefined){text=tableMoney(value);formatted.set(value,text);}
    if(cell.firstChild?.nodeType===3){
      if(cell.firstChild.data!==text)cell.firstChild.data=text;
    }else cell.textContent=text;
  }
});
function updateDetailUnit(){
  $('usage-price-unit').textContent=`价格：${currency.unit} / 百万 Token；金额：${currency.unit}`;
}
function updateCurrencies(settings){
  currency.configure(settings);
  syncSummary();syncDetail();updateDetailUnit();
  $('usage-exchange-rate').textContent=currency.rate===null?'站点汇率不可用，当前显示 USD，无法导出 RMB。':
    `1 USD = ${number(currency.rate,9)} RMB（${currency.source==='new_api_default'?'New API 默认汇率':'站点汇率'}）`;
}

const cell = (tr, value, cls='', column='') => {const td=document.createElement('td');td.textContent=value;td.className=cls;if(column)td.dataset.column=column;tr.append(td);return td;};
function moneyCell(tr,key,value,cls=''){
  const td=cell(tr,tableMoney(value),cls,key);
  if(value!=null)detailAmounts.set(td,value);
  return td;
}
const userKey=row=>row.user_id??JSON.stringify([row.username]);
function userLabels(rows){
  const names=new Map(), counts=new Map();
  for(const row of rows)names.set(userKey(row),row.username);
  for(const name of names.values())counts.set(name,(counts.get(name)||0)+1);
  for(const [id,name] of names){
    if(!name||counts.get(name)>1)names.set(id,(name||'未知用户')+'（'+(typeof id==='number'?'ID '+id:'无 ID')+'）');
  }
  return names;
}
const userCell = (tr,row,labels) => {
  const td=cell(tr,labels.get(userKey(row)),'username','username');
  if(row.display_name){const name=document.createElement('span');name.className='display-name';name.textContent=row.display_name;td.append(name);}
  return td;
};
function reportBoundaryMilliseconds(value,isEnd=false){
  if(typeof value!=='string'||!/^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?$/.test(value))return NaN;
  let time=value.replace(' ','T');
  if(time.length===10)time+=isEnd?'T23:59:59':'T00:00:00';
  return Date.parse(time+'+08:00');
}
function reportLogBounds(){
  // Use the displayed report snapshot, not unsubmitted inputs or browser timezone.
  // New API uses milliseconds in its URL and includes the selected end second.
  const start=reportBoundaryMilliseconds(snapshot?.start),end=reportBoundaryMilliseconds(snapshot?.end,true);
  return Number.isFinite(start)&&Number.isFinite(end)&&end>=start?{start,end}:null;
}
function newApiLogsURL(row,bounds=reportLogBounds()){
  if(typeof row.username!=='string'||!row.username.trim()||!bounds)return null;
  const {start,end}=bounds;
  const params=new URLSearchParams({username:row.username,type:'0',page:'1',startTime:String(start),endTime:String(end)});
  if(row.model_name)params.set('model',row.model_name);
  return '/usage-logs/common?'+params;
}
function logsCell(tr,row,bounds){
  const td=cell(tr,'','','logs'),url=newApiLogsURL(row,bounds);
  if(!url){td.textContent='—';return;}
  const link=document.createElement('a');
  link.href=url;link.target='_blank';link.rel='noopener noreferrer';link.className='usage-log-link';link.textContent='查看日志';
  link.title=`查看 ${row.username}${row.model_name?' · '+row.model_name:''} 在当前统计周期内的全部日志，不限档位或令牌`;
  link.setAttribute('aria-label',`${link.title}（新标签页）`);
  td.append(link);
}
function aggregateModels(data){
  const grouped=new Map();
  for(const row of data){
    const key=JSON.stringify([userKey(row),detailMode==='token'?row.token_id:null]);
    if(!grouped.has(key))grouped.set(key,[]);
    grouped.get(key).push(row);
  }
  const hiddenPrices=Object.fromEntries([...amountOnlyPrices,...modelSummaryColumns].map(field=>[field,null]));
  return [...grouped.values()].map(rows=>({
    ...rows[0],...sumRows(rows),...hiddenPrices,model_name:'',tier_name:'-',_sourceRows:rows
  }));
}
function selectedRows(){
  if(!snapshot)return [];
  const users=selectedFilterValues('user'),models=selectedFilterValues('model');
  const rows=filteredSelectionSnapshot?.rows??(detailMode==='token'?tokenSnapshot?.rows:snapshot.rows)??[];
  const filtered=rows.filter(r=>(failureMode()||!failureOnly(r))&&(!users.size||users.has(ownerOption(r)))&&(!models.size||models.has(modelOption(r.model_name))));
  return modelMode==='summary'?aggregateModels(filtered):filtered;
}
function visibleColumns(){
  return new Set([...document.querySelectorAll('[data-column-toggle]:checked')].map(input=>input.dataset.columnToggle));
}
function saveVisibleColumns(){
  const visible=visibleColumns();
  if(modelMode==='summary'&&modelColumnSelection)modelColumnSelection.forEach(column=>visible.add(column));
  try{localStorage.setItem(columnStorageKey,JSON.stringify([...visible]));}catch{}
}
function hiddenModelColumns(){
  return new Set(modelMode==='summary'?['model_name','tier_name',...modelSummaryColumns]:[]);
}
function visibleColumnCount(visible=visibleColumns(),hidden=hiddenModelColumns()){
  return [...visible].filter(column=>!hidden.has(column)).length+(detailMode==='token'?1:0)+1;
}
function applyColumnVisibility(){
  const visible=visibleColumns();
  const hiddenByMode=hiddenModelColumns();
  document.querySelectorAll('#usage-table [data-column]').forEach(element=>{
    if(detailColumns.has(element.dataset.column))element.hidden=!visible.has(element.dataset.column)||hiddenByMode.has(element.dataset.column);
  });
  document.querySelectorAll('#usage-table [data-token-column]').forEach(element=>element.hidden=detailMode!=='token');
  const columns=visibleColumnCount(visible,hiddenByMode);
  document.querySelectorAll('#usage-table .empty').forEach(element=>element.colSpan=columns);
  $('usage-table').style.setProperty('--usage-table-min-width',Math.max(480,columns*115)+'px');
}
function loadVisibleColumns(){
  let saved;
  try{
    saved=JSON.parse(localStorage.getItem(columnStorageKey));
  }catch{}
  if(!Array.isArray(saved)||!saved.length)return;
  // Old selections of individual counts or prices now point to their tooltip cells.
  if(!saved.includes('total_tokens')&&tokenFields.some(key=>saved.includes(key)))saved.push('total_tokens');
  if(!saved.includes('amount')&&amountOnlyPrices.some(key=>saved.includes(key)))saved.push('amount');
  document.querySelectorAll('[data-column-toggle]').forEach(input=>input.checked=saved.includes(input.dataset.columnToggle));
}
function selectedFilterValues(id){
  return new Set([...document.querySelectorAll(`#${id}-options input:checked`)].map(input=>input.value));
}
function updateFilterSummary(id,placeholder){
  const selected=[...document.querySelectorAll(`#${id}-options input:checked`)];
  const summary=$(`${id}-summary`);
  summary.textContent=!selected.length?placeholder:selected.length===1?selected[0].dataset.label:`已选 ${selected.length} 项`;
  summary.title=selected.map(input=>input.dataset.label).join('、');
}
function populateFilter(id,placeholder,values,label,change=()=>{if(snapshot){viewVersion++;renderDetailView();}}){
  const options=$(`${id}-options`),selected=selectedFilterValues(id);
  // A filter with no hits in a new interval must stay selected until
  // explicitly cleared. Dropping it would silently widen the export.
  const available=new Set(values);
  const missing=new Map([...options.querySelectorAll('input:checked')].filter(el=>!available.has(el.value)).map(el=>[el.value,el.dataset.label]));
  options.replaceChildren();options.setAttribute('aria-busy','false');
  const search=document.createElement('input');
  search.type='search';search.className='filter-search';search.placeholder='输入关键字筛选';search.autocomplete='off';search.setAttribute('aria-label',`筛选${placeholder.replace('全部','')}`);
  options.append(search);
  [...values,...missing.keys()].forEach(value=>{
    const text=missing.get(value)??label(value),row=document.createElement('label'),input=document.createElement('input');
    input.type='checkbox';input.value=value;input.dataset.label=text;input.checked=selected.has(value);
    input.addEventListener('change',()=>{updateFilterSummary(id,placeholder);change();});
    row.append(input,document.createTextNode(text));options.append(row);
  });
  const empty=document.createElement('p');empty.className='filter-empty';empty.textContent='无匹配选项';empty.hidden=true;options.append(empty);
  const all=document.createElement('button');all.type='button';all.textContent='全部';
  all.addEventListener('click',()=>{
    options.querySelectorAll('input:checked').forEach(input=>input.checked=false);
    updateFilterSummary(id,placeholder);change();
  });
  options.append(all);
  search.addEventListener('input',()=>{
    const keyword=search.value.trim().toLocaleLowerCase('zh-CN');let matches=0;
    options.querySelectorAll('label').forEach(row=>{
      const matched=!keyword||row.textContent.toLocaleLowerCase('zh-CN').includes(keyword);
      row.hidden=!matched;
      row.style.display=matched?'':'none';
      if(matched)matches++;
    });
    empty.hidden=matches!==0;
    empty.style.display=matches?'none':'';
  });
  updateFilterSummary(id,placeholder);
}
function populateTokenFilter(tokenOptions){
  const counts=new Map();
  tokenOptions.forEach(row=>counts.set(row.token_name,(counts.get(row.token_name)||0)+1));
  const labels=new Map(tokenOptions.map(row=>[String(row.token_id),counts.get(row.token_name)>1?`${row.token_name}（ID ${row.token_id}）`:row.token_name]));
  populateFilter('token','全部令牌',[...labels.keys()].sort((a,b)=>labels.get(a).localeCompare(labels.get(b))),value=>labels.get(value),refreshSelection);
}
function populateGroupFilter(groupOptions){
  populateFilter('group','全部分组',groupOptions.map(row=>row.group_name),value=>value||'未分组',refreshSelection);
}
// Optional table columns never change Excel exports.
function optionalCells(tr,row){
  const read=Number(row.cache_read_tokens),denominator=Number(row.input_tokens)+read;
  cell(tr,row.cache_read_tokens!==null&&row.input_tokens!==null&&denominator>0?number(read/denominator*100,2)+'%':'—','','cache_hit_rate');
  const tokens=Number(row.total_tokens);
  const perMillion=tokens>0?Number(row.amount)/tokens*1000000:null;
  moneyCell(tr,'amount_per_million',perMillion);
  const lines=Object.entries(row.failure_codes||{}).map(([code,count])=>`${code} ${number(count,0)}次`);
  cell(tr,lines.length?lines.join('\n'):'—','failure-requests','failure_requests');
}
function sumRows(data) {
  const total={amount:0,request_count:0,metadata_error_count:0,failure_count:0,failure_codes:{},...Object.fromEntries(usageCounts.map(k=>[k,baseTokenFields.includes(k)?0:null]))};
  data.forEach(r=>{
    total.metadata_error_count+=Number(r.metadata_error_count||0);
    total.amount=currency.addAmounts(total.amount,r.amount);total.request_count+=Number(r.request_count);total.failure_count+=Number(r.failure_count||0);
    usageCounts.forEach(k=>{
      if(baseTokenFields.includes(k))total[k]=total[k]===null||r[k]==null?null:total[k]+Number(r[k]);
      else if(r[k]!=null)total[k]=(total[k]??0)+Number(r[k]);
    });
    for(const [code,count] of Object.entries(r.failure_codes||{}))total.failure_codes[code]=(total.failure_codes[code]||0)+Number(count);
  });
  return total;
}
function tokenCell(tr,row,title){
  const anchor=cell(tr,number(row.total_tokens,0),'','total_tokens');
  bindDetailTooltip(anchor,()=>{
    // The report already deduplicates tokens. Cache and media details can overlap.
    const pairs=labels=>Object.entries(labels).map(([key,label])=>[label,number(row[key],0)]);
    const lines=[title,...pairs(tokenLabels)];
    if(row.cache_write_tokens>0)lines.push('缓存写入明细',...pairs(writeLabels));
    if(Object.keys(mediaLabels).some(key=>row[key]!=null))lines.push('多模态明细',...pairs(mediaLabels));
    return lines;
  });
}
function renderSummary(data) {
  const total=sumRows(data);
  $('amount').dataset.usd=String(total.amount);
  updateSummaryAmount();
  baseTokenFields.forEach(k=>$(k).textContent=number(total[k],0));
  const seconds=Number(snapshot.totals.duration_seconds);
  $('tpm').textContent=number(total.total_tokens===null?null:total.total_tokens*60/seconds,2);
  $('rpm').textContent=number(total.request_count*60/seconds,4);
  $('counts').textContent=`${new Set(data.map(userKey)).size} / ${new Set(data.map(r=>r.model_name)).size}`;
}
function renderDetails(data=selectedRows()) {
  // Keep the complete filtered result for totals, model aggregation and
  // Excel. Only physical rows, links and tooltip bindings are paginated.
  detailPage={all:data,total:sumRows(data),labels:userLabels(data),index:0};
  showDetailPage(0);
}
function showDetailPage(index){
  if(!detailPage)return;
  const {all,total,labels}=detailPage, pages=Math.max(1,Math.ceil(all.length/usagePageSize));
  index=Math.max(0,Math.min(index,pages-1));
  detailPage.index=index;
  const offset=index*usagePageSize,data=all.slice(offset,offset+usagePageSize);
  const prev=$('usage-prev'),next=$('usage-next');
  $('usage-pagination').hidden=pages<=1;
  $('usage-page').textContent=`${number(offset+1,0)}–${number(offset+data.length,0)} / ${number(all.length,0)} 条 · 第 ${index+1} / ${pages} 页`;
  const focus=document.activeElement;
  prev.disabled=index===0;next.disabled=index===pages-1;
  if(focus===next&&next.disabled&&!prev.disabled)prev.focus();
  if(focus===prev&&prev.disabled&&!next.disabled)next.focus();
  hideMoneyTooltip();
  detailAmounts.clear();
  $('usage-viewport').scrollTop=0;
  const visible=visibleColumns();
  const rendered=key=>!optionalPricing.has(key)||visible.has(key);
  const fields=numericDetailColumns.filter(rendered);
  const rows=$('rows'),totals=$('totals'),bounds=reportLogBounds();
  rows.replaceChildren();totals.replaceChildren();
  for(let i=0;i<data.length;i++) {
    const r=data[i],tr=document.createElement('tr');
    if(i===0 || data[i-1].user_id!==r.user_id || data[i-1].username!==r.username) {
      let end=i+1;while(end<data.length && data[end].user_id===r.user_id && data[end].username===r.username)end++;
      userCell(tr,r,labels).rowSpan=end-i;
    }
    if(detailMode==='token')cell(tr,r.token_name||'未知令牌','token-name');
    cell(tr,number(r.request_count,0),'','request_count');cell(tr,r.model_name||(modelMode==='summary'?'':'未知模型'),'model','model_name');cell(tr,r.tier_name||'-','','tier_name');
    for(const key of fields){
      if(key==='total_tokens'){
        tokenCell(tr,r,[labels.get(userKey(r)),detailMode==='token'&&r.token_name,r.model_name].filter(Boolean).join(' · '));
      }else if(priceFields.includes(key)){
        moneyCell(tr,key,r[key],'price-breakdown');
      }else if(tariffNotes.includes(key)){
        const value=key==='billing_method'?methodLabels[r[key]]:key==='billing_unit'?billingLabels[r[key]]:r[key];
        cell(tr,value??'—','',key);
      }else if(key==='amount'){
        bindDetailTooltip(moneyCell(tr,key,r.amount),()=>modelMode==='summary'?totalMoneyFormula(r._sourceRows,r.amount):(r.report_id?lazyRowMoneyFormula(r):rowMoneyFormula(r)));
      }else cell(tr,number(r[key],key==='image_count'?0:6),'',key);
    }
    optionalCells(tr,r);
    logsCell(tr,r,bounds);
    rows.append(tr);
  }
  if(!data.length){const tr=document.createElement('tr');cell(tr,failureMode()?'该时间范围内暂无消费或失败请求':'该时间范围内暂无消费记录','empty').colSpan=visibleColumnCount();rows.append(tr);}
  const tr=document.createElement('tr');cell(tr,pages>1?'全部匹配合计':'总计','','username');if(detailMode==='token')cell(tr,'','token-name');cell(tr,number(total.request_count,0),'','request_count');cell(tr,'','','model_name');cell(tr,'','','tier_name');
  tokenCell(tr,total,'全部匹配合计');
  if(rendered('image_count'))cell(tr,number(total.image_count,0),'','image_count');
  for(const key of modelSummaryColumns.filter(rendered))cell(tr,'','',key);
  const totalCell=moneyCell(tr,'amount',total.amount);
  bindDetailTooltip(totalCell,()=>totalMoneyFormula(all,total.amount));
  optionalCells(tr,total);
  cell(tr,'','','logs');
  totals.append(tr);
  applyColumnVisibility();
}
$('usage-next').addEventListener('click',()=>{if(detailPage)showDetailPage(detailPage.index+1);});
$('usage-prev').addEventListener('click',()=>{if(detailPage)showDetailPage(detailPage.index-1);});
$('usage-pagination').addEventListener('keydown',event=>{
  if(!detailPage||event.altKey||event.ctrlKey||event.metaKey)return;
  const target={ArrowRight:detailPage.index+1,ArrowLeft:detailPage.index-1,Home:0,End:Infinity}[event.key];
  if(typeof target==='number'){event.preventDefault();showDetailPage(target);}
});
function setDetailMode(mode){
  detailMode=mode;
  document.querySelectorAll('[data-detail-mode]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.detailMode===mode)));
}
function setModelMode(mode){
  const toggles=[...document.querySelectorAll('[data-column-toggle]')].filter(input=>modelSummaryColumns.includes(input.dataset.columnToggle));
  if(mode==='summary'&&modelMode!=='summary'){
    modelColumnSelection=new Set(toggles.filter(input=>input.checked).map(input=>input.dataset.columnToggle));
    toggles.forEach(input=>{input.checked=false;input.disabled=true;});
  }else if(mode==='model'&&modelMode==='summary'){
    toggles.forEach(input=>{input.disabled=false;input.checked=modelColumnSelection?.has(input.dataset.columnToggle)??false;});
    modelColumnSelection=null;
  }
  modelMode=mode;
  document.querySelectorAll('[data-model-mode]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.modelMode===mode)));
}
function updateReportStatus(rows=selectedRows()){
  const label=modelMode==='summary'?(detailMode==='token'?'用户令牌汇总':'用户汇总'):(detailMode==='token'?'用户令牌模型汇总':'用户模型汇总');
  $('status').className='';
  $('status').textContent=`${snapshot.start.replace('T',' ')} 至 ${snapshot.end.replace('T',' ')} · ${rows.length} 条${label}`;
  if(rows.some(r=>r.metadata_error_count))$('status').textContent+=' · 部分日志元数据损坏：金额保留，无法确认的用量显示为 —';
  if(modelMode==='model'&&rows.some(r=>r.request_count>0&&!r.metadata_error_count&&!r.fixed_price&&(!r.billing_unit||r.billing_unit==='unknown')&&r.input_price===null)){
    $('status').textContent+=' · 部分请求缺少历史价格，消费金额按日志显示';
  }
}
function renderDetailView(){
  const rows=selectedRows();
  renderDetails(rows);updateReportStatus(rows);
}
function reportParams(report,includeFailures=false){
  const params=new URLSearchParams({start:report.start,end:report.end});
  if(includeFailures)params.set('include_failures','1');
  return params;
}
const filterTitle={user:'全部用户',model:'全部模型',token:'全部令牌',group:'全部分组'};
const remoteChoice=()=>({token:[...selectedFilterValues('token')].sort(),group:[...selectedFilterValues('group')].sort()});
const hasRemote=choice=>choice.token.length>0||choice.group.length>0;
const ownerOption=row=>row.user_id==null?'unowned:'+JSON.stringify(row.username??null):String(row.user_id);
const modelOption=name=>name==null?'null':'model:'+name;
let appliedChoice={token:[],group:[]},activeQuery=null,activeDetail=null;
let viewVersion=0;
function restoreRemote(){
  for(const id of ['token','group']){
    const selected=new Set(appliedChoice[id]);
    for(const label of $(id+'-options').querySelectorAll('label')){
      const input=label.children[0];input.checked=selected.has(input.value);
    }
    updateFilterSummary(id,filterTitle[id]);
  }
}
function populateLocalFilters(data){
  const names=userLabels(data),users=new Map(),models=new Map();
  for(const row of data){
    const name=names.get(userKey(row));
    users.set(ownerOption(row),row.display_name?name+'（'+row.display_name+'）':name);
    models.set(modelOption(row.model_name),row.model_name||'未知模型');
  }
  for(const [id,labels] of [['user',users],['model',models]]){
    const options=[...labels.keys()].sort((a,b)=>labels.get(a).localeCompare(labels.get(b)));
    populateFilter(id,filterTitle[id],options,value=>labels.get(value));
  }
}
function updateExports(){
  const disabled=!snapshot||!!activeQuery||currency.rate===null;
  $('export').disabled=disabled;
  $('export-filtered').disabled=disabled||!!activeDetail;
}
function job(){
  const controller=typeof AbortController==='function'?new AbortController():null;
  return {epoch:Scope.epoch,signal:controller?.signal,cancel:()=>controller?.abort()};
}
function selectionRequest(params,choice,mode,local=false){
  const lists={};
  function add(key,value){(lists[key]??=[]).push(value);}
  for(const id of choice.token){
    if(id==='null')params.set('missing_token','1');else add('token_id',id);
  }
  for(const group of choice.group)add('group',group);
  if(mode==='token')params.set('by_token','1');
  if(local){
    params.set('export_scope','filtered');params.set('model_mode',modelMode);
    for(const value of selectedFilterValues('user')){
      if(!value.startsWith('unowned:'))add('user_id',value);
      else{
        const name=JSON.parse(value.slice(8));
        if(name===null)params.set('missing_user','1');else add('unowned_user',name);
      }
    }
    for(const value of selectedFilterValues('model')){
      if(value==='null')params.set('missing_model','1');else add('model',value.slice(6));
    }
  }
  const full=new URLSearchParams(params);
  for(const [key,values] of Object.entries(lists))for(const value of values)full.append(key,value);
  // Large selections must not be truncated by a reverse proxy's request-line limit.
  if(full.toString().length<6000)return {params:full,options:{}};
  return {params,options:{method:'POST',headers:{'Content-Type':'application/json','X-Statistics-Request':'1'},body:JSON.stringify(lists)}};
}
async function readReport(path,params,options,fallback){
  const response=await Scope.request('/cockpit/api/statistics/usage'+path+'?'+params,options);
  if(!response.ok){let msg=fallback;try{msg=(await response.json()).error||msg;}catch{}throw new Error(msg);}
  const result=await response.json();
  if(!Array.isArray(result.rows)||result.start!==params.get('start')||result.end!==params.get('end')||
     (result.scope&&String(result.scope.id)!==String(Scope.current.id)))throw new Error('报表范围不匹配，请重新查询。');
  return result;
}
async function detailPart(report,failures,mode,choice,signal){
  const filtered=hasRemote(choice);
  if(!filtered&&mode!=='token')return null;
  if(!filtered&&report===snapshot&&tokenSnapshot)return tokenSnapshot;
  const base=reportParams(report,failures);base.set('details','lazy');
  const {params,options}=selectionRequest(base,choice,mode);
  return readReport(filtered?'/by-selection':'/by-token',params,{...options,signal},filtered?'筛选查询失败，请重试':'分令牌查询失败，请重试');
}
function commitDetail(mode,choice,part){
  appliedChoice=choice;
  filteredSelectionSnapshot=hasRemote(choice)?part:null;
  if(!hasRemote(choice)&&mode==='token')tokenSnapshot=part;
  setDetailMode(mode);
  viewVersion++;
}
async function fetchOptions(path,params,signal){
  try{
    const result=await readReport('/'+path,params,{signal},'筛选项加载失败。');
    return result.rows;
  }catch{return null;}
}
// Unselected options can be expensive log scans. Load each picker only on
// first use, pinned to the visible query rather than unsent date inputs.
const pickers={
  token:{path:'tokens',populate:populateTokenFilter},
  group:{path:'groups',populate:populateGroupFilter}
};
function resetPicker(id,rows){
  const picker=pickers[id],options=$(id+'-options');
  picker.pending?.cancel();picker.pending=null;
  picker.loaded=Array.isArray(rows);
  options.setAttribute('aria-busy','false');
  if(picker.loaded)picker.populate(rows);
  else{
    options.replaceChildren();
    $(id+'-summary').textContent=filterTitle[id];$(id+'-summary').title='';
  }
}
async function openPicker(id){
  const picker=pickers[id],options=$(id+'-options');
  if(!snapshot||activeQuery||!$(id+'-filter').open||picker.pending||picker.loaded)return;
  const task=picker.pending=job(),report=snapshot;
  options.textContent='正在加载…';options.setAttribute('aria-busy','true');
  const rows=await fetchOptions(picker.path,reportParams(report,snapshotIncludesFailures),task.signal);
  if(picker.pending!==task||snapshot!==report||task.epoch!==Scope.epoch)return;
  picker.pending=null;options.setAttribute('aria-busy','false');
  if(rows===null){options.textContent='加载失败，重新展开可重试。';return;}
  picker.loaded=true;picker.populate(rows);
}
for(const id of Object.keys(pickers)){
  $(id+'-filter').addEventListener('toggle',()=>openPicker(id));
}
async function refreshSelection(mode=activeDetail?.mode||detailMode){
  if(!snapshot||activeQuery)return;
  const choice=remoteChoice(),key=JSON.stringify([mode,choice]);
  if(activeDetail?.key===key)return;
  activeDetail?.cancel();
  const task=activeDetail={...job(),key,mode};
  updateExports();
  $('status').className='';$('status').textContent='正在应用筛选…';
  try{
    const part=await detailPart(snapshot,snapshotIncludesFailures,mode,choice,task.signal);
    if(activeDetail!==task||task.epoch!==Scope.epoch)return;
    commitDetail(mode,choice,part);renderDetailView();
  }catch(error){
    if(activeDetail!==task||task.epoch!==Scope.epoch)return;
    restoreRemote();$('status').className='error';$('status').textContent=error.message;
  }finally{
    if(activeDetail===task){activeDetail=null;updateExports();}
  }
}
document.querySelectorAll('[data-detail-mode]').forEach(button=>button.addEventListener('click',()=>{
  const mode=button.dataset.detailMode;
  if(mode!==detailMode||activeDetail)return refreshSelection(mode);
}));
document.querySelectorAll('[data-model-mode]').forEach(button=>button.addEventListener('click',()=>{
  const mode=button.dataset.modelMode;
  if(mode===modelMode||activeQuery)return;
  viewVersion++;
  setModelMode(mode);
  if(snapshot)renderDetailView();
  else applyColumnVisibility();
}));
function render() {
  updateCurrencies(snapshot.currency_display);
  // Failure-only dimensions belong to the optional detail column, not usage metrics/rankings.
  const data=snapshot.rows.filter(row=>Number(row.request_count)>0);
  renderSummary(data);
  renderDetailView();
  return renderRanking(data);
}
function renderRanking(data) {
  $('ranking-currency').hidden=ranking==='user_tokens';
  syncRanking();
  if(ranking==='channel_flow')return window.CockpitChannelFlow.show($('chart'),{start:snapshot.start,end:snapshot.end});
  window.CockpitChannelFlow?.hide();
  $('chart').setAttribute('aria-busy','false');
  const models=new Map();data.forEach(r=>models.set(r.model_name,currency.addAmounts(models.get(r.model_name)??0,r.amount)));
  const tokens=ranking==='user_tokens';
  const entries=ranking==='model_amount'?[...models].map(([name,value])=>[name||'未知模型',value]).sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0])):
    rankingsForSelection(data,ranking).map(r=>[r.username,r[tokens?'total_tokens':'amount']]);
  const max=Math.max(...entries.map(e=>e[1]),1);
  $('chart').replaceChildren();
  if(!entries.length){$('chart').textContent='该时间范围内暂无消费记录';return;}
  let rank=0;
  for(const [model,amount] of entries){
    const row=document.createElement('div');row.className='bar-row';
    const label=document.createElement('span');label.className='bar-label';label.textContent=`${++rank}. ${model}`;label.title=model;
    const track=document.createElement('div');track.className='bar-track';const bar=document.createElement('div');bar.className='bar';bar.style.width=`${(amount||0)/max*100}%`;track.append(bar);
    const val=document.createElement('span');val.className='bar-value';
    if(!tokens)val.dataset.usd=String(amount);
    val.textContent=tokens?number(amount,0)+' Token':currency.format(amount,ranking);
    row.append(label,track,val);$('chart').append(row);
  }
}
function rankingsForSelection(data,type){
  const field=type==='user_tokens'?'total_tokens':'amount',users=new Map();
  const labels=userLabels(data);
  for(const row of data){
    const id=userKey(row),value=users.get(id);
    users.set(id,value===null||row[field]===null?null:
      field==='amount'?currency.addAmounts(value??0,row[field]):(value??0)+Number(row[field]));
  }
  return [...users].map(([id,value])=>({username:labels.get(id),[field]:value})).sort((a,b)=>(a[field]===null)-(b[field]===null)||(b[field]||0)-(a[field]||0)||a.username.localeCompare(b.username));
}
bindTabList(document.querySelectorAll('[data-ranking]'),tab=>{
  ranking=tab.dataset.ranking;
  $('chart').setAttribute('aria-labelledby',tab.id);
  if(ranking!=='channel_flow')window.CockpitChannelFlow?.hide();
  if(snapshot)return renderRanking(snapshot.rows.filter(row=>Number(row.request_count)>0));
});
async function query(event,range){
  event?.preventDefault();if(!Scope.current)return;
  const includeFailures=failureMode();
  const params=new URLSearchParams(range||{start:$('start').value,end:$('end').value});
  if(includeFailures)params.set('include_failures','1');
  const key=params.toString();
  if(activeQuery?.key===key)return;
  activeQuery?.cancel();
  if(activeDetail){activeDetail.cancel();activeDetail=null;restoreRemote();}
  const current=activeQuery={...job(),key},choice=remoteChoice(),mode=detailMode;
  const valid=()=>activeQuery===current&&Scope.epoch===current.epoch;
  $('detail-panel').inert=true;
  $('query').setAttribute('aria-busy','true');
  $('column-failure-requests').disabled=true;
  updateExports();$('status').className='';$('status').textContent='正在查询…';
  try{
    const report=readReport('',new URLSearchParams(key+'&details=lazy'),{signal:current.signal},'查询失败，请重试');
    // Only active filters need revalidation before the new view can commit.
    const options=id=>choice[id].length?fetchOptions(pickers[id].path,params,current.signal):null;
    const tokens=options('token'),groups=options('group');
    const result=await report;
    if(!valid())return;
    if(!result.totals||!result.updated_at)throw new Error('报表不完整，请重新查询。');
    // Do not publish any part of the new interval until every required read
    // succeeded. Optional pickers can finish later without blocking totals.
    const [part,tokenRows,groupRows]=await Promise.all([
      detailPart(result,includeFailures,mode,choice,current.signal),
      tokens,groups
    ]);
    if(!valid())return;
    if((choice.token.length&&!tokenRows)||(choice.group.length&&!groupRows))throw new Error('筛选项加载失败，请重新查询。');
    snapshot=result;snapshotIncludesFailures=includeFailures;tokenSnapshot=null;
    commitDetail(mode,choice,part);
    resetPicker('token',tokenRows);resetPicker('group',groupRows);
    populateLocalFilters(result.rows);
    $('updated').textContent='更新于 '+snapshot.updated_at.replace('T',' ').slice(0,19)+' 北京时间';
    window.CockpitChannelFlow?.reset();render();
  }catch(error){
    if(!valid())return;
    current.cancel();
    if(snapshot){
      $('column-failure-requests').checked=snapshotIncludesFailures;saveVisibleColumns();applyColumnVisibility();
    }
    $('status').className='error';
    $('status').textContent=error.message+(snapshot?' 仍显示 '+snapshot.start.replace('T',' ')+' 至 '+snapshot.end.replace('T',' ')+' 的结果。':'');
  }finally{
    if(valid()){
      activeQuery=null;$('detail-panel').inert=false;
      for(const id of Object.keys(pickers))openPicker(id);
      $('query').setAttribute('aria-busy','false');$('column-failure-requests').disabled=false;updateExports();
    }
  }
}
document.querySelectorAll('[data-preset]').forEach(button=>button.addEventListener('click',()=>{
  const range=presetRange(button.dataset.preset);$('start').value=range.start;$('end').value=range.end;
  document.querySelectorAll('[data-preset]').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
  query();
}));
for(const id of ['start','end'])$(id).addEventListener('input',()=>document.querySelectorAll('[data-preset]').forEach(b=>b.setAttribute('aria-pressed','false')));
$('query').addEventListener('submit',query);
function columnSelectionChanged(rebuild=false){
  saveVisibleColumns();
  if(rebuild&&detailPage)showDetailPage(detailPage.index);
  else applyColumnVisibility();
  // Use the displayed report's range, not unsubmitted edits in the time inputs.
  if(snapshot&&failureMode()!==snapshotIncludesFailures)return query(undefined,{start:snapshot.start,end:snapshot.end});
}
document.querySelectorAll('[data-column-toggle]').forEach(input=>input.addEventListener('change',()=>{
  if(!document.querySelector('[data-column-toggle]:checked'))input.checked=true;
  return columnSelectionChanged(optionalPricing.has(input.dataset.columnToggle));
}));
$('show-all-columns').addEventListener('click',()=>{document.querySelectorAll('[data-column-toggle]:not(:disabled)').forEach(input=>input.checked=true);return columnSelectionChanged(true);});
async function downloadReport(filtered){
  if(!snapshot||activeQuery||currency.rate===null||(filtered&&activeDetail))return;
  const version=viewVersion,epoch=Scope.epoch;
  const valid=()=>version===viewVersion&&epoch===Scope.epoch&&!activeQuery&&(!filtered||!activeDetail);
  const params=reportParams(snapshot);
  params.set('export_scope','ledger');
  const request=filtered?selectionRequest(params,appliedChoice,detailMode,true):{params,options:{}};
  const url=Scope.url('/cockpit/api/statistics/export?'+request.params);
  try{
    await window.CockpitAuth?.ensure();
    if(!valid())return;
    if(!request.options.body){window.location.assign(url);return;}
    const response=await fetch(url,request.options);
    if(!response.ok||!response.headers.get('Content-Type')?.includes('spreadsheetml'))throw new Error('明细导出失败，请检查筛选项。');
    const blob=await response.blob();
    if(!valid())return;
    const link=document.createElement('a');
    link.download='usage_'+Scope.current.id+'_'+snapshot.start.slice(0,10)+'_筛选明细_RMB.xlsx';
    link.href=URL.createObjectURL(blob);link.click();setTimeout(()=>URL.revokeObjectURL(link.href),60000);
  }catch(error){if(valid()){$('status').className='error';$('status').textContent=error.message;}}
}
$('export').addEventListener('click',()=>downloadReport(false));
$('export-filtered').addEventListener('click',()=>downloadReport(true));
loadVisibleColumns();applyColumnVisibility();
// Reset every ledger-dependent view before starting requests for the next ledger.
window.addEventListener('scopechange',()=>{
  activeQuery?.cancel();activeDetail?.cancel();activeQuery=activeDetail=null;
  appliedChoice={token:[],group:[]};viewVersion++;
  window.CockpitChannelFlow?.reset();
  hideMoneyTooltip();
  detailAmounts.clear();delete $('amount').dataset.usd;
  detailPage=null;$('usage-pagination').hidden=true;$('usage-page').textContent='';
  snapshot=null;snapshotIncludesFailures=false;tokenSnapshot=null;filteredSelectionSnapshot=null;
  for(const id of Object.keys(pickers)){resetPicker(id,null);$(id+'-filter').open=false;}
  for(const key of ['user','model']){
    $(key+'-options').replaceChildren();populateFilter(key,filterTitle[key],[],x=>x);
  }
  $('usage-exchange-rate').textContent='';
  for(const id of ['rows','totals','chart'])$(id).replaceChildren();
  document.querySelectorAll('.metrics strong').forEach(el=>el.textContent='—');
  $('updated').textContent='北京时间';updateExports();
  document.querySelectorAll('[data-detail-mode]').forEach(el=>el.disabled=false);
  query();
});
updateExports();
// A deferred script already has a complete DOM. Start the ledger read now;
// scopechange is dispatched asynchronously after the remaining handlers bind.
if(document.readyState==='interactive'||document.readyState==='complete')Scope.init();
else window.addEventListener('DOMContentLoaded',()=>Scope.init(),{once:true});
