"""Test for a faint upside-down copy directly beneath an existing raster element."""
import numpy as np
import cv2


def reflections(ref,current,elements):
    h,w=ref.shape[:2]
    options=[]
    for el in elements:
        x,y,bw,bh=[round(el[k]) for k in ('x','y','w','h')]
        edge=y+bh
        if x<0 or y<0 or x+bw>w or min(bw,bh)<70 or h-edge<14 or bw>w*.62:
            continue
        if not el.get('plain',True) or el.get('reflection'):
            continue
        span=min(h-edge,round(bh*.42))
        sl=np.s_[edge:edge+span,x:x+bw]
        delta=ref[sl].astype(np.float32)-current[sl]
        if np.abs(delta).mean()<2:
            continue
        mirror=current[edge-span:edge,x:x+bw][::-1].astype(np.float32)
        # Simple monotone fades only. Avoid projecting onto unrelated text or controls.
        base=np.linalg.norm(delta)
        options_here=[]
        for gap in range(0,max(1,min(int(bh*.15),span-11)),2):
            diff=mirror[:span-gap]-current[sl][gap:]
            diff=cv2.GaussianBlur(diff,(0,0),2.)
            for decay in (.18,.32,.5):
                shape=np.clip(1-np.arange(span-gap)/(bh*decay),0,1)[:,None,None].astype(np.float32)
                light=shape*diff
                target=delta[gap:]
                opacity=float(np.clip((light*target).sum()/(np.square(light).sum()+1),.08,.55))
                gain=(np.abs(target).sum()-np.abs(target-light*opacity).sum())/(np.abs(delta).sum()+1)
                if gain>.13 and opacity>.1:
                    css=(el['sel']+'{-webkit-box-reflect:below '+str(gap)+'px linear-gradient('
                         f'transparent {100*(1-decay):.1f}%,rgba(0,0,0,{opacity:.2f}))!important'+'}\n')
                    options_here.append((float(gain*base),css))
        if options_here:
            options.append(max(options_here))
    return [rule for _,rule in sorted(options,reverse=True)[:2]]
