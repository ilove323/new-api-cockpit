/* Statistics only. The ledger, ranking and settings panels all use horizontal
 * tab lists. Changing a panel in code must also update keyboard focus order. */
function bindTabList(elements,onSelect){
  const tabs=[...elements];
  function activate(tab){
    const index=tabs.indexOf(tab);
    if(index<0||tab.disabled)return;
    for(const item of tabs){
      item.setAttribute('aria-selected',String(item===tab));
      item.tabIndex=item===tab?0:-1;
    }
    return onSelect(tab,index);
  }
  tabs.forEach((tab,index)=>{
    tab.addEventListener('click',()=>activate(tab));
    tab.addEventListener('keydown',event=>{
      if(event.altKey||event.ctrlKey||event.metaKey||event.shiftKey)return;
      const count=tabs.length;
      let next;
      switch(event.key){
        case 'ArrowRight':next=(index+1)%count;break;
        case 'ArrowLeft':next=(index+count-1)%count;break;
        case 'Home':next=0;break;
        case 'End':next=count-1;break;
        default:return;
      }
      event.preventDefault();
      tabs[next].focus();
      activate(tabs[next]);
    });
  });
  return activate;
}
