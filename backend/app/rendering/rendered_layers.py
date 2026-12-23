"""Propose transforms for misplaced raster layers after the first browser render."""
import base64
import math
import cv2
import numpy as np

# Only inspect non-repeated, positioned artwork. Keep selectors independent of user input.
SAMPLES = """() => {
 const out=[];
 const imgs=Array.from(document.querySelectorAll('img[data-pf-role="texture"]'));
 for(const img of imgs){
   const r=img.getBoundingClientRect(), cs=getComputedStyle(img);
   if(out.length>=5) break;
   const wrapped=img.parentElement.childElementCount===1 &&
      getComputedStyle(img.parentElement).position==='absolute' &&
      getComputedStyle(img.parentElement).transform==='none';
   if((cs.position!=='absolute'&&!wrapped)||cs.transform!=='none'||cs.scale!=='none'||cs.translate!=='none'||
      Math.min(r.width,r.height)<90||!img.complete||!img.naturalWidth||
      !img.src.startsWith('data:image/png')||imgs.some(x=>x!==img&&x.src===img.src))continue;
   let el=img,sel='';
   while(el && el!==document.body){
     const parent=el.parentElement;
     sel='>:nth-child('+(Array.prototype.indexOf.call(parent.children,el)+1)+')'+sel;
     el=parent;
   }
   if(!el||sel.length>200)continue;
   const canvas=document.createElement('canvas'),k=Math.min(1,560/Math.max(img.naturalWidth,img.naturalHeight));
   canvas.width=Math.round(k*img.naturalWidth);canvas.height=Math.round(k*img.naturalHeight);
   if(Math.min(canvas.width,canvas.height)<32)continue;
   const ctx=canvas.getContext('2d');
   ctx.fillStyle='rgb(38,38,38)';ctx.fillRect(0,0,canvas.width,canvas.height);
   ctx.imageSmoothingQuality='high';ctx.drawImage(img,0,0,canvas.width,canvas.height);
   out.push({screen:[cs.mixBlendMode,getComputedStyle(img.parentElement).mixBlendMode].includes('screen'), mask:cs.maskImage!=='none' && !cs.maskImage.startsWith('linear-gradient('),sel:'body'+sel,box:[r.x,r.y,r.width,r.height],png:canvas.toDataURL().split(',')[1]});
 }
 return out;
}"""


def _features(im):
    pts, desc = cv2.SIFT_create(3000, contrastThreshold=.012).detectAndCompute(im, None)
    return np.float32([p.pt for p in pts]) + .5, desc


def _fit(scene, image):
    points, descriptors = scene
    if descriptors is None or len(descriptors) < 6:
        return None
    h, w = image.shape
    best = None
    for flip in (False, True):
        kp, desc = _features(cv2.flip(image, 1) if flip else image)
        if desc is None or len(desc) < 6:
            continue
        pairs = cv2.BFMatcher().knnMatch(desc, descriptors, k=2)
        good = [m for m, n in pairs if m.distance < .78 * n.distance]
        if len(good) < 6:
            continue
        src = np.float32([kp[m.queryIdx] for m in good])
        dst = np.float32([points[m.trainIdx] for m in good])
        M, mask = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=2.5, maxIters=1200)
        if M is None:
            continue
        keep = mask.ravel() > 0
        support = np.unique(src[keep].round(), axis=0)
        if len(support) < 5 or keep.mean() < .45 or min(np.ptp(support,axis=0)/[w,h]) < .14:
            continue
        if cv2.contourArea(cv2.convexHull(support)) < .025*w*h:
            continue
        quality = len(support) * keep.mean()
        if best is None or quality > best[0]:
            best = quality, M, flip
    return best


def proposals(ref, samples):
    if not samples or not hasattr(cv2, "SIFT_create"):
        return []
    scene = _features(ref)
    result = []
    for sample in samples:
        raw = np.frombuffer(base64.b64decode(sample["png"]), np.uint8)
        image = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
        if image is None:
            continue
        hit = _fit(scene, image)
        if not hit:
            continue
        _, M, flip = hit
        x, y, bw, bh = sample["box"]
        h, w = image.shape
        cx, cy = M @ [w/2, h/2, 1]
        dx, dy = cx-x-bw/2, cy-y-bh/2
        # Never move artwork to a different region or accept unbounded magnification.
        if abs(dx) > bw*.65 or abs(dy) > bh*.85:
            continue
        angle = math.degrees(math.atan2(M[1,0],M[0,0]))
        ratio = np.linalg.norm(M[:,0])
        if not .25 < ratio*max(w,h)/max(bw,bh) < 4:
            continue
        if not flip and abs(angle) < 1 and abs(ratio*max(w,h)/max(bw,bh)-1)<.05:
            continue
        result.append({sample["sel"]: {
            "transform-origin":"center",
            "object-fit":"fill",
            "transform": (f"translate({dx:.2f}px,{dy:.2f}px) rotate({angle:.2f}deg) "
                          f"scale({(-1 if flip else 1)*ratio*w/bw:.5f},{ratio*h/bh:.5f})")
        }})
        # A source may include an outer frame, or continue below the intended crop.
        # Test a second candidate with the visible envelope preserved.
        if abs(angle) > 5 or sample["mask"]:
            continue
        css = dict(result[-1][sample["sel"]])
        if sample["screen"] and ratio*w > 1.5*bw and ratio*h > 1.3*bh:
            rx, ry = 60*bw/(ratio*w), 60*bh/(ratio*h)
            css["mask-image"] = (f"radial-gradient(ellipse {rx:.2f}% {ry:.2f}% at center,"
                                 "black 76%,transparent 100%)")
        elif not sample["screen"] and (flip or (dy > bh*.12 and ratio*h > bh*1.25)):
            edge = min(97, 50+100*(bh/2-dy)/(ratio*h))
            css["mask-image"] = (f"linear-gradient(black {edge-18:.1f}%,"
                                 f"transparent {edge+4:.1f}%)")
        else:
            continue
        result.append({sample["sel"]:css})
    return result


# Only apply defocus when the reference has matching structure and a
# measurable loss of fine detail in a region of an illustration.
_FOCUS_AREAS = """() => {
 if (!['none','normal'].includes(getComputedStyle(document.body,'::after').content)
     || [document.body,document.documentElement].some(e=>getComputedStyle(e).transform!=='none')) return [];
 const rect=e=>{const r=e.getBoundingClientRect();return [r.left,r.top,r.right,r.bottom].map(Math.round)};
 const boxes=Array.from(document.querySelectorAll('img[data-pf-role="texture"]')).filter(e=>{
  const s=getComputedStyle(e), r=e.getBoundingClientRect();
  return e.complete && s.mixBlendMode==='normal' && r.width>=100 && r.height>=110 &&
     r.width<innerWidth*.7 && r.height<innerHeight*.7 && s.visibility==='visible'
 }).slice(0,10).map(rect);
 if(!boxes.length)return [];
 const avoid=Array.from(document.querySelectorAll('button,input,select,a,textarea,[role=button]')).map(rect);
 const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT), range=document.createRange();
 while(walker.nextNode()){
  if(!walker.currentNode.textContent.trim())continue;
  range.selectNodeContents(walker.currentNode);avoid.push(rect(range));
  if(avoid.length>450)return [];
 }
 return [boxes,avoid];
}"""


def focus_rules(ref, shown, areas):
    if not areas or ref.shape != shown.shape:
        return {}
    boxes, avoid = areas
    height, width = ref.shape
    best, result = 0, {}
    for x, y, right, bottom in boxes:
        if (right-x)*(bottom-y)>1_200_000:
            continue
        x, y, right, bottom = max(0,x), max(0,y), min(width,right), min(height,bottom)
        w, h = right-x, bottom-y
        if min(w,h)<100:
            continue
        goal = ref[y:bottom,x:right].astype(np.float32)
        actual = shown[y:bottom,x:right].astype(np.float32)
        # Both the sharp part and the low frequencies in the soft part must agree.
        smooth = cv2.GaussianBlur(actual, (0,0), 3)
        target = cv2.GaussianBlur(goal, (0,0), 3)
        if min(target.std(),smooth.std()) < 10 or np.corrcoef(target.ravel(),smooth.ravel())[0,1] < .78:
            continue
        horizontal = np.clip(np.mean(abs(actual-smooth),axis=0),0,20)
        active = np.flatnonzero(horizontal>1.2)
        if len(active)<w*.18:
            continue
        l, r = max(0,int(active[0])-8),min(w,int(active[-1])+9)
        # Shrink the visible box when another layer covers the image edge.
        cuts=np.linspace(0,h,17,dtype=int)
        soft=[]
        for low, high in zip(cuts,cuts[1:]):
            band=np.s_[low:high,l:r]
            energy=(actual-smooth)[band].std()
            if energy>4 and (goal-target)[band].std()<.6*energy:
                soft.append(int(low))
        for pivot in soft:
            for fraction in (.25,.36):
                span=round(h*fraction)
                top=max(y,min(bottom-span,y+pivot-span//3))
                reverse=pivot<h*.35
                if any(x+l < b and x+r > a and top < d and top+span > c for a,c,b,d in avoid):
                    continue
                roi=np.s_[top-y:top-y+span,l:r]
                edges=(actual-smooth)[roi]
                desired=(goal-target)[roi]
                if edges.std()<3 or desired.std()>.83*edges.std():
                    continue
                region=actual[roi]
                expect=goal[roi]
                base=np.abs(region-expect).mean()
                if base < 3:
                    continue
                for radius in (3,6,10):
                    blurred=cv2.GaussianBlur(region,(0,0),radius)
                    gain=base-np.abs(blurred-expect).mean()
                    quality=gain*span*(r-l)
                    if gain<max(.65,base*.05) or quality<=best:
                        continue
                    best=quality
                    direction='to top' if reverse else 'to bottom'
                    result={'body::after':{
                        'content':'""','position':'fixed','pointer-events':'none','z-index':'2147483646',
                        'left':f'{x+l}px','top':f'{top}px','width':f'{r-l}px','height':f'{span}px',
                        'backdrop-filter':f'blur({radius}px)',
                        'mask-image':f'linear-gradient({direction},transparent,black 39%,black 81%,transparent)',
                    }}
    return result
