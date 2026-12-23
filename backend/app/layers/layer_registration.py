"""Local, conservative registration for small and low-keypoint opaque assets."""
import cv2
import numpy as np
import math
import time

def recover(gray,pixels,box,deadline):
    # Use only the opaque core, ignoring the unknown pixels behind a cutout.
    sh,sw=pixels.shape[:2]
    x,y,w,h=box
    if min(sw,sh,w,h)<20 or max(w,h)>1050 or min(w,h)/max(w,h)<.21:
        return
    fg=cv2.cvtColor(pixels,cv2.COLOR_RGBA2GRAY)
    alpha=pixels[:,:,3]
    if np.mean(alpha>=235)<.48:return
    pad=.06 if np.mean(alpha>=235)>.93 else .19
    l,t=int(pad*sw),int(pad*sh)
    roi=np.s_[t:sh-t,l:sw-l]
    if np.mean(alpha[roi]>=235)<.958 or np.std(fg[roi])<11:return
    cx,cy=x+w/2,y+h/2
    radius=min(275,max(130,max(w,h)*.38))
    H,W=gray.shape
    unit=min(1.,185/max(w,h))
    left,top=max(0,int(cx-w-radius)),max(0,int(cy-h-radius))
    field=gray[top:min(H,int(cy+h+radius)),left:min(W,int(cx+w+radius))]
    if min(field.shape)<20:return
    if unit<1:field=cv2.resize(field,None,fx=unit,fy=unit,interpolation=cv2.INTER_AREA)
    best=None
    seen=set()
    def probe(r):
        nonlocal best
        a,b=round(r*sw*unit),round(r*sh*unit)
        if (a,b) in seen or min(a,b)<16:return
        seen.add((a,b))
        if max(a,b)>590 or time.monotonic()>deadline:return
        pic=cv2.resize(fg,(a,b),interpolation=cv2.INTER_AREA if a<=sw else cv2.INTER_CUBIC)
        u,v=round(a*pad),round(b*pad)
        patch=pic[v:b-v,u:a-u]
        if any(p>q for p,q in zip(patch.shape,field.shape)) or patch.std()<11:return
        response=cv2.matchTemplate(field,patch,cv2.TM_CCOEFF_NORMED)
        _,score,_,(m,n)=cv2.minMaxLoc(response)
        if score<.83:return
        X=left+(m-u)/unit
        Y=top+(n-v)/unit
        dx,dy=X+a/(2*unit)-cx,Y+b/(2*unit)-cy
        if max(abs(dx),abs(dy))>radius:return
        rank=score-.055*math.hypot(dx,dy)/radius
        if best is None or rank>best[0]:best=(rank,r,X,Y,score)
    for base in dict.fromkeys((w/sw,h/sh)):
        for f in (1.,.94,1.06,.86,1.16,.75,1.34,1.52,1.66,.6):
            probe(base*f)
    if best is None:return
    for step in (.03,.008):
        for k in (-2,-1,1,2):
            probe(best[1]*(1+step*k))
    rank,r,X,Y,score=best
    if score<.90 or rank<.87:return
    return {'draw':[round(q,2) for q in (X,Y,r*sw,r*sh)],'angle':0,
            'method':'opaque-core','correlation':round(score,4)}


def contour_fit(gray,pixels,box,deadline):
    """Estimate visible silhouette alignment without assuming a grid or ordering.

    The alpha edge constrains the full bitmap, including transparent margins.
    Candidate only: callers must render it and check the resulting scene.
    """
    x,y,w,h=box
    ah,aw=pixels.shape[:2]
    alpha=pixels[:,:,3]
    if min(w,h,aw,ah)<18 or alpha.min()==alpha.max() or alpha.max()<80:return
    unit=min(1.,144/max(w,h))
    left,top=max(0,int(x-w*.55)),max(0,int(y-h*.55))
    field=gray[top:int(y+1.55*h),left:int(x+1.55*w)]
    if min(field.shape)<16:return
    field=cv2.resize(field,None,fx=unit,fy=unit,interpolation=cv2.INTER_AREA)
    field=cv2.copyMakeBorder(field,3,3,3,3,cv2.BORDER_REPLICATE)
    def derivatives(img):
        return [np.abs(cv2.Sobel(img,cv2.CV_32F,u,v,ksize=3)) for u,v in ((1,0),(0,1))]
    response=[cv2.GaussianBlur(t/(t+14.),(3,3),.65) for t in derivatives(field)]
    summed=[cv2.integral(s) for s in response]
    seed=math.sqrt(w*h/aw/ah)
    best=None
    options=[]
    visited=set()
    def sample(scale):
        nonlocal best
        p,q=round(aw*unit*scale),round(ah*unit*scale)
        if min(p,q)<12 or (p,q) in visited or p+6>field.shape[1] or q+6>field.shape[0]:return
        visited.add((p,q))
        mask=cv2.resize(alpha,(p,q),interpolation=cv2.INTER_AREA)
        edges=derivatives(cv2.copyMakeBorder(mask,3,3,3,3,cv2.BORDER_CONSTANT,value=0))
        maps=[]
        for edge,scene,ii in zip(edges,response,summed):
            weights=edge**2
            if weights.sum()==0:return
            # Correlation with an empty field or a uniformly dense texture is not evidence.
            score=cv2.matchTemplate(scene,weights/weights.sum(),cv2.TM_CCORR)
            m,n=weights.shape
            mean=(ii[m:,n:]-ii[:-m,n:]-ii[m:,:-n]+ii[:-m,:-n])/weights.size
            maps.append(np.maximum(score-mean,0))
        vote=np.sqrt(np.maximum(0,maps[0]*maps[1]))
        yy,xx=np.ogrid[:vote.shape[0],:vote.shape[1]]
        dx=(left+(xx+p/2)/unit-(x+w/2))/w
        dy=(top+(yy+q/2)/unit-(y+h/2))/h
        merit=vote-.23*np.hypot(dx,dy)-.08*abs(math.log(scale/seed))
        _,score,_,(i,j)=cv2.minMaxLoc(merit)
        if best is None or score>best[0]:
            best=(score,scale)
        for _ in range(2):
            if score<.26:break
            options.append((score,scale,left+i/unit,top+j/unit,float(vote[j,i])))
            merit[max(0,j-q//2):j+q//2,max(0,i-p//2):i+p//2]=0
            _,score,_,(i,j)=cv2.minMaxLoc(merit)
    for factor in np.geomspace(.45,1.8,21):
        if time.monotonic()>deadline:return
        sample(seed*factor)
    if best is None:return
    for f in (.02,.006):
        center=best[1]
        for k in (-2,-1,1,2):sample(center*(1+f*k))
    picked=[]
    for rank,r,X,Y,score in sorted(options,reverse=True):
        a,b=r*aw,r*ah
        if any(abs(X+a/2-m-c/2)<c/2 and abs(Y+b/2-n-d/2)<d/2 for m,n,c,d in picked):
            continue
        picked.append([round(float(v),2) for v in (X,Y,a,b)])
        if len(picked)>=2:break
    return picked
