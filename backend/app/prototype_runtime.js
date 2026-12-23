/* Offline prototype. Model data is never evaluated as HTML, CSS, URLs or code. */
(function (actions) {
  'use strict';
  function ready() {
    const nodes = Array.from(document.body.querySelectorAll('*'));
    let changes = [], cart = new Map(), lastFocus;
    const originalFilter=new WeakMap();
    // A plain control has no inferred destination and never opens a platform UI.
    const pulses=new WeakMap();
    function press(el) {
      pulses.get(el)?.cancel();
      const base=getComputedStyle(el).filter;
      const effect=base==='none'?'':base+' ';
      const pulse=el.animate([{filter:effect+'brightness(.68)'},{filter:effect+'brightness(1.16)',offset:.46},{filter:base}],
        {duration:matchMedia('(prefers-reduced-motion: reduce)').matches?120:330,easing:'ease-out'});
      pulse.id='pf-press';
      pulses.set(el,pulse);
    }
    function put(el,k,v) {
      const old=el.getAttribute(k);
      changes.push(()=> old===null ? el.removeAttribute(k):el.setAttribute(k,old));
      el.setAttribute(k,v);
    }
    function style(el,k,v) {
      put(el,'style',el.getAttribute('style')||'');
      el.style.setProperty(k,v,'important');
    }
    function restore() {
      while(changes.length) changes.pop()();
      if(lastFocus)lastFocus.focus({preventScroll:true});
    }
    function emphasize(el,active) {
      put(el,'style',el.getAttribute('style')||'');
      if(!originalFilter.has(el)) originalFilter.set(el,[el.style.getPropertyValue('filter'),el.style.getPropertyPriority('filter')]);
      const [base,priority]=originalFilter.get(el);
      if(!active) {
        if(base) el.style.setProperty('filter',base,priority);
        else el.style.removeProperty('filter');
        return;
      }
      if(base) el.style.setProperty('filter',base,priority);
      else el.style.removeProperty('filter');
      const current=getComputedStyle(el).filter;
      style(el,'filter',(current==='none'?'':current+' ')+'brightness(1.18) saturate(1.18) drop-shadow(0 2px 5px rgb(0 0 0 / 25%))');
    }
    function mark(el,yes) {
      put(el,'aria-pressed',String(yes));
      if(el.getAttribute('role')==='switch')put(el,'aria-checked',String(yes));
      emphasize(el,yes);
    }
    function setText(el,s) {
      if(!el || el.children.length) return;
      const old=el.textContent;
      changes.push(()=>el.textContent=old);
      el.textContent=s;
    }
    function showCart(a,delta) {
      const before=new Map(cart);
      changes.push(()=>cart=before);
      const qty=(cart.get(a.id)||0)+delta;
      if(qty>0)cart.set(a.id,qty);else cart.delete(a.id);
      const list=actions.filter(x=>cart.has(x.id));
      const count=list.reduce((n,x)=>n+cart.get(x.id),0);
      const amount=list.reduce((n,x)=>n+cart.get(x.id)*x.price,0);
      const text=count+' 件'+(amount?' · '+amount.toFixed(2):'');
      for(const t of new Set(actions.filter(x=>x.kind==='add'&&x.target!=null).map(x=>nodes[x.target]))){
        if(!t.dataset.pfOriginal)put(t,'data-pf-original',t.textContent);
        const title=t.dataset.pfOriginal;
        setText(t,/\d+/.test(title)?title.replace(/\d+/,String(count)):text);
      }
      put(nodes[a.id],'data-quantity',Math.max(0,qty));
    }
    function visible(el) {
      return el.checkVisibility({visibilityProperty:true,opacityProperty:true}) && !!el.getClientRects().length;
    }
    function show(el,yes) {
      if(yes && el.hidden) {
        const prev=el.getAttribute('hidden');
        changes.push(()=>el.setAttribute('hidden',prev));
        el.removeAttribute('hidden');
      }
      if(yes) {
        const display=getComputedStyle(el).display;
        if(display==='none') style(el,'display',el.dataset.pfDisplay||'block');
        style(el,'visibility','visible');
      } else {
        if(!el.dataset.pfDisplay)put(el,'data-pf-display',getComputedStyle(el).display);
        style(el,'display','none');
      }
      put(el,'aria-hidden',String(!yes));
    }
    function applyFilter(group,mode) {
      const entries=actions.filter(x=>x.kind==='toggle' && x.owner!=null && x.group===group);
      for(const x of entries) {
        const on=nodes[x.id].getAttribute('aria-pressed')==='true', row=nodes[x.owner];
        if(!row.hasAttribute('data-pf-removed'))show(row,mode==='all'||on===(mode==='on'));
      }
      return entries.length;
    }
    function fieldsOf(el) {
      return Array.from(el.querySelectorAll('input,textarea,select')).filter(x=>
        !x.disabled&&visible(x)&&!['button','submit','reset','hidden','image'].includes(x.type));
    }
    function run(a) {
      const el=nodes[a.id], t=nodes[a.target], group=actions.filter(x=>x.group===a.group && x.kind===a.kind);
      if(el.getAttribute('aria-disabled')==='true') return;
      lastFocus=el;
      if(['press','confirm','details','add'].includes(a.kind))press(el);
      const commit=()=>{
        put(el,'data-pf-state','done');
        if(a.kind==='form') {
          put(el,'aria-disabled','true');
          style(el,'cursor','default');
          style(el,'opacity','.66');
        }
        if(a.kind==='dismiss'||a.kind==='remove'){style(t,'display','none');put(t,'data-pf-removed','1');}
        else {
          mark(el,true);
          if(t && a.result) setText(t,a.result);
        }
      };
      switch(a.kind) {
        case 'tab': {
          for(const x of group){
            const yes=x===a;
            put(nodes[x.id],'aria-selected',String(yes));
            put(nodes[x.id],'tabindex',yes?'0':'-1');
            show(nodes[x.target],yes);
          }
          break;
        }
        case 'disclose': {
          const open=!visible(t);
          show(t,open);
          put(el,'aria-expanded',String(open));
          break;
        }
        case 'theme': {
          const active=el.getAttribute('aria-pressed')!=='true';
          mark(el,active);
          style(document.documentElement,'filter',active?'invert(1) hue-rotate(180deg)':'none');
          for(const image of document.querySelectorAll('img,video,canvas')){
            style(image,'filter',active?'invert(1) hue-rotate(180deg)':'none');
          }
          break;
        }
        case 'filter': {
          if(!applyFilter(a.group,a.mode))return;
          group.forEach(x=>mark(nodes[x.id],x===a));
          break;
        }
        case 'remove':
        case 'dismiss': commit();break;
        case 'press':
        case 'confirm':
        case 'details': break;
        case 'add': showCart(a,1);break;
        case 'select':
          if(el.getAttribute('aria-pressed')==='true')break;
          group.forEach(x=>mark(nodes[x.id],x===a));
          if(t && a.result) setText(t,a.result);
          break;
        case 'toggle': {
          const on=el.getAttribute('aria-pressed')!=='true';
          mark(el,on);
          if(t && !t.contains(el) && t!==nodes[a.owner])show(t,on);
          const applied=actions.find(x=>x.kind==='filter' && x.group===a.group &&
            nodes[x.id].getAttribute('aria-pressed')==='true');
          if(applied)applyFilter(applied.group,applied.mode);
          break;
        }
        case 'jump': {
          const x=scrollX,y=scrollY;
          changes.push(()=>scrollTo(x,y));
          t.scrollIntoView({block:'center',behavior:'instant'});
          emphasize(t,true);
          break;
        }
        case 'step': {
          const m=t.textContent.match(/(\d+)\s*\/\s*(\d+)/);
          const next=(Number(m[1])-1+a.delta+Number(m[2]))%Number(m[2])+1;
          setText(t,next+'/'+m[2]);
          break;
        }
        case 'form': {
          const fields=fieldsOf(t);
          if(!fields.length)return;
          const bad=fields.find(x=>!x.checkValidity()||
            (!x.value.trim()&&(x.required||fields.length===1)&&!['checkbox','radio'].includes(x.type)));
          if(bad){
            put(bad,'aria-invalid','true');
            bad.focus();
            style(bad,'outline','2px solid #d63e43');
          }else{
            for(const field of fields){
              if(field.getAttribute('aria-invalid')==='true') {
                put(field,'aria-invalid','false');
                style(field,'outline','none');
              }
              put(field,'disabled','');
            }
            commit();
          }
          break;
        }
      }
    }
    for(const a of actions) {
      const el=nodes[a.id];
      if(!el||el.matches(':disabled,[aria-disabled=true]')||el.closest('[inert]'))continue;
      el.dataset.pfAction=String(a.id);
      el.setAttribute('aria-label',a.label);
      if(!el.matches('button,a[href],input,[role=tab],[role=switch],[role=button]')) el.setAttribute('role','button');
      if(a.kind!=='tab')el.tabIndex=0;
      el.style.cursor='pointer';
      if(getComputedStyle(el).pointerEvents==='none') el.style.pointerEvents='auto';
      if(a.kind==='toggle') {
        const checked=el.getAttribute('aria-checked')||el.getAttribute('aria-pressed');
        el.setAttribute('aria-pressed',checked||String(a.on));
      }
      el.addEventListener('click',e=>{
        if(e.defaultPrevented)return;
        if(a.kind!=='press'||!el.matches('a[href]')||el.getAttribute('href')==='#') e.preventDefault();
        e.stopPropagation();run(a);
      });
      el.addEventListener('keydown',e=>{
        if(a.kind==='tab'&&['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){
          e.preventDefault();
          const tabs=actions.filter(x=>x.kind==='tab'&&x.group===a.group);
          const next=e.key==='Home'?0:e.key==='End'?tabs.length-1:
            (tabs.indexOf(a)+(e.key==='ArrowLeft'?-1:1)+tabs.length)%tabs.length;
          const target=nodes[tabs[next].id];target.focus();target.click();return;
        }
        if(e.key==='Enter'||e.key===' '){e.preventDefault();e.stopPropagation();el.click()}
      });
    }
    // Some independent layout groups occupy the full parent. Only pass through
    // an empty part of a transparent sibling when a real control is underneath.
    function passLayoutGap(control) {
      if (!control || !control.hasAttribute('data-pf-action')) return;
      const r=control.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2;
      if (!r.width || !r.height) return;
      const stack=document.elementsFromPoint(x,y);
      const layer=stack[0];
      if (!layer || control.contains(layer) || !stack.includes(control) ||
          !layer.matches('div,section,span') || !layer.childElementCount ||
          layer.contains(control) || layer.parentElement!==control.parentElement ||
          layer.closest('dialog,[role],[aria-modal],[popover],[inert],[tabindex],[data-pf-action],button,a,input,form,label') ||
          layer.matches('[aria-label],[onclick],[contenteditable]')) return;
      const parent=layer.parentElement.getBoundingClientRect();
      const box=layer.getBoundingClientRect();
      if (['left','top','right','bottom'].some(k=>Math.abs(box[k]-parent[k])>1)) return;
      const css=getComputedStyle(layer);
      if (css.position!=='absolute' || css.backgroundColor!=='rgba(0, 0, 0, 0)' ||
          css.backgroundImage!=='none' || css.boxShadow!=='none' || css.backdropFilter!=='none' ||
          css.filter!=='none' || css.opacity!=='1' || css.transform!=='none' ||
          !['auto','default'].includes(css.cursor) ||
          [css.borderTopWidth,css.borderLeftWidth,css.borderRightWidth,css.borderBottomWidth].some(parseFloat) ||
          ['::before','::after'].some(p=>!['none','normal'].includes(getComputedStyle(layer,p).content)) ||
          [...layer.childNodes].some(n=>n.nodeType===3 && n.textContent.trim())) return;
      const children=[...layer.children];
      if (children.some(el=>{const b=el.getBoundingClientRect();return x>=b.left && x<b.right && y>=b.top && y<b.bottom;})) return;
      const keep=children.filter(el=>getComputedStyle(el).pointerEvents==='auto');
      const prev=layer.style.pointerEvents;
      layer.style.pointerEvents='none';
      if (!control.contains(document.elementFromPoint(x,y))) {
        layer.style.pointerEvents=prev;
        return;
      }
      for (const child of keep) {
        if (getComputedStyle(child).pointerEvents==='none') child.style.pointerEvents='auto';
      }
    }
    for (const a of actions) if (a.native_check) passLayoutGap(nodes[a.id]);
    document.addEventListener('submit',e=>{
      e.preventDefault();
      const submit=actions.find(x=>x.kind==='form'&&nodes[x.target]===e.target);
      if(submit)run(submit);
    });
    document.addEventListener('keydown',e=>{if(e.key==='Escape'&&changes.length)restore()});
  }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',ready,{once:true});
  else ready();
})(__PF_PLAN__);
