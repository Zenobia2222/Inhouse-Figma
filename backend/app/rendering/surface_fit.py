"""Recover isolated monochrome icons and broad panel fades without raster overlays."""
import asyncio
import time
import cv2
import numpy as np


TARGETS=r"""()=>{
 const list=[];
 const path=el=>{
   let p='';
   for(;el && el!==document.body;el=el.parentElement){
     if(!el.parentElement)return '';
     p='>:nth-child('+([].indexOf.call(el.parentElement.children,el)+1)+')'+p;
   }
   return 'body'+p;
 };
 const isAction='button,a,[role=button],[data-pf-role=button]';
 for(const el of document.querySelectorAll('body *')){
   if(!(el instanceof HTMLElement)||el.matches('img,svg,input,textarea,select,canvas,video,script,style'))continue;
   const r=el.getBoundingClientRect(),s=getComputedStyle(el);
   if(r.left<0||r.top<0||r.right>innerWidth||r.bottom>innerHeight||s.visibility!=='visible'||
      s.opacity<.35||s.transform!=='none'||s.position!=='absolute'||s.translate!=='none'||
      s.mixBlendMode!=='normal'||s.backgroundImage.includes('url('))continue;
   const sel=path(el);
   if(!sel||sel.length>200)continue;
   const [x,y,w,h]=[r.x,r.y,r.width,r.height].map(Math.round);
   if(minimum(w,h)<24)continue;
   if(w<130&&h<130&&w/h>.52&&w/h<1.8&&el.matches(isAction)){
     // Only vector decorations on an existing control. Never remove user text,
     // nested controls, an image, an SVG, a canvas, or a bound asset.
     if([el,...el.querySelectorAll('*')].some(e=>['::before','::after'].some(p=>{
       const ps=getComputedStyle(e,p);
       return !['none','normal','""',"''"].includes(ps.content)||ps.backgroundImage.includes('url(');
     })))continue;
     if(el.textContent.trim()||el.querySelector(isAction+',img,svg,canvas,input,select,textarea,[data-pf-role=texture]'))continue;
     if([...el.querySelectorAll('*')].some(e=>!['SPAN','I','DIV','B'].includes(e.tagName)||
         getComputedStyle(e).backgroundImage.includes('url(')))continue;
     list.push({x,y,w,h,sel,kind:'icon'});
   }else if(w>innerWidth*.22&&h>innerHeight*.07&&w*h<innerWidth*innerHeight*.42&&w>h*1.45&&
       !el.matches(isAction)&&(s.backgroundImage!=='none'||s.backgroundColor!=='rgba(0, 0, 0, 0)')){
     list.push({x,y,w,h,sel,kind:'panel'});
   }
 }
 return list.slice(0,18);
 function minimum(a,b){return Math.min(a,b)}
}"""


def _rgb(px,alpha=1):
    c=','.join(str(int(v)) for v in np.clip(px[:3],0,255))
    return f'rgba({c},{alpha})'


def _icon(ref,item):
    x,y,w,h=[item[k] for k in ('x','y','w','h')]
    pad=round(.42*max(w,h))
    l,t=max(0,x-pad),max(0,y-pad)
    roi=ref[t:y+h+pad,l:x+w+pad]
    if roi.size==0:
        return
    gray=cv2.cvtColor(roi,cv2.COLOR_RGB2GRAY)
    outlines,_=cv2.findContours(cv2.Canny(gray,22,60),cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    choices=[]
    for c in outlines:
        a,b,cw,ch=cv2.boundingRect(c)
        area=cv2.contourArea(c)
        if min(cw,ch)<24 or cw>125 or ch>125 or not .65<cw/ch<1.48 or not .70<area/(cw*ch)<.997:
            continue
        u,v=l+a,t+b
        dx,dy=u+cw/2-x-w/2,v+ch/2-y-h/2
        if abs(dx)>.36*w or abs(dy)>.36*h or not .62<cw/w<1.6 or not .62<ch/h<1.6:
            continue
        choices.append((abs(dx)+abs(dy)+.3*(abs(cw-w)+abs(ch-h)),a,b,cw,ch,area))
    if not choices:
        return
    _,a,b,cw,ch,area=min(choices)
    tile=gray[b:b+ch,a:a+cw]
    rgb=roi[b:b+ch,a:a+cw]
    yy,xx=np.mgrid[:ch,:cw]
    rel=np.maximum(abs(xx/cw-.5),abs(yy/ch-.5))
    ring=(rel>.30)&(rel<.385)
    base=float(np.median(tile[ring]))
    if np.std(tile[ring])>21:
        return
    delta=tile.astype(np.float32)-base
    delta[rel>.34]=0
    high,low=np.percentile(delta,[98,2])
    sign=1 if high>=-low else -1
    contrast=max(high,-low)
    if contrast<32:
        return
    fg=((delta*sign)>max(.44*contrast,22)).astype(np.uint8)
    fg=cv2.morphologyEx(fg,cv2.MORPH_CLOSE,np.ones((2,2),np.uint8),anchor=(0,0))
    fg=np.roll(fg,(1,1),(0,1))
    if not .012<fg.mean()<.235 or np.any(fg[rel>.335]):
        return
    p,q=np.nonzero(fg)
    if min(np.ptp(p),np.ptp(q))<min(cw,ch)*.12 or abs(q.mean()/cw-.5)>.105 or abs(p.mean()/ch-.5)>.105:
        return
    contours,_=cv2.findContours(fg,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    if not 1<=len(contours)<=5:
        return
    path=''
    for c in contours:
        poly=cv2.approxPolyDP(c,.68,True).reshape(-1,2)
        if len(poly)<3:continue
        path+='M'+'L'.join(f'{i} {j}' for i,j in poly)+'Z'
    if not path or len(path)>940:
        return
    color=np.median(rgb[(delta*sign)>.80*contrast],axis=0)
    top,bottom=[np.median(rgb[ring&mask],axis=0) for mask in (yy<ch*.5,yy>=ch*.5)]
    radius=round(min(cw,ch)*np.clip(np.sqrt(max(0,1-area/(cw*ch))),.1,.5))
    edge=np.median(rgb[(rel>.454)&(rel<.49)],axis=0)
    sel=item['sel']
    css=(sel+f'{{translate:{a+l-x}px {b+t-y}px!important;box-sizing:border-box!important;'
         f'width:{cw}px!important;height:{ch}px!important;border:0!important;border-radius:{radius}px!important;'
         f'background:linear-gradient({_rgb(top)},{_rgb(bottom)})!important;'
         f'box-shadow:inset 0 0 4px 1px {_rgb(edge,.95)}!important;}}'
         +sel+'>*{visibility:hidden!important}'+sel+'::before{content:none!important}'
         +sel+'::after{content:""!important;position:absolute!important;pointer-events:none!important;'
         'inset:0!important;border:none!important;margin:0!important;border-radius:0!important;'
         'box-shadow:none!important;transform:none!important;filter:none!important;'
         f'width:{cw}px!important;height:{ch}px!important;background:{_rgb(color)}!important;'
         f'clip-path:path(evenodd,"{path}")!important;}}')
    return css


def _panel(ref,item):
    """Detect a luminous edge strongest at the center, fading before the sides."""
    x,y,w,h=[item[k] for k in ('x','y','w','h')]
    if min(w,h)<60:
        return
    H,W=ref.shape[:2]
    if min(x,y,W-x-w,H-y-h)<3:
        return
    image=ref.astype(np.float32,copy=False) if ref.dtype==np.float32 else ref
    for bottom in (False,True):
        pad=min(25,max(4,round(h*.09)))
        mid=y+h if bottom else y
        a,b=max(2,mid-pad),min(H-3,mid+pad)
        section=image[a-1:b,x:x+w].astype(np.float32)
        edges=np.max(np.abs(np.diff(section,axis=0)),axis=2)
        center=np.median(edges[:,w//3:2*w//3],axis=1)
        if not len(center) or np.max(center)<18:
            continue
        i=int(center.argmax())
        sides=np.median(np.hstack((edges[i,:w//10],edges[i,-w//10:])))
        if sides>center[i]*.62 or np.mean(edges[i]>12)<.28:
            continue
        cut=a+i
        if abs(cut-mid)>min(12,.06*h):
            continue
        strip=image[cut-h:cut,x:x+w][::-1] if bottom else image[cut:cut+h,x:x+w]
        if strip.shape[:2]!=(h,w):
            continue
        colors=np.median(strip[:,w//3:2*w//3],axis=1)
        highlight=np.median(colors[:2],axis=0)
        glow=np.median(colors[3:max(6,h//12)],axis=0)
        interior=np.median(colors[round(h*.35):round(h*.70)],axis=0)
        start='bottom' if bottom else 'top'
        # Independent background gradients preserve live text and child controls.
        line=(f'radial-gradient(ellipse 54% 2.4px at center {start},{_rgb(highlight)},transparent)')
        for depth in (68,115):
            tint=(f'radial-gradient(ellipse 57% {depth}% at center {start},'
                  f'{_rgb(glow)}, {_rgb(glow,.62)} 34%,transparent)')
            fill=f'radial-gradient(ellipse 62% 95% at center,{_rgb(interior,.90)},transparent)'
            yield item['sel']+'{background:'+line+','+tint+','+fill+'!important;box-shadow:none!important;border-color:transparent!important;border-radius:0!important;}'


def options(ref,items):
    for item in items:
        if item['kind']=='icon':
            css=_icon(ref,item)
            if css:
                yield item,[css]
        else:
            rules=list(_panel(ref,item))
            if rules:
                yield item,rules


async def fit_surfaces(page,reference,snapshot,seconds=4.):
    from app.matching.composite_fit import loss
    start=time.monotonic()
    candidates=await asyncio.to_thread(lambda xs:list(options(reference,xs)),await page.evaluate(TARGETS))
    if not candidates:
        return ''
    await page.evaluate('()=>document.head.appendChild(document.createElement("style"))')
    async def paint(css):
        await page.evaluate("s=>document.head.lastElementChild.textContent=s",css)
        im=cv2.imdecode(np.frombuffer(await snapshot(),np.uint8),cv2.IMREAD_COLOR)
        return cv2.cvtColor(im,cv2.COLOR_BGR2RGB)
    accepted=''
    current=await paint('')
    for el,rules in candidates:
        if time.monotonic()-start>seconds:
            break
        x,y,w,h=[el[k] for k in ('x','y','w','h')]
        pad=max(18,min(80,int(.6*max(w,h))))
        sl=np.s_[max(0,y-pad):y+h+pad,max(0,x-pad):x+w+pad]
        def errors(im):
            return loss(cv2.cvtColor(reference[sl],cv2.COLOR_RGB2BGR),cv2.cvtColor(im[sl],cv2.COLOR_RGB2BGR))
        base=errors(current)
        best,choice=float(base.sum()),None
        for rule in rules:
            trial=await paint(accepted+rule)
            err=errors(trial)
            gain=base-err
            if float(err.sum())>=min(best,.97*float(base.sum())):continue
            if np.maximum(-gain,0).sum()>.63*np.maximum(gain,0).sum():continue
            if cv2.resize(gain,(6,6),interpolation=cv2.INTER_AREA).min()<-6:continue
            best,choice=float(err.sum()),(trial,rule)
        if choice:
            current,rule=choice
            accepted+=rule+'\n'
    await page.evaluate("s=>document.head.lastElementChild.textContent=s",accepted)
    return accepted
