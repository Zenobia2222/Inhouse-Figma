"""Estimate vector softness and align displaced luminous image borders in a DSL scene."""
from __future__ import annotations

import io
import numpy as np
from PIL import Image


def thin_paths(scene):
    # Some DSL exports contain a filter but give it a zero radius. Only test
    # strokes that could form a diffuse reflection or a narrow pool of light.
    groups={}
    for row in scene.spec:
        x,y,w,h=row['rect']
        if (row['role']!='PATH' or w < scene.width*.06 or not 8<h<scene.height*.25
                or w/h<2.7 or x+w<=0 or x>=scene.width or y+h<=0 or y>=scene.height):
            continue
        if 'filter: blur(0px);' not in row.get('effects',[]):
            continue
        family=(round(w/scene.width*30),round(h/scene.height*30))
        groups.setdefault(family,[]).append(row)
    for entries in sorted(groups.values(),key=len,reverse=True)[:6]:
        small=max(r['rect'][2] for r in entries)<scene.width*.12
        if small and len({r['parent'] for r in entries})<3:
            continue
        for ratio in ((1.55,.8) if small else (.42,.22)):
            yield {r['id']:f"filter:blur({min(70,round(r['rect'][3]*ratio,1))}px);" for r in entries}


def soft_edge(scene, row):
    """Find a high-energy strip in a transparent layer that ends before its own boundary."""
    if len(row.get('image',[]))!=1:
        return
    _,_,w,h=row['rect']
    if w<scene.width*.4 or h<scene.height*.28:
        return
    index,_=row['image'][0]
    key=(row['fill'],index)
    if key not in scene.images:
        return
    with Image.open(io.BytesIO(scene.files[scene.images[key]])) as im:
        im.thumbnail((420,420))
        a=np.asarray(im.convert('RGBA')).astype(np.float32)/255
    alpha=a[:,:,3]
    if np.mean(alpha<.08)<.22 or alpha.max()<.42:
        return
    light=a[:,:,:3].max(axis=2)*alpha
    row_power=np.quantile(light,.95,axis=1)
    edge=int(np.argmax(row_power))
    H,W=light.shape
    peak=row_power[edge]
    if edge<H*.56 or edge>H*.98 or peak<.38 or row_power[-max(1,H//32):].mean()>.15*peak:
        return
    band=light[max(0,edge-4):edge+1].mean(axis=0)
    support=band>max(.13,.3*band.max())
    if not .04<support.mean()<.55:
        return
    # Align the bright part with the drawing box, not the end of its transparent tail.
    for zoom in (1.,1.24):
        dy=round(h-w*zoom*(edge+.5)/W)
        pos=f'background-size:{round(100*zoom)}% auto;background-position:50% {dy}px;'
        for fade in (0.72,0.48):
            yield (pos+'mask-image:linear-gradient(transparent 55%,#0004 73%,'
                   f'rgba(0,0,0,{fade}) 91%,#0007 98%,transparent);'
                   'filter:saturate(.5) brightness(1.14);')
