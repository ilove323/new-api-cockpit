/* Shared ledger identity. Global notification requests deliberately bypass scoping. */
const Scope = (() => {
  let current=null, epoch=0, controller=new AbortController();
  const stale=()=>new DOMException('账本已切换','AbortError');
  const name=row=>row.kind==='all'?'全部':row.kind==='ungrouped'?'未分组':row.tag_value;
  function url(path){
    if(!current)throw new Error('请先选择账本');
    const target=new URL(path,location.origin);target.searchParams.set('scope_id',current.id);
    return target.pathname+target.search;
  }
  function guard(ticket){if(ticket!==epoch)throw stale();}
  async function request(path,options={}){
    const ticket=epoch;
    const signal=options.signal&&typeof AbortSignal!=='undefined'&&AbortSignal.any
      ?AbortSignal.any([controller.signal,options.signal]):controller.signal;
    const response=await fetch(url(path),{...options,signal});guard(ticket);
    return {ok:response.ok,status:response.status,json:async()=>{const data=await response.json();guard(ticket);return data;}};
  }
  function select(row){
    if(current&&String(current.id)===String(row.id))return;
    controller.abort();controller=new AbortController();epoch++;current=row;
    const target=new URL(location.href);target.searchParams.set('scope_id',row.id);history.replaceState(null,'',target);
    document.getElementById('scope-status').textContent='当前账本：'+name(row);
    window.dispatchEvent(new Event('scopechange'));
  }
  async function init(){
    try{
      const response=await fetch('/cockpit/api/statistics/scopes');if(!response.ok)throw new Error('账本列表读取失败，请刷新重试');
      const data=await response.json();const rows=data.rows;
      if(!Array.isArray(rows)||!rows.length)throw new Error('暂无可用账本');
      const order={all:0,tag:1,ungrouped:2};rows.sort((a,b)=>order[a.kind]-order[b.kind]);
      const nav=document.getElementById('scope-tabs');nav.replaceChildren();
      const buttons=rows.map(row=>{
        const button=document.createElement('button');
        button.type='button';button.setAttribute('role','tab');
        button.dataset.scopeId=String(row.id);button.textContent=name(row);
        nav.append(button);return button;
      });
      const activate=bindTabList(buttons,(_,index)=>select(rows[index]));
      const requested=new URLSearchParams(location.search).get('scope_id');
      const initial=rows.find(r=>String(r.id)===requested)||rows.find(r=>r.kind==='all')||rows[0];
      activate(buttons[rows.indexOf(initial)]);
    }catch(e){document.getElementById('scope-status').textContent=e.message;}
  }
  return {get current(){return current;},get epoch(){return epoch;},name,url,request,guard,init};
})();
