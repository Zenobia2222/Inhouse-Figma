"""Register long straight edges of nested MasterGo frames in canvas coordinates."""
import numpy as np


def _pair(a, left, right, limits, reach):
    # Two parallel edges should agree on a single interval and move coherently.
    activity=np.max(np.abs(np.diff(a.astype('float32'),axis=1)),axis=2)
    profile=np.percentile(activity,35,axis=0)
    def options(c):
        idx=np.arange(max(0,limits[0],c-reach-1),min(len(profile),limits[1]-1,c+reach))
        if not len(idx):
            return []
        return [(i+1,float(profile[i])) for i in idx[profile[idx].argsort()[-6:]] if profile[i]>15]
    pairs=[]
    for l,lq in options(left):
        for r,rq in options(right):
            dl,dr=l-left,r-right
            if abs(dl-dr)>min(reach,.13*(right-left)):
                continue
            score=(np.log1p(lq)+np.log1p(rq)
                   - .018*(abs(dl)+abs(dr)) - .025*abs(dl-dr))
            pairs.append((score,int(l),int(r)))
    if not pairs:
        return None
    _,l,r=max(pairs)
    return l,r


def frame_proposals(scene,target):
    H,W=target.shape[:2]
    boxes={}
    for row in scene.spec:
        parent=row['parent']
        if not parent or row['role']!='FRAME' or row.get('rotate') or row.get('flipV'):
            continue
        x,y,w,h=map(round,row['rect'])
        if w<W*.25 or h<H*.24 or min(x,y)<0 or x+w>W or y+h>H:
            continue
        if not row.get('contains_image'):
            continue
        px,py,pw,ph=map(round,scene.plans[parent]['rect'])
        l,t,r,b=boxes.get(parent,(px,py,px+pw,py+ph))
        reach=min(90,round(.065*max(w,h)))
        ix,iy=x+l-px,y+t-py
        ar=_pair(target[y+h//5:y+4*h//5],ix,ix+w,(l,r),reach)
        br=_pair(target[:,x+w//8:x+7*w//8].transpose(1,0,2),iy,iy+h,(t,b),reach)
        if not ar or not br:
            continue
        u,v=ar
        q,k=br
        if (u,q,v,k)==(ix,iy,ix+w,iy+h):
            continue
        boxes[row['id']]=(u,q,v,k)
        yield row, f'translate:{u-x}px {q-y}px;width:{v-u}px;height:{k-q}px;'


def progressive(row):
    """A backdrop blur crossing the edge of artwork needs a soft aperture."""
    if row['role']!='LAYER':
        return
    for v in row.get('effects',[]):
        if 'backdrop-filter' not in str(v):
            continue
        h=row['rect'][3]
        for r in (.06,.11):
            blur=min(round(h*r,1),18.)
            yield (f'backdrop-filter:blur({blur}px);mask-image:linear-gradient('
                   'transparent,black 48%,black 68%,transparent);')
