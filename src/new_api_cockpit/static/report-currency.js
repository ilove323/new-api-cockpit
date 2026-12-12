/* Each view owns its query snapshot and temporary selections. */
window.CockpitReportCurrency=(function create(){
  let site='USD',rate=null,source='';
  const choices=new Map();
  const money=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
  const smallMoney=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:4});
  // Apply New API's display minimum only after conversion, never to source amounts or formulas.
  function formatAmount(amount){
    if(amount===0)return '0';
    const magnitude=Math.abs(amount);
    if(magnitude>=1)return money.format(amount);
    return smallMoney.format(magnitude<0.0001?Math.sign(amount)*0.0001:amount);
  }
  const numeric=value=>{
    if(value===null||value===undefined||value==='')return null;
    const result=Number(value);return Number.isFinite(result)?result:null;
  };
  const selected=(area='detail')=>choices.get(area)??site;
  function convert(value,currency=selected()){
    const amount=numeric(value);
    if(amount===null||(currency==='CNY'&&rate===null))return null;
    const result=amount*(currency==='CNY'?rate:1);
    return Number.isFinite(result)?result:null;
  }
  function formatValue(value,currency,withSymbol=true){
    const amount=numeric(value);
    if(amount===null)return '—';
    return (withSymbol?(currency==='CNY'?'¥ ':'$ '):'')+formatAmount(amount);
  }
  // Writes use a separate, explicit unit. Never infer it from a table toggle.
  function inputUnits(select,settings,preferred,legacy=false){
    const r=numeric(settings?.usd_cny_rate);
    const canUseCny=r!==null&&r>0&&r<=1000000;
    select.replaceChildren();
    const option=(value,text,disabled=false)=>{
      const item=document.createElement('option');
      item.value=value;item.textContent=text;item.disabled=disabled;select.append(item);
    };
    if(legacy)option('units','固定额度');
    option('CNY','RMB',!canUseCny);option('USD','USD',!settings);
    select.value=preferred||(settings?.default_currency==='CNY'&&canUseCny?'CNY':'USD');
    select.disabled=!settings&&!legacy;
  }
  const display={
    create,
    configure(settings){
      const value=numeric(settings?.usd_cny_rate);
      rate=value!==null&&value>0&&value<=1000000?value:null;
      source=settings?.rate_source||'';
      const next=settings?.default_currency==='CNY'&&rate!==null?'CNY':'USD';
      if(next!==site||rate===null)choices.clear();
      site=next;
    },
    selected,
    select(currency,area='detail'){
      if(!['USD','CNY'].includes(currency)||(currency==='CNY'&&rate===null))return false;
      choices.set(area,currency);return true;
    },
    convert,
    formatValue,
    inputUnits,
    format(value,area,withSymbol=true){
      const currency=selected(area);
      return formatValue(convert(value,currency),currency,withSymbol);
    },
    // A group can represent the active tab. Resolve its area on every click,
    // not when binding, so user, model and channel views never share a choice.
    bind(group,onChange,area=()=>group){
      const buttons=document.querySelectorAll('[data-'+group+'-currency]');
      const unit=button=>button.dataset[group+'Currency'];
      function sync(){
        for(const button of buttons){
          button.setAttribute('aria-pressed',String(unit(button)===selected(area())));
          button.disabled=unit(button)==='CNY'&&rate===null;
        }
      }
      for(const button of buttons)button.addEventListener('click',()=>{
        const next=unit(button),key=area();
        if(next===selected(key)||!display.select(next,key))return;
        sync();onChange();
      });
      return sync;
    },
    get currency(){return selected();},
    get unit(){return selected()==='CNY'?'RMB':'USD';},
    get symbol(){return selected()==='CNY'?'¥':'$';},
    get rate(){return rate;},
    get source(){return source;},
  };
  return display;
})();
