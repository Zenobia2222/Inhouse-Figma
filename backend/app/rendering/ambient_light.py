"""Fit a single radial background light around a cutout using uncovered, flat pixels."""

import cv2
import numpy as np


def light(ref, rendered, background, box):
    x, y, w, h = box
    if min(w, h) < 150 or max(w, h) > 750 or max(w / h, h / w) > 1.8:
        return

    # Coarse cells are used only to estimate center, spread and one light color.
    def sample(im):
        return cv2.resize(im[y : y + h, x : x + w], (24, 24), interpolation=cv2.INTER_AREA).astype(np.float32)

    view, target, bg = map(sample, (rendered, ref, background))
    exposure = np.max(abs(view - bg), 2)
    flat = (np.max(abs(cv2.Laplacian(view, cv2.CV_32F)), 2) < 18) & (
        np.max(abs(cv2.Laplacian(target, cv2.CV_32F)), 2) < 28
    )
    visible = exposure > 25
    if visible.mean() < 0.12 or np.median(abs(view - target)[visible]) > 20:
        return
    usable = (exposure < 3) & flat
    if usable.mean() < 0.15:
        return
    yy, xx = np.nonzero(usable)
    base = view[usable]
    change = target[usable] - base
    if (np.max(abs(change), 1) > 25).mean() < 0.22:
        return
    # Optimize against one half of the samples. Require improvement on the other.
    train = (yy + xx) % 2 == 0
    if min(train.sum(), (~train).sum()) < 30:
        return
    cy, cx, r = np.meshgrid(np.linspace(0, 1, 6), np.linspace(0, 1, 6), [0.6, 0.85, 1.15, 1.45])
    cy, cx, r = [a.reshape(-1, 1).astype(np.float32) for a in (cy, cx, r)]
    falloff = np.maximum(0, 1 - np.hypot((xx + 0.5) / 24 - cx, (yy + 0.5) / 24 - cy) / r).astype(np.float32)
    weight = falloff[:, train]
    best = None
    original = np.mean(abs(change), axis=1)
    for strength in (0.28, 0.5, 0.72):
        a = weight * strength
        color = (a @ change[train] + (a * a) @ base[train]) / np.maximum(1, (a * a).sum(1, keepdims=True))
        color = np.clip(color, 0, 255)
        pred = (color[:, None, :] - base[None, :, :]) * (strength * falloff[:, :, None])
        err = np.mean(abs(change[None, :, :] - pred), axis=2)
        loss = err[:, train].mean(1)
        k = int(loss.argmin())
        if (
            err[k, ~train].mean() >= original[~train].mean() * 0.58
            or loss[k] >= original[train].mean() * 0.58
        ):
            continue
        if best is None or loss[k] < best[0]:
            best = (
                loss[k],
                dict(
                    x=round(x + w * float(cx[k, 0])),
                    y=round(y + h * float(cy[k, 0])),
                    radius=round(max(w, h) * float(r[k, 0])),
                    rgb=color[k].round().astype(int).tolist(),
                    a=strength,
                ),
            )
    return best[1] if best else None


BACKGROUND = r"""lights=>{
 const out={};
 for(const {x,y,radius,rgb,a} of lights){
   for(const el of document.elementsFromPoint(x,y)){
     if(!(el instanceof HTMLElement)||el.matches('img,button,html,video,input'))continue;
     const r=el.getBoundingClientRect(), cs=getComputedStyle(el);
     if(r.width<radius*1.4||r.height<radius*.55||cs.transform!=='none'||
        cs.backgroundImage.includes('url(')||cs.backgroundImage.length>2000||
        cs.backgroundBlendMode.split(',').some(v=>v.trim()!=='normal'))continue;
     if(cs.backgroundImage==='none'&&cs.backgroundColor==='rgba(0, 0, 0, 0)')continue;
     let sel='',current=el;
     while(current && current!==document.body){
        const parent=current.parentElement;
        if(!parent)break;
        sel='>:nth-child('+(Array.prototype.indexOf.call(parent.children,current)+1)+')'+sel;
        current=parent;
     }
     if(current!==document.body)continue;
     sel='body'+sel;
     const bg=out[sel]?.['background-image']||cs.backgroundImage;
     const grad='radial-gradient(circle '+radius+'px at '+Math.round(x-r.x)+'px '+Math.round(y-r.y)+'px,rgba('+rgb.join(',')+','+a+'),transparent)';
     out[sel]={'background-image':grad+(bg==='none'?'':','+bg)};
     break;
   }
 }
 return out;
}"""
