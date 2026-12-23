"""Measure unwanted rectangular seams in decorative gradients, preserving child controls."""
import asyncio
import time
import cv2
import numpy as np

UNPOSITIONED=r"""()=>{
 const result=[];
 for(const p of document.querySelectorAll('body,body *')){
    if(p.childElementCount<3||!['relative','absolute','fixed'].includes(getComputedStyle(p).position))continue;
    const peers=[...p.children].filter(e=>e instanceof HTMLElement);
    const abs=peers.filter(e=>getComputedStyle(e).position==='absolute');
    if(abs.length<3||abs.length<peers.length*.5)continue;
    const r=p.getBoundingClientRect();
    const group=[];
    for(const e of peers){
        const s=getComputedStyle(e);
        if(s.position!=='static'||s.transform!=='none'||e.children.length||!e.textContent.trim()||
           !s.left.endsWith('px')||!s.top.endsWith('px')||!e.matches('span,div,p,strong,label,h1,h2,h3,h4'))continue;
        const x=parseFloat(s.left), y=parseFloat(s.top);
        const t=document.createRange();t.selectNodeContents(e);
        const v=t.getBoundingClientRect();
        if(x<0||y<0||x+v.width>r.width+2||y+v.height>r.height+2||
           Math.hypot(v.left-r.left-x,v.top-r.top-y)<20)continue;
        let sel='',n=e;
        while(n&&n!==document.body&&n.parentElement){
            sel='>:nth-child('+([].indexOf.call(n.parentElement.children,n)+1)+')'+sel;
            n=n.parentElement;
        }
        if(sel.length<185)group.push('body'+sel);
    }
    if(group.length&&group.length<=10)result.push(group);
 }
 return result.slice(0,6)
}"""
MEASURE=r"""()=>{
 const out=[];
 for(const e of document.querySelectorAll('div,span,i,section')){
   if(e.childElementCount||e.textContent.trim()||e.hasAttribute('role')||e.hasAttribute('data-pf-role'))continue;
   const c=getComputedStyle(e),r=e.getBoundingClientRect();
   const [x,y,w,h]=[r.left,r.top,r.width,r.height].map(Math.round);
   if(w<120||h<64||w*h<innerWidth*innerHeight*.012||w*h>innerWidth*innerHeight*.66||
      c.visibility!=='visible'||c.opacity<.15||c.position!=='absolute'||c.transform!=='none'||
      c.maskImage!=='none'||!c.backgroundImage.includes('gradient(')||c.backgroundImage.includes('url(')||
      x<0||y<0||x+w>innerWidth||y+h>innerHeight)continue;
   if(['::before','::after'].some(k=>!['none','normal'].includes(getComputedStyle(e,k).content)))continue;
   let s='',n=e;
   while(n&&n!==document.body&&n.parentElement){
     s='>:nth-child('+([].indexOf.call(n.parentElement.children,n)+1)+')'+s;
     n=n.parentElement;
   }
   if(s.length<180)out.push({sel:'body'+s,box:[x,y,w,h]});
 }
 return out.sort((a,b)=>b.box[2]*b.box[3]-a.box[2]*a.box[3]).slice(0,16);
}"""

def seams(view,target,box):
    x,y,w,h=box
    active={}
    for i,(u,v,bound,orientation) in enumerate(((y,y+h,x,0),(y,y+h,x+w,0),(x,x+w,y,1),(x,x+w,y+h,1))):
        if bound<3 or bound+3>view.shape[1-orientation]:
            continue
        def contrast(img):
            a=img.transpose(1,0,2) if orientation else img
            cut=a[u:v,bound-3:bound+3].astype('float32')
            return np.max(np.abs(cut[:,:2].mean(1)-cut[:,-2:].mean(1)),axis=-1)
        vc,tc=contrast(view),contrast(target)
        # Discard target edges and labels before evaluating the length of a seam.
        evidence=(vc>4)&(tc<vc*.46)&(tc<6)
        if np.mean(evidence)>.26:
            active[i]=float(np.median(vc[evidence]))
    return active

def fades(active):
    # A bottom edge can be intentional even if the sides look clipped.
    for group in (active,{k for k in active if k<2},{k for k in active if k>=2}):
        if not group or group is not active and set(group)==set(active):
            continue
        yield from ramps(group)

def ramps(active):
    axes=[('right',0,1),('bottom',2,3)]
    for span in (7,19,32):
        parts=[]
        for axis,a,b in axes:
            if a not in active and b not in active:
                continue
            left=f'transparent,black {span}%' if a in active else 'black'
            right=f'black {100-span}%,transparent' if b in active else 'black'
            parts.append(f'linear-gradient(to {axis},{left},{right})')
        if parts:
            yield 'mask-image:'+','.join(parts)+'!important;mask-composite:intersect!important;'

def quality(view,goal,box):
    x,y,w,h=box
    full=cv2.absdiff(view,goal)
    roi=full[y:y+h,x:x+w].mean(axis=2).astype(np.float32)
    # Add a narrow perimeter term on top of the colour mismatch.
    edges=np.zeros_like(roi)
    edges[:3]=edges[-3:]=1
    edges[:,:3]=edges[:,-3:]=1
    return roi*(1+edges*2),float(full.sum())

async def inspect_edges(page,reference,snapshot,seconds=5.0):
    """Return CSS and the rejected/accepted trials. Always remove the probe stylesheet."""
    deadline=time.monotonic()+seconds
    items=await page.evaluate(MEASURE)
    static=await page.evaluate(UNPOSITIONED)
    if not items and not static:
        return '',[]
    sheet=await page.evaluate_handle('()=>document.head.appendChild(document.createElement("style"))')
    async def paint(css):
        await sheet.evaluate('(style,css)=>style.textContent=css',css)
        frame=await snapshot()
        return cv2.cvtColor(cv2.imdecode(np.frombuffer(frame,np.uint8),cv2.IMREAD_COLOR),cv2.COLOR_BGR2RGB)
    accepted=''
    log=[]
    try:
        current=await paint('')
        if current.shape!=reference.shape:
            raise ValueError('Different canvas sizes')
        for group in static:
            if time.monotonic()>deadline:
                break
            rule=''.join(k+'{position:absolute!important;}\n' for k in group)
            nxt=await paint(accepted+rule)
            prior=cv2.absdiff(current,reference)
            after=cv2.absdiff(nxt,reference)
            gain=prior.mean(axis=2)-after.mean(axis=2)
            positive=float(np.maximum(gain,0).sum())
            damage=float(np.maximum(-gain,0).sum())
            fit=bool(positive>6500 and damage<.32*positive and cv2.resize(
                gain,(18,14),interpolation=cv2.INTER_AREA).min()>-2.5)
            log.append(dict(count=len(group),operation='unused_position',kept=fit))
            if fit:
                accepted+=rule
                current=nxt
        if accepted:
            items=await page.evaluate(MEASURE)
        for item in items:
            if time.monotonic()>deadline:
                break
            box=item['box']
            active=seams(current,reference,box)
            if not active:
                continue
            initial,total=await asyncio.to_thread(quality,current,reference,box)
            options=[]
            for rule in fades(active):
                if time.monotonic()>deadline:
                    break
                css=item['sel']+'{'+rule+'}\n'
                check=await paint(accepted+css)
                trial,next_total=await asyncio.to_thread(quality,check,reference,box)
                change=initial-trial
                delta=float(change.mean())
                damage=float(np.maximum(-change,0).sum()/max(1,np.maximum(change,0).sum()))
                if (next_total<total and delta>.10 and damage<.52 and
                        cv2.resize(change,(8,6),interpolation=cv2.INTER_AREA).min()>-3):
                    options.append((delta,css,check))
            if options:
                value,css,current=max(options,key=lambda t:t[0])
                accepted+=css
            log.append(dict(box=box,sides=list(active),kept=bool(options),
                            improvement=round(value,4) if options else 0))
    finally:
        await sheet.evaluate('node=>node.remove()')
        await sheet.dispose()
    return accepted,log
