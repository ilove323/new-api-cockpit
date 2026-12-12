/* Each view owns its query snapshot and temporary selections. */
window.CockpitReportCurrency=(function create(){
  let site='USD',rate=null,source='',factor=null;
  const choices=new Map();
  const money=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:2});
  const smallMoney=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:4});
  // Apply New API's display minimum only after conversion, never to source amounts or formulas.
  function formatAmount(value,amount){
    if(amount===0)return '0';
    const magnitude=Math.abs(amount);
    if(magnitude>=1)return money.format(value);
    return smallMoney.format(magnitude<0.0001?Math.sign(amount)*0.0001:value);
  }
  const numeric=value=>{
    if(typeof value!=='number'&&(typeof value!=='string'||!value.trim()))return null;
    const result=Number(value);return Number.isFinite(result)?result:null;
  };
  const selected=(area='detail')=>choices.get(area)??site;
  // Preserve exact decimal ties until Intl rounds for display. A binary
  // multiplication would turn 0.35 × 7.3 into 2.5549999999999997.
  function decimal(value){
    const text=String(value).trim();
    if(text.length>160)return null;
    const match=/^([+-]?)(\d*)(?:\.(\d+))?(?:e([+-]?\d+))?$/i.exec(text);
    if(!match||(!match[2]&&!match[3]))return null;
    const fraction=match[3]||'';
    return {digits:BigInt(match[1]+match[2]+fraction),power:Number(match[4]||0)-fraction.length};
  }
  // Aggregate source decimals before conversion, including across pages.
  // Adding 16 × 0.021875 in binary gives 0.3499999999999999, one cent
  // short at a rate of 7.3. Do not round individual rows to display units.
  function addAmounts(left,right){
    const a=decimal(left),b=decimal(right);
    if(!a||!b||Math.abs(a.power)>512||Math.abs(b.power)>512)return null;
    const power=Math.min(a.power,b.power);
    const sum=a.digits*10n**BigInt(a.power-power)+b.digits*10n**BigInt(b.power-power);
    return String(sum)+(power===0?'':'e'+power);
  }
  function rateFactor(value){
    const n=numeric(value);
    return n!==null&&n>0&&n<=1000000?decimal(value):null;
  }
  function converted(value,currency,multiplier){
    const amount=numeric(value);
    if(amount===null)return null;
    if(currency==='USD')return value;
    if(currency!=='CNY'||!multiplier)return null;
    if(amount===0||(multiplier.digits===1n&&multiplier.power===0))return value;
    const input=decimal(value);
    if(!input)return null;
    return String(input.digits*multiplier.digits)+'e'+(input.power+multiplier.power);
  }
  function convert(value,currency=selected()){
    return numeric(converted(value,currency,factor));
  }
  // Only used to show a two-decimal budget draft in the opposite currency.
  // The form always submits the user's original decimal and currency.
  function oppositeDraft({amount,currency}){
    const value=numeric(amount);
    if(!factor||value===null||value<0||value>999999999999)return '';
    const {digits,power}=factor;
    const n=digits*10n**BigInt(Math.max(power,0));
    const d=10n**BigInt(Math.max(-power,0));
    const [multiplier,divisor]=currency==='USD'?[n,d]:[d,n];
    const cents=BigInt(Math.round(value*100));
    const shown=(cents*multiplier+divisor/2n)/divisor;
    return (shown/100n)+'.'+String(shown%100n).padStart(2,'0');
  }
  function formatValue(value,currency,withSymbol=true){
    const amount=numeric(value);
    if(amount===null)return '—';
    return (withSymbol?(currency==='CNY'?'¥ ':'$ '):'')+formatAmount(value,amount);
  }
  // Writes use a separate, explicit unit. Never infer it from a table toggle.
  function inputUnits(select,settings,preferred,legacy=false){
    const canUseCny=!!rateFactor(settings?.usd_cny_rate);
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
      factor=rateFactor(settings?.usd_cny_rate);
      rate=factor?Number(settings.usd_cny_rate):null;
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
    addAmounts,
    oppositeDraft,
    formatValue,
    inputUnits,
    format(value,area,withSymbol=true){
      const currency=selected(area);
      return formatValue(converted(value,currency,factor),currency,withSymbol);
    },
    formatAtRate(usd,rate){
      return formatValue(converted(usd,'CNY',rateFactor(rate)),'CNY');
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
