"""Fit a rendered layer against the observed composite, without copying reference pixels."""
import asyncio
import time

import cv2
import numpy as np

MEASURE = """() => [...document.images].filter(e=>e.complete && e.naturalWidth).map(e=>{
 const r=e.getBoundingClientRect(), s=getComputedStyle(e);
 let n=e,sel="";
 while(n && n!==document.body && n.parentElement){
  sel=">:nth-child("+([].indexOf.call(n.parentElement.children,n)+1)+")"+sel;
  n=n.parentElement;
 }
 return {sel:"body"+sel, x:r.x,y:r.y,w:r.width,h:r.height,
  reflection:s.webkitBoxReflect && s.webkitBoxReflect!=='none',plain:s.transform==='none' && s.scale==='none' && s.rotate==='none',
  opacity:+s.opacity, mask:s.maskImage!=="none",filter:s.filter!=="none",
  blend:s.mixBlendMode, fit:s.objectFit, ratio:e.naturalWidth/e.naturalHeight}
}).filter(e=>e.w>=60&&e.h>=42&&e.opacity>=.15)
 .sort((a,b)=>b.w*b.h-a.w*a.h).slice(0,8)"""


def loss(ref, im):
    delta = cv2.absdiff(ref, im).mean(axis=2)
    # Preserve fine detail (labels and sharp outlines), not just mean color.
    def detail(a):
        g = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
        return cv2.absdiff(g, cv2.GaussianBlur(g, (7, 7), 1.5))
    return delta + 1.5 * cv2.absdiff(detail(ref), detail(im))


def improved(base, candidate):
    gain = base - candidate
    active = np.abs(gain) > 1.0
    if active.sum() < 120 or gain.sum() < max(100, base[active].sum() * .038):
        return False
    # Reject a global improvement bought at the expense of a small, sharp region.
    small = cv2.resize(gain.astype('float32'), (max(1,gain.shape[1]//48),
                       max(1,gain.shape[0]//48)), interpolation=cv2.INTER_AREA)
    return small.min() > -5.0 and np.maximum(-gain, 0).sum() < np.maximum(gain, 0).sum() * .69


def options(el, ref, visible, hidden):
    delta = visible.astype('float32') - hidden
    target = ref.astype('float32') - hidden
    weight = np.sum(delta*delta, axis=2)
    dot = np.sum(delta*target, axis=2)
    def estimate(d,w):
        use = w > 144
        if use.sum() < 70:
            return 1.
        return float(np.clip(np.median(d[use]/w[use]), 0, 1.8))
    ratio = estimate(dot,weight)
    opacity = el['opacity']
    def alpha(q):
        return f'opacity:{np.clip(q*opacity,max(.12,opacity*.35),1):.3f}!important'
    if abs(min(1,ratio*opacity)-opacity) > .05:
        yield alpha(ratio)
    if not el['mask']:
        # Estimate alpha in consecutive strips in both directions. Ignore transparent strips.
        for axis,degree in [(0,180),(1,90)]:
            factors = [estimate(d,w) for d,w in zip(np.array_split(dot,7,axis),np.array_split(weight,7,axis))]
            factors = np.clip(factors,.14,1)
            if max(factors)-min(factors) < .27:
                continue
            stops=','.join(f'rgba(0,0,0,{q:.2f}) {100*(i+.5)/7:.2f}%' for i,q in enumerate(factors))
            yield f'mask-image:linear-gradient({degree}deg,{stops})!important'
        if el['h']>=125:
            yield 'mask-image:linear-gradient(black 66%,transparent 99%)!important'
    if el['blend']=='normal' and np.mean(visible)<np.mean(hidden)-1.5:
        yield 'mix-blend-mode:screen!important'
    if el['fit']=='fill' and abs(np.log(el['w']/el['h']/el['ratio']))>.14:
        yield 'object-fit:cover!important'
    if not el['filter'] and ratio<.88:
        yield 'filter:blur(1.6px)!important'


async def fit(page, reference, snapshot, seconds=6.0):
    """One ablation per instance. All trials see actual sibling order, transforms and masks."""
    start = time.monotonic()
    elements = await page.evaluate(MEASURE)
    if not elements:
        return ''
    ref = cv2.cvtColor(reference, cv2.COLOR_RGB2BGR)
    H,W=ref.shape[:2]
    await page.evaluate("() => document.head.appendChild(document.createElement('style'))")
    async def paint(css):
        await page.evaluate("s=>document.head.lastElementChild.textContent=s",css)
        return cv2.imdecode(np.frombuffer(await snapshot(),np.uint8),cv2.IMREAD_COLOR)
    current=await paint('')
    accepted=''
    from app.rendering.mirror_fit import reflections
    for rule in await asyncio.to_thread(reflections,ref,current,elements):
        trial=await paint(accepted+rule)
        if improved(loss(ref,current),loss(ref,trial)):
            accepted+=rule
            current=trial
    # Support one localized depth-of-field transition without duplicating the asset.
    # Leave existing pseudo-elements and their stacking context intact.
    await page.evaluate("s=>document.head.lastElementChild.textContent=s",accepted)
    if time.monotonic()-start<seconds and await page.evaluate(
        """()=>getComputedStyle(document.body,'::after').content==='none' &&
               getComputedStyle(document.body).transform==='none'"""
    ):
        ink=await page.evaluate("""()=>{
            const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT),out=[];
            let e;
            while((e=walker.nextNode())){
                if(!e.nodeValue.trim())continue;
                const range=document.createRange();range.selectNodeContents(e);
                for(const r of range.getClientRects()) if(r.width&&r.height)out.push([r.left,r.top,r.right,r.bottom]);
            }
            return out
        }""")
        for roi,rule in blur_candidates(elements,ref,current,ink)[:4]:
            if time.monotonic()-start>seconds:
                break
            trial=await paint(accepted+rule)
            if improved(loss(ref[roi],current[roi]),loss(ref[roi],trial[roi])):
                accepted+=rule
                current=trial
                break
    # Sparse artwork often occupies a small area on screen. Evaluate it before
    # ordinary alpha fits consume the budget on large opaque photographs.
    from app.matching.partial_texture import SAMPLE, search
    from app.matching.sparse_pose import proposals
    solved=set()
    for el in sorted(elements,key=lambda e:e['blend']=='normal'):
        if time.monotonic()-start>seconds*.77:
            break
        if (not el['plain'] or min(el['w'],el['h'])<80 or
                el['blend'] not in ('normal','screen','plus-lighter','lighten')):
            continue
        sel=el['sel']
        encoded=await page.evaluate(SAMPLE,sel)
        if not encoded:
            continue
        import base64
        raw=cv2.imdecode(np.frombuffer(base64.b64decode(encoded),np.uint8),cv2.IMREAD_UNCHANGED)
        rules=await asyncio.to_thread(lambda:list(proposals(raw,el,ref)))
        if not rules:
            continue
        x,y,w,h=[round(el[k]) for k in ('x','y','w','h')]
        roi=np.s_[max(0,y-24):min(H,y+h+24),max(0,x-24):min(W,x+w+24)]
        base=loss(ref[roi],current[roi])
        best=base.sum()
        choice=None
        for rule in rules:
            if time.monotonic()-start>seconds:
                break
            css=accepted+sel+'{'+rule+'}\n'
            trial=await paint(css)
            after=loss(ref[roi],trial[roi])
            delta=base-after
            # A pose is supported only when gain outweighs any local regression.
            harm=np.maximum(-delta,0).sum()
            if after.sum() < min(best,base.sum()*.94) and harm<np.maximum(delta,0).sum()*.62:
                if cv2.norm(ref,trial,cv2.NORM_L1)>=cv2.norm(ref,current,cv2.NORM_L1):
                    continue
                choice=(css,trial)
                best=after.sum()
        if choice:
            accepted,current=choice
            solved.add(sel)
    for el in elements:
        if el['sel'] in solved:
            continue
        if time.monotonic()-start>seconds:
            break
        x,y,w,h=[round(el[k]) for k in ('x','y','w','h')]
        roi=np.s_[max(y-12,0):min(H,y+h+12),max(x-12,0):min(W,x+w+12)]
        if min(x+w,y+h,W-x,H-y)<30 or ref[roi].size<120:
            continue
        sel=el['sel']
        hidden=await paint(accepted+sel+'{opacity:0!important}')
        if cv2.norm(hidden[roi],current[roi],cv2.NORM_L1)<2000:
            continue
        base=loss(ref[roi],current[roi])
        best=base.sum()
        choice=None
        extra=[]
        if min(w,h)>75 and not el['mask'] and el['blend'] in ('normal','screen','plus-lighter'):
            encoded=await page.evaluate(SAMPLE,sel)
            extra=await asyncio.to_thread(search,encoded,el,ref,hidden)
        for rule in [*extra,*options(el,ref[roi],current[roi],hidden[roi])]:
            if time.monotonic()-start>seconds:
                break
            css=accepted+sel+'{'+rule+'}\n'
            trial=await paint(css)
            trial_loss=loss(ref[roi],trial[roi])
            if rule in extra:
                # Enlarged source rectangles must not spill across surrounding content.
                full_before=loss(ref,current)
                full_after=loss(ref,trial)
                if full_after.sum()>=full_before.sum() or not improved(full_before,full_after):
                    continue
            if trial_loss.sum()<best and improved(base,trial_loss):
                choice=(css,trial)
                best=trial_loss.sum()
        if choice:
            accepted,current=choice
    await page.evaluate("s=>document.head.lastElementChild.textContent=s",accepted)
    return accepted


def blur_candidates(elements,ref,current,ink=()):
    """Look for loss of detail at one image edge, preserving its sharp middle."""
    H,W=ref.shape[:2]
    choices=[]
    for el in elements:
        x,y,w,h=[round(el[k]) for k in ('x','y','w','h')]
        # Artwork can extend past the canvas. Test its visible part and preserve
        # any labels on top rather than rejecting the whole clipped rectangle.
        x1,y1=max(0,x),max(0,y)
        rw,rh=min(W,x+w)-x1,min(H,y+h)-y1
        if rw<w*.66 or rh<h*.88:
            continue
        x,y,w,h=x1,y1,rw,rh
        if min(w,h)<115 or w*h>H*W*.22:
            continue
        area=np.s_[y:y+h,x:x+w]
        def sharp(a):
            g=cv2.cvtColor(a[area],cv2.COLOR_BGR2GRAY)
            return cv2.absdiff(g,cv2.GaussianBlur(g,(9,9),2.3))
        a,b=sharp(ref),sharp(current)
        middle=slice(h//4,h*3//5)
        if min(a[middle].mean(),b[middle].mean())<1:
            continue
        for bottom in (True,False):
            band=slice(h*3//4,h) if bottom else slice(0,h//4)
            if a[band].mean()>b[band].mean()*.72 or b[band].mean()<1.8:
                continue
            y1,y2=(y+h*.59,y+h) if bottom else (y,y+h*.41)
            if any(x<r and l<x+w and y1<b and t<y2 for l,t,r,b in ink):
                continue
            for width_ratio in (.036,.017):
                radius=max(2,min(h*width_ratio,22))
                direction=180 if bottom else 0
                rule=('body::after{content:"";position:fixed;pointer-events:none;z-index:2147483646;'
                      f'left:{x}px;top:{y}px;width:{w}px;height:{h}px;'
                      f'backdrop-filter:blur({radius:.1f}px);'
                      f'mask-image:linear-gradient({direction}deg,transparent 59%,black 90%,transparent 100%),linear-gradient(90deg,transparent,black 15%,black 85%,transparent);mask-composite:intersect;}}')
                choices.append((area,rule))
    return choices
