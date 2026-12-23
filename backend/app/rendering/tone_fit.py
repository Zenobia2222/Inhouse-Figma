"""Fit low-frequency tints on existing surfaces. No image or text replacement."""
import asyncio
import time
import cv2
import numpy as np
from app.layers.layer_scene import css_value

SURFACES=r"""master=>{
 const items=[];
 const path=e=>{
    let p='';
    for(;e&&e!==document.body;e=e.parentElement){
      if(!e.parentElement)return '';
      p='>:nth-child('+([].indexOf.call(e.parentElement.children,e)+1)+')'+p;
    }
    return 'body'+p;
 };
 for(const el of document.querySelectorAll(master?'[data-layer]':'body,body *')){
   if(!(el instanceof HTMLElement)||el.matches('img,svg,video,canvas,button,a,textarea,input,[role=button]'))continue;
   const r=el.getBoundingClientRect(),s=getComputedStyle(el);
   if(r.width<innerWidth*.20||r.height<innerHeight*.058||r.width<175||r.height<52||
      r.top<-.5||r.left<-.5||r.right>innerWidth+.5||r.bottom>innerHeight+.5||
      s.visibility!=='visible'||s.opacity<.94||s.transform!=='none'||s.mixBlendMode!=='normal'||
      s.backgroundImage.includes('url(')||s.backgroundClip==='text'||s.maskImage!=='none'||
      (s.backgroundImage==='none'&&s.backgroundColor==='rgba(0, 0, 0, 0)'))continue;
   if(master && el.childElementCount>0)continue;
   const sel=master?el.dataset.layer:path(el);
   if(!sel||sel.length>180)continue;
   const bg=s.backgroundImage;
   if(bg!=='none' && (s.backgroundSize.includes(',')||
      !['auto','cover','100% 100%'].includes(s.backgroundSize)))continue;
   items.push({sel,bg,box:[r.left,r.top,r.width,r.height].map(Math.round)});
   if(items.length>=10)break;
 }
 return items.sort((a,b)=>b.box[2]*b.box[3]-a.box[2]*a.box[3])
}"""

def bases(x,y):
    for a,z in (('bottom',y),('top',1-y),('right',x),('left',1-x)):
        yield 'linear-gradient(to '+a+',transparent,{} )',z
    for cx in (0,.5,1):
        for cy in (0,.5,1):
            for w,h in ((.46,.55),(.92,.94)):
                rad=np.hypot((x-cx)/w,(y-cy)/h)
                yield (f'radial-gradient(ellipse {w*100:.0f}% {h*100:.0f}% at '
                       f'{cx*100:.0f}% {cy*100:.0f}%,{{}},transparent)'),np.clip(1-rad,0,1)

def estimate(view,goal):
    """Fit one clipped light source. Validate on disjoint cells before a real render."""
    if view.shape!=goal.shape or min(view.shape[:2])<48:
        return
    h,w=view.shape[:2]
    iy,ix=np.indices((20,28))
    x=(ix+.5)/28
    y=(iy+.5)/20
    a,b=(x*w).astype(int),(y*h).astype(int)
    ok=np.ones(x.shape,bool)
    for img in (view,goal):
        for u,v in ((2,0),(0,2),(-2,0),(0,-2)):
            ok&=(np.max(cv2.absdiff(img[b,a],img[np.clip(b+v,0,h-1),np.clip(a+u,0,w-1)]),axis=-1)<9)
    if ok.sum()<150:
        return
    val=((ix+iy)%2==0)[ok]
    start=view[b,a][ok].astype(np.float32)
    target=goal[b,a][ok].astype(np.float32)
    delta=target-start
    if np.abs(delta).mean()<2.25:
        return
    best,rule=.8,None
    for spec,z in bases(x[ok],y[ok]):
        z=z[:,None].astype(np.float32)
        support=z[:,0]>.22
        fit=support & ~val
        if fit.sum()<15 or (support & val).sum()<14:
            continue
        # Use a robust colour estimate so glyphs and occluding artwork
        # cannot determine the colour of the material underneath.
        for alpha in (.16,.32,.56):
            c=np.median(start[fit]+delta[fit]/(alpha*z[fit]),axis=0)
            c=np.rint(np.clip(c,0,255))
            trial=start+z*alpha*(c-start)
            gain=np.mean(np.abs(delta)-np.abs(target-trial),axis=-1)
            score=min(gain[val].mean(),gain[~val].mean())
            if score<=best or np.maximum(-gain,0).sum()>.22*np.maximum(gain,0).sum():
                continue
            best=float(score)
            rule=spec.format('rgba('+','.join(str(int(k)) for k in c)+f',{alpha})')
    return rule

def patch(item,view,goal):
    x,y,w,h=item['box']
    rect=np.s_[y:y+h,x:x+w]
    bg=item['bg']
    if bg!='none' and (not css_value(bg) or not bg.startswith(('linear-gradient(','radial-gradient('))):
        return
    tint=estimate(view[rect],goal[rect])
    if tint:
        return 'background-image:'+tint+(','+bg if bg!='none' else '')+'!important;'

def improved(old,new,goal,box):
    x,y,w,h=box
    before=cv2.absdiff(old,goal)
    after=cv2.absdiff(new,goal)
    rect=np.s_[y:y+h,x:x+w]
    diff=(before[rect].astype('float32')-after[rect]).mean(axis=2)
    pos=float(np.maximum(diff,0).sum())
    neg=float(np.maximum(-diff,0).sum())
    return bool(diff.mean()>1.0 and neg<.23*pos and
                cv2.resize(diff,(10,8),interpolation=cv2.INTER_AREA).min()>-3 and
                float(before.sum())-float(after.sum())>2.9*(pos-neg))

async def fit_tone(page,reference,snapshot,seconds=3.):
    start=time.monotonic()
    items=await page.evaluate(SURFACES,False)
    if not items:
        return ''
    await page.evaluate('()=>document.head.appendChild(document.createElement("style"))')
    async def paint(css):
        await page.evaluate('css=>document.head.lastElementChild.textContent=css',css)
        png=await snapshot()
        return cv2.cvtColor(cv2.imdecode(np.frombuffer(png,np.uint8),cv2.IMREAD_COLOR),cv2.COLOR_BGR2RGB)
    accepted=''
    current=await paint('')
    for item in items:
        if time.monotonic()-start>=seconds:
            break
        css=await asyncio.to_thread(patch,item,current,reference)
        if css:
            trial=accepted+item['sel']+'{'+css+'}\n'
            nxt=await paint(trial)
            if await asyncio.to_thread(improved,current,nxt,reference,item['box']):
                accepted,current=trial,nxt
    await page.evaluate('css=>document.head.lastElementChild.textContent=css',accepted)
    return accepted
