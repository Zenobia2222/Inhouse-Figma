"""Bounded search for a masked subregion of a sparse, translucent light texture."""
from __future__ import annotations
import base64
import cv2
import numpy as np

SAMPLE = """s=>{
const el=document.querySelector(s);
if(!el||el.tagName!=='IMG'||el.naturalWidth<100)return null;
const canvas=document.createElement('canvas'), k=Math.min(1,420/Math.max(el.naturalWidth,el.naturalHeight));
canvas.width=Math.round(el.naturalWidth*k);canvas.height=Math.round(el.naturalHeight*k);
const ctx=canvas.getContext('2d');ctx.drawImage(el,0,0,canvas.width,canvas.height);
return canvas.toDataURL().split(',')[1];
}"""

def search(png, box, ref, bg):
    if not png:
        return []
    rgba=cv2.imdecode(np.frombuffer(base64.b64decode(png),np.uint8),cv2.IMREAD_UNCHANGED)
    if rgba is None or rgba.ndim!=3 or rgba.shape[2]!=4:
        return []
    alpha=rgba[:,:,3].astype('float32')/255
    if not .035<alpha.mean()<.32 or (alpha>.94).mean()>.16:
        return []
    # A sparse translucent raster may show only one part of its original extent.
    glow=rgba[:,:,:3].astype('float32')*alpha[:,:,None]
    energy=np.max(glow,axis=2)
    if energy.max()<50:
        return []
    x,y,w,h=[float(box[k]) for k in ('x','y','w','h')]
    if not min(w,h)>75 or not .32<w/h<3:
        return []
    H,W=ref.shape[:2]
    x0,y0=max(0,round(x)),max(0,round(y))
    x1,y1=min(W,round(x+w)),min(H,round(y+h))
    if x1-x0<60 or y1-y0<60:
        return []
    # Preserve smooth light while ignoring common low-level color shifts.
    target=(ref[y0:y1,x0:x1].astype('float32')-bg[y0:y1,x0:x1]).max(axis=2)
    rw,rh=96,96
    target=cv2.resize(target,(rw,rh),interpolation=cv2.INTER_AREA)
    target=np.clip(target-np.clip(np.median(target,axis=1,keepdims=True),0,6)-3,0,155)
    if target.mean()<1:
        return []
    target=cv2.GaussianBlur(target,(7,7),1.6)
    active=np.where(target.mean(1)>max(2,target.mean(1).max()*.17))[0]
    if len(active)<9:
        return []
    lo,hi=active[0]/rh,(active[-1]+1)/rh
    mid=(lo+hi)*.5
    energy=cv2.GaussianBlur(energy,(11,11),2.2)
    gh,gw=energy.shape
    row=energy.sum(1)
    col=energy.sum(0)
    ux=(col@np.arange(gw))/col.sum()/gw
    vy=(row@np.arange(gh))/row.sum()/gh
    # Search source scales, normalized offsets and a smooth visible aperture.
    options=[]
    denom=float(np.sum(target*target))
    for scale in (1.,1.6,2.4,3.5,5.,7.,9.):
        sw,sh=w*scale,w*scale*gh/gw
        if max(sh,sw)>max(W,H)*2.1:
            continue
        for anchor in {vy,.25,.5,.68,.8}:
            for shift in (-.16,0,.16):
                left=x+w*(.5+shift)-sw*ux
                top=y+mid*h-sh*anchor
                M=np.float32([[sw/gw*rw/w,0,(left-x)*rw/w],[0,sh/gh*rh/h,(top-y)*rh/h]])
                predicted=cv2.warpAffine(energy,M,(rw,rh))
                t=np.arange(rh)/rh
                mask=np.minimum(np.clip((t-lo+.11)/.25,0,1),np.clip((hi+.05-t)/.13,0,1))
                a=predicted*mask[:,None]
                strength=np.clip(np.sum(target*a)/(np.sum(a*a)+1),.3,1.45)
                gain=1-np.sum((target-a*strength)**2)/denom
                if gain<.19:
                    continue
                stops=[(y+h*o-top)/sh*100 for o in (lo-.11,lo+.14,hi-.08,hi+.05)]
                fade=f'linear-gradient(transparent {stops[0]:.2f}%,black {stops[1]:.2f}%,black {stops[2]:.2f}%,transparent {stops[3]:.2f}%)'
                center=100*(x+w/2-left)/sw
                rx=100*w/sw
                hmask=f'linear-gradient(90deg,transparent {center-rx*.8:.2f}%,black {center-rx*.29:.2f}%,black {center+rx*.29:.2f}%,transparent {center+rx*.8:.2f}%)'
                css=(f'transform-origin:0 0!important;object-fit:fill!important;'
                     f'transform:translate({left-x:.2f}px,{top-y:.2f}px) scale({sw/w:.4f},{sh/h:.4f})!important;'
                     f'mask-image:{fade},{hmask}!important;mask-composite:intersect!important;'
                     f'filter:saturate(.64) brightness({strength:.2f})!important;opacity:1!important')
                options.append((gain,scale,css))
    kept={}
    for gain,scale,css in sorted(options,reverse=True):
        kept.setdefault(scale,css)
    return list(kept.values())[:3]
