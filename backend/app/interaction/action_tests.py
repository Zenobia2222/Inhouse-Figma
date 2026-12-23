"""Interaction acceptance checks against an independent DOM readout."""
from __future__ import annotations
import re

OBSERVE = """a=>{
 const els=Array.from(document.body.querySelectorAll('*')), el=els[a.id], t=els[a.target];
 function state(x) {
   if(!x)return null;
   const r=x.getBoundingClientRect();
   return {
     visible:x.checkVisibility({visibilityProperty:true,opacityProperty:true})&&!!x.getClientRects().length,
     inView:r.bottom>0&&r.right>0&&r.top<innerHeight&&r.left<innerWidth,
     pressed:x.getAttribute('aria-pressed'), selected:x.getAttribute('aria-selected'),
     expanded:x.getAttribute('aria-expanded'),disabled:x.getAttribute('aria-disabled')==='true',
     text:x.textContent.trim().slice(0,600), amount:x.getAttribute('data-quantity')
   };
 }
 return {control:state(el),target:state(t),owner:state(els[a.owner])};
}"""


def require(value, reason):
    if not value:
        raise ValueError(reason)


async def _form_probe(page,action,ctrl):
    fields=await page.evaluate("""a=>{
      let all=Array.from(document.body.querySelectorAll('*'));
      return Array.from(all[a.target].querySelectorAll('input,select,textarea')).filter(x=>
       !x.disabled && x.checkVisibility({visibilityProperty:true}) &&
       !['button','hidden','reset','submit','image'].includes(x.type)).map(x=>
       [all.indexOf(x),x.type,x.value,x.required,x.checked]);
    }""",action)
    require(bool(fields),'missing_fields')
    explicit=any(x[3] for x in fields) or len(fields)==1
    loc=lambda idx:page.locator('body *').nth(idx)
    for idx,kind,_,required,_ in fields:
        if kind not in ('email','text','tel','url','search','textarea','password','number'):
            raise ValueError('unverified_field_type')
        await loc(idx).fill('')
    if explicit:
        await ctrl.click()
        require(await page.locator('[aria-invalid=true]:visible').count()>0 and
                await ctrl.get_attribute('aria-disabled')!='true','invalid_input_accepted')
        # Correct in-place, without reloading or undoing the error.
    for idx,kind,value,_,_ in fields:
        candidate={'email':'reader@example.invalid','tel':'12025550123','number':'1',
                   'url':'https://example.invalid','password':'LocalOnly84'}.get(kind,'Sample')
        await loc(idx).fill(candidate)
    await ctrl.click()
    require(await ctrl.get_attribute('aria-disabled')=='true','form_not_committed')
    for idx,*_ in fields:
        require(await loc(idx).is_disabled(),'edit_after_commit')
    await page.keyboard.press('Escape')
    for idx,_,old,*_ in fields:
        require(await loc(idx).is_enabled(),'form_not_restored')
        await loc(idx).fill(old)
    return 'invalid_correct_submit_undo' if explicit else 'submit_undo'


async def exercise(page,action,actions=()):
    key=action['id']
    ctrl=page.locator('[data-pf-action="%d"]'%key)
    state=lambda a:page.evaluate(OBSERVE,a)
    k=action['kind']
    initial=await state(action)
    target=initial['target']
    if k in ('dismiss','remove'):
        safe=await page.evaluate("""a=>{
          const els=[...document.body.querySelectorAll('*')], t=els[a.target];
          if(!t || !t.contains(els[a.id]))return false;
          if(t.parentElement!==document.body)return true;
          return [...document.body.children].some(e=>e!==t && !e.dataset.pfLocal &&
            e.getBoundingClientRect().width>0 && e.getBoundingClientRect().height>0 &&
            e.checkVisibility({visibilityProperty:true,opacityProperty:true}));
        }""",action)
        require(safe,'would_hide_document_or_unrelated_panel')
    if k=='form':
        return await _form_probe(page,action,ctrl)
    if k=='tab' and initial['control']['selected']=='true':
        # Select a different tab first to prove that the original one can be reactivated.
        other=next(x for x in actions if x['kind']=='tab' and x['group']==action['group'] and x['id']!=key)
        await page.locator('[data-pf-action="%d"]'%other['id']).click()
        require(not (await state(action))['target']['visible'],'previous_panel_visible')
    if k=='select':
        before=await ctrl.screenshot(animations='disabled')
    if k in ('confirm','details','press'):
        # Sample the actual animation at click time, even on a heavily loaded browser.
        await ctrl.evaluate("""el=>{
          window.__pfProbe=[];
          const capture=()=>queueMicrotask(()=>{
            const effect=el.getAnimations().find(a=>a.id==='pf-press')?.effect;
            const frames=effect?.getKeyframes()||[];
            window.__pfProbe.push(new Set(frames.map(x=>x.filter)).size>1 && effect.getTiming().duration>0);
          });
          el.addEventListener('click',capture);
          window.__pfDetach=()=>el.removeEventListener('click',capture);
        }""")
    await ctrl.click(timeout=4000)
    require(not await page.locator('dialog[open], [data-pf-local] section:visible').count(),'unexpected_popup')
    now=await state(action)
    t,c=now['target'],now['control']
    if k in ('confirm','details','press'):
        require(not c['disabled'],'locked_after_press')
        await ctrl.press('Enter')
        require(await page.evaluate("()=>{window.__pfDetach();return window.__pfProbe}") == [True,True],'no_press_feedback')
        require(not await page.locator('dialog[open]').count() and not (await state(action))['control']['disabled'],'repeat_failed')
        await ctrl.evaluate("e=>e.getAnimations().filter(a=>a.id==='pf-press').forEach(a=>a.finish())")
        return 'press_repeat'
    elif k=='tab':
        for x in actions:
            if x['kind']=='tab' and x['group']==action['group']:
                s=await state(x)
                require(s['target']['visible']==(x['id']==key) and
                        (s['control']['selected']=='true')==(x['id']==key),'wrong_panel')
    elif k=='disclose':
        require(target['visible']!=t['visible'] and (c['expanded']=='true')==t['visible'],'disclosure_did_not_change')
    elif k in ('dismiss','remove'):
        require(target and target['visible'] and not t['visible'] and not c['visible'],'target_not_dismissed')
    elif k=='select':
        require(c['pressed']=='true','not_selected')
        await page.mouse.move(0,0)
        require(before!=await ctrl.screenshot(animations='disabled'),'selection_not_visible')
        if t and action.get('result'):
            require(t['visible'] and t['text']==action['result'].strip(),'selection_not_applied')
        for other in actions:
            if other['id']!=key and other['kind']==k and action['group']==other['group']:
                require((await state(other))['control']['pressed']=='false','multiple_selected')
    elif k=='toggle':
        require(c['pressed']!=initial['control']['pressed'],'switch_unchanged')
        if t and action.get('owner')!=action.get('target'):
            require(t['visible']==(c['pressed']=='true') and t['visible']!=target['visible'],'toggle_target_unchanged')
    elif k=='filter':
        entries=[x for x in actions if x['kind']=='toggle' and x.get('owner') is not None and x.get('group')==action['group']]
        require(entries and c['pressed']=='true','missing_filter_group')
        for x in entries:
            row=await state(x)
            wanted=action['mode']=='all' or (row['control']['pressed']=='true')==(action['mode']=='on')
            require(row['owner']['visible']==wanted,'wrong_filter_membership')
        if action['mode']!='all':
            for x in entries:
                if (await state(x))['owner']['visible']:
                    await page.locator('[data-pf-action="%d"]'%x['id']).click()
                    require(not (await state(x))['owner']['visible'],'filter_not_recomputed')
                    break
    elif k=='step':
        m=re.search(r'(\d+)\s*/\s*(\d+)',target['text'])
        expected=(int(m[1])-1+action['delta'])%int(m[2])+1
        require(t['visible'] and t['text']==f'{expected}/{m[2]}' and t['text']!=target['text'],'counter_not_changed')
    elif k=='jump':
        require(t and t['visible'] and t['inView'],'destination_not_visible')
    elif k=='theme':
        require(await page.locator('html').evaluate("e=>getComputedStyle(e).filter.includes('invert')"),'theme_unchanged')
    elif k=='add':
        require(c['amount']=='1','cart_count')
        await ctrl.click()
        require((await state(action))['control']['amount']=='2','cart_increment')
        if t:
            require((await state(action))['target']['text']!=target['text'],'cart_target_unchanged')
    else:
        raise ValueError('unsupported_effect')
    await page.keyboard.press('Escape')
    restored=await state(action)
    # The click can scroll. Compare state and content, not the viewport position.
    for attr in ('control','owner','target'):
        if initial[attr]:
            for field in ('visible','pressed','expanded','selected','text','amount','disabled'):
                require(initial[attr][field]==restored[attr][field],'undo_'+field)
    return k+'_undo'
