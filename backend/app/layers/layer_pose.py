"""Geometric proposals derived from rendered edges and registered shared images."""
import io
import math
import cv2
import numpy as np
from PIL import Image
from app.matching.source_match import sample
from app.rendering.rendered_layers import _fit,_features

def shifts(scene,target,drawn):
    H,W=target.shape[:2]
    ref=cv2.cvtColor(target,cv2.COLOR_BGR2GRAY)
    shown=cv2.cvtColor(drawn,cv2.COLOR_BGR2GRAY)
    for r in scene.spec:
        if not r['parent'] or r['role']!='FRAME':
            continue
        x,y,w,h=map(round,r['rect'])
        if w<W*.2 or h<H*.09 or min(x,y)<0 or x+w>W or y+h>H:
            continue
        # Favor shared relative geometry by moving the parent, then its children.
        pad=min(round(H*.06),90)
        ax,ay=max(0,x-pad),max(0,y-pad)
        target_box=ref[ay:y+h+pad,ax:x+w+pad]
        block=shown[y:y+h,x:x+w]
        if block.std()<8:
            continue
        scores=cv2.matchTemplate(target_box,block,cv2.TM_CCOEFF_NORMED)
        _,value,_,(u,v)=cv2.minMaxLoc(scores)
        dx,dy=ax+u-x,ay+v-y
        if value>.44 and value>scores[y-ay,x-ax]+.015 and max(abs(dx),abs(dy))>1:
            yield r,f'translate:{dx}px {dy}px;'

def image_poses(scene,target):
    features=_features(cv2.cvtColor(target,cv2.COLOR_BGR2GRAY))
    cache={}
    for r in scene.spec:
        if 'image' not in r:
            continue
        file=scene.images[(r['fill'],r['image'][0][0])]
        if file not in cache:
            with Image.open(io.BytesIO(scene.files[file])) as src:
                a=sample(src)
            cache[file]=(_fit(features,a),a.shape)
        hit,(h,w)=cache[file]
        if not hit:
            continue
        quality,M,flip=hit
        x,y,bw,bh=r['rect']
        if quality<6 or min(bw,bh)<2:
            continue
        cx,cy=M@[w/2,h/2,1]
        dx,dy=cx-x-bw/2,cy-y-bh/2
        if abs(dx)>bw*.7 or abs(dy)>bh*.8:
            continue
        angle=math.degrees(math.atan2(M[1,0],M[0,0]))
        ratio=np.linalg.norm(M[:,0])
        if not .2<ratio*w/bw<4:
            continue
        css=(f'background-size:100% 100%;transform:translate({dx:.2f}px,{dy:.2f}px) '
             f'rotate({angle:.2f}deg) scale({(-1 if flip else 1)*ratio*w/bw:.5f},{ratio*h/bh:.5f});'
             'mask-image:none;')
        yield r,css
        if r['blend']=='screen':
            yield r,css+'mask-image:radial-gradient(ellipse closest-side,black 45%,transparent 72%);'
        if r.get('rotate') and abs(r['rotate'])!=180:
            yield r,css+'opacity:1;'
