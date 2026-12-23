"""Estimate a partial view of translucent artwork from local gradient agreement."""
import cv2
import numpy as np


def high(a):
    # Remove low-frequency background, then limit outliers from text and occlusion.
    d = a - cv2.GaussianBlur(a, (0, 0), 3.)
    return np.clip(d, -30, 30).astype(np.float32)


def locate(rgba, box, ref):
    if rgba is None or rgba.ndim != 3 or rgba.shape[-1] != 4:
        return []
    alpha = rgba[:, :, 3].astype(np.float32) / 255.
    if not .012 < alpha.mean() < .36 or (alpha > .92).mean() > .16:
        return []
    source = rgba[:, :, :3].max(2).astype(np.float32) * alpha
    gh, gw = source.shape
    H,W = ref.shape[:2]
    x,y,w,h = (int(round(box[k])) for k in ('x','y','w','h'))
    if min(w,h) < 80 or min(x,y)<0 or x+w>W or y+h>H or not .25<w/h<5:
        return []
    # Work at a fixed sampling resolution, including when the design is very large.
    ratio = min(.75, 116/max(w,h))
    rw,rh = round(w*ratio),round(h*ratio)
    if min(rw,rh)<34:
        return []
    raw=ref[y:y+h,x:x+w].max(2).astype(np.float32)
    obs = cv2.resize(raw,(rw,rh),interpolation=cv2.INTER_AREA)
    dx,dy = max(3,rw//10),max(3,rh//8)
    templ = high(obs)[dy:-dy,dx:-dx].copy()
    if templ.std()<2.:
        return []
    candidates=[]
    for scale in np.geomspace(1.05, min(10., 2.25*max(H,W)/w), 46):
        nw,nh = round(rw*scale),round(rw*scale*gh/gw)
        if nh < rh-2*dy or nh>1350:
            continue
        src = cv2.resize(source,(nw,nh),interpolation=cv2.INTER_LINEAR)
        signal = high(src)
        scores=cv2.matchTemplate(signal,templ,cv2.TM_CCOEFF_NORMED)
        # A flat source window makes normalized cross-correlation unstable.
        sums=cv2.integral(signal*signal)
        rows,cols=templ.shape
        mass=sums[rows:,cols:]+sums[:-rows,:-cols]-sums[rows:,:-cols]-sums[:-rows,cols:]
        scores[mass<rows*cols*3]=0
        _,q,_,(u,v)=cv2.minMaxLoc(scores)
        if q < .29:
            continue
        # Check spatially distributed agreement. A single edge cannot explain a pose.
        matched=signal[v:v+templ.shape[0],u:u+templ.shape[1]]
        support=0
        for a,b in zip(np.array_split(templ,3),np.array_split(matched,3)):
            if min(a.std(),b.std())>1.5 and (a*b).mean()>.18*a.std()*b.std():
                support+=1
        if support<2:
            continue
        candidates.append((q,(dx-u)*w/rw,(dy-v)*h/rh,nw*w/rw,nh*h/rh))
    return sorted(candidates,reverse=True)[:3]


def proposals(rgba, box, ref):
    w,h=box['w'],box['h']
    matches=locate(rgba,box,ref)
    for q,x,y,sw,sh in matches[:2]:
        # Only the registered crop may appear, regardless of the source's outer bounds.
        left,top = -x/sw*100,-y/sh*100
        width,height=w/sw*100,h/sh*100
        mask=(f'linear-gradient(transparent {top-.10*height:.3f}%,black {top+.37*height:.3f}%,'
              f'black {top+.87*height:.3f}%,transparent {top+height:.3f}%),'
              f'linear-gradient(90deg,transparent {left-.15*width:.3f}%,black {left+.18*width:.3f}%,'
              f'black {left+.82*width:.3f}%,transparent {left+1.15*width:.3f}%)')
        for alpha in (.68,.92):
            yield (f'transform-origin:0 0!important;object-fit:fill!important;'
                   f'transform:translate({x:.2f}px,{y:.2f}px) scale({sw/w:.5f},{sh/h:.5f})!important;'
                   f'mask-image:{mask}!important;mask-composite:intersect!important;'
                   f'filter:saturate(.6)!important;opacity:{alpha}!important')
