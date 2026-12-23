"""Fit a few broad CSS radial lights to flat, unobstructed parts of real panels."""

import cv2
import numpy as np

_PANELS = """()=>{
 const panels=[],order=[];
 function selector(el){
   let path='';
   while(el && el!==document.body){
     if(!el.parentElement)return '';
     path='>:nth-child('+(Array.prototype.indexOf.call(el.parentElement.children,el)+1)+')'+path;
     el=el.parentElement;
   }
   return 'body'+path;
 }
 for(const el of document.querySelectorAll('body, body *')){
    if(!(el instanceof HTMLElement) || el.matches('img,button,canvas,video,input,a,textarea,select'))continue;
    const r=el.getBoundingClientRect();
    if(r.width<innerWidth*.24||r.height<innerHeight*.09||r.width*r.height<innerWidth*innerHeight*.055)continue;
    const cs=getComputedStyle(el);
    if(cs.visibility==='hidden'||cs.display==='none'||cs.opacity!=='1'||cs.transform!=='none'||
        cs.mixBlendMode!=='normal'||cs.backgroundBlendMode.split(',').some(s=>s.trim()!=='normal')||
        r.x<-2||r.y<-2||r.right>innerWidth+2||r.bottom>innerHeight+2)continue;
    const bg=cs.backgroundImage;
    if((bg==='none' && cs.backgroundColor==='rgba(0, 0, 0, 0)') ||
       (bg!=='none' && (!bg.includes('gradient(')||/url|image-set|[<>;{}]/i.test(bg)))|| bg.length>2500)continue;
    if(!cs.backgroundSize.split(',').every(s=>s.trim()==='auto'))continue;
    const sel=selector(el);
    if(!sel)continue;
    panels.push({sel,bg,rect:[r.x,r.y,r.width,r.height].map(Math.round)});
    order.push(el);
    if(order.length>16)return [];
 }
 for(let j=0;j<24;j++)for(let i=0;i<40;i++){
    const x=(i+.5)*innerWidth/40,y=(j+.5)*innerHeight/24;
    for(const el of document.elementsFromPoint(x,y)){
        const k=order.indexOf(el);
        if(k>=0){(panels[k].samples??=[]).push([i,j]);break}
        if(el.matches('img,video,button,input,canvas,svg,textarea,select'))break;
    }
 }
 return panels.filter(p=>p.samples?.length>=18);
}"""


def _layers(centers, target, base, limit, strength):
    """Search simple gradient geometries with disjoint fit and check samples."""
    train = np.arange(len(base)) % 3 != 1
    check = ~train
    # Ellipses occupy distinct areas of a container. Never trace individual objects.
    radii = np.array(
        [
            [0.32, 0.42],
            [0.57, 0.6],
            [0.85, 0.4],
            [0.6, 1.1],
            [1.3, 1.2],
            [0.66, 0.22],
            [0.62, 0.1],
            [0.82, 0.16],
        ],
        np.float32,
    )
    origin = np.array([(a, b) for a in np.linspace(0, 1, 7) for b in np.linspace(0, 1, 5)], np.float32)
    origin = np.repeat(origin, len(radii), axis=0)
    sizes = np.tile(radii, (len(origin) // len(radii), 1))
    distance = (centers[None, :, :] - origin[:, None, :]) / sizes[:, None, :]
    templates = np.maximum(0, 1 - np.linalg.norm(distance, axis=2))
    permitted = (templates > 0.15).sum(1) >= max(9, 0.09 * len(base))
    result = []
    for _ in range(limit):
        err = target - base
        old = np.mean(abs(err), axis=1)
        if old.mean() < 4:
            break
        best = None
        for opacity in (0.24, 0.48, 0.75):
            a = templates * opacity
            at = a[:, train]
            # Least squares for an RGB stop over the currently rendered colors.
            power = (at**2).sum(1, keepdims=True)
            color = np.clip((at @ err[train] + (at**2) @ base[train]) / np.maximum(0.01, power), 0, 255)
            change = (color[:, None, :] - base) * a[:, :, None]
            loss = np.mean(abs(err - change), axis=2)
            gain = old - loss
            fit = gain[:, train].mean(1)
            j = int(np.argmax(np.where(permitted, fit, -1)))
            if not permitted[j] or fit[j] < max(0.45, old[train].mean() * 0.05):
                continue
            if gain[j, check].mean() < 0.38 * fit[j]:
                continue
            if best is None or fit[j] > best[0]:
                best = (fit[j], j, color[j].round().astype(int), opacity, change[j])
        if best is None:
            break
        _, k, rgb, opacity, change = best
        x, y = origin[k] * 100
        rx, ry = sizes[k] * 100
        result.insert(
            0,
            f"radial-gradient(ellipse {rx:.1f}% {ry:.1f}% at {x:.1f}% {y:.1f}%,rgba({rgb[0]},{rgb[1]},{rgb[2]},{opacity * strength:.4f}),transparent)",
        )
        base = base + change
    return result


def panel_rules(ref, drawn, panels, strength=1.0):
    if not panels or ref.shape != drawn.shape or min(ref.shape[:2]) < 320:
        return {}
    h, w = ref.shape[:2]

    def cells(a):
        rgb = cv2.resize(a, (160, 96), interpolation=cv2.INTER_AREA).astype(np.float32)
        groups = rgb.reshape(24, 4, 40, 4, 3)
        return groups.mean((1, 3)), groups.std((1, 3)).max(2)

    ref_color, ref_var = cells(ref)
    actual, actual_var = cells(drawn)
    flat = (ref_var < 11) & (actual_var < 11)
    result = {}
    remaining = 5
    for p in sorted(panels, key=lambda e: -len(e["samples"])):
        if not remaining:
            break
        x, y, pw, ph = p["rect"]
        ids = np.array(p["samples"])
        i, j = ids.T
        good = flat[j, i]
        if good.sum() < 18:
            continue
        i, j = i[good], j[good]
        centers = np.column_stack((((i + 0.5) * w / 40 - x) / pw, ((j + 0.5) * h / 24 - y) / ph)).astype(
            np.float32
        )
        target, base = ref_color[j, i], actual[j, i]
        if pw * ph < w * h * 0.78 and x >= 0 and y >= 0:
            # The full-canvas grid misses thin specular bands on panel boundaries.
            goal, gv = cells(ref[y : y + ph, x : x + pw])
            view, vv = cells(drawn[y : y + ph, x : x + pw])
            valid = (gv < 10) & (vv < 10)
            yy, xx = np.where(valid)
            ix = np.clip(((x + (xx + 0.5) * pw / 40) * 40 / w).astype(int), 0, 39)
            iy = np.clip(((y + (yy + 0.5) * ph / 24) * 24 / h).astype(int), 0, 23)
            occupied = np.zeros_like(flat)
            occupied[ids[:, 1], ids[:, 0]] = True
            select = occupied[iy, ix]
            if select.sum() >= 90:
                xx, yy = xx[select], yy[select]
                centers = np.column_stack(((xx + 0.5) / 40, (yy + 0.5) / 24)).astype(np.float32)
                target, base = goal[yy, xx], view[yy, xx]
        colors = _layers(centers, target, base, min(3, remaining), strength)
        if colors:
            remaining -= len(colors)
            if p["bg"] != "none":
                colors.append(p["bg"])
            result[p["sel"]] = {"background-image": ",".join(colors)}
    return result
