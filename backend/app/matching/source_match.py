"""Compare alternative shared image matches using spatial support, before user confirmation."""
from __future__ import annotations
import re
import cv2
import numpy as np
from PIL import Image

from app.rendering.rendered_layers import _features,_fit
from app.storage import get_nas_element_image_variant_path

def unique_assets(catalog):
    found=set()
    for entry in catalog:
        key=(entry.get('image_hash') or entry['id'],entry.get('element_kind'))
        if key not in found:
            found.add(key)
            yield entry

def sample(im):
    im.thumbnail((640,640))
    rgba=im.convert('RGBA')
    patch=Image.new('RGB',im.size,(38,38,38))
    patch.paste(rgba,mask=rgba.getchannel('A'))
    return np.array(patch.convert('L'))

def correct_bindings(ref,items,catalog):
    boxes=[it for it in items if it.get('element_kind')=='texture' and it.get('rect')
           and min(it['rect']['w'],it['rect']['h'])>=80]
    if not boxes or ref.shape[0]*ref.shape[1]>9000000:
        return
    gray=cv2.cvtColor(ref,cv2.COLOR_RGB2GRAY)
    scene=_features(gray)
    candidates=[]
    poses=[]
    support={}
    for el in list(unique_assets(catalog))[:24]:
        digest=el.get('image_hash')
        if not re.fullmatch('[0-9a-f]{64}',digest or '') or el.get('element_kind') not in (None,'texture'):
            continue
        try:
            path=get_nas_element_image_variant_path(digest,'original')
            with Image.open(path) as im:
                a=sample(im)
            hit=_fit(scene,a)
        except (ValueError,OSError,cv2.error):
            continue
        if not hit:
            continue
        q,m,flip=hit
        # A weak partial match must not lock a binding before competing
        # full artwork has been evaluated, even when it matches mirrored.
        poses.append((el,a,m,flip,q))
        h,w=a.shape
        cx,cy=m@[w/2,h/2,1]
        scale=np.linalg.norm(m[:,0])
        x,y=round(cx-w*scale/2),round(cy-h*scale/2)
        width,height=round(w*scale),round(h*scale)
        if min(width,height)<60 or min(x,y)<-1 or x+width>gray.shape[1] or y+height>gray.shape[0]:
            continue
        box=dict(x=max(0,x),y=max(0,y),w=width,h=height)
        candidates.append((q,el,flip,m,box))
        if not flip and abs(m[1,0])<scale*.025 and m[0,0]>0 and min(x,y)>=0:
            raster=cv2.resize(a,(width,height),interpolation=cv2.INTER_AREA)
            support[el['id']]=(el,box,_edge_match(raster,gray[y:y+height,x:x+width]))
    _whole_instances(items,support,gray)
    for item in boxes:
        if item not in items:
            continue
        r=item['rect']
        def compatible(box):
            dx=abs((r['x']+r['w']/2)-(box['x']+box['w']/2))
            dy=abs((r['y']+r['h']/2)-(box['y']+box['h']/2))
            return (dx<r['w']*.37 and dy<r['h']*.45 and
                    all(.5<box[k]/r[k]<2.2 for k in ('w','h')))
        matching=[hit for hit in candidates if compatible(hit[-1])]
        if not matching:
            continue
        quality,el,flip,m,box=max(matching,key=lambda a:a[0])
        prior=max((v[0] for v in matching if v[1]['id']==item.get('matched_element_id')),default=0)
        if el['id']==item.get('matched_element_id'):
            continue
        # Do not replace an already well registered source cropped at a canvas edge.
        for old,a,transform,_,strength in poses:
            if old['id']!=item.get('matched_element_id'):
                continue
            cx,cy=transform@[a.shape[1]/2,a.shape[0]/2,1]
            if r['x']<=cx<=r['x']+r['w'] and r['y']<=cy<=r['y']+r['h']:
                prior=max(prior,strength)
        if quality<max(24 if item.get('matched_element_id') else 32,prior*2) or flip or m[0,0]<=0 or abs(m[1,0]/m[0,0])>.025:
            continue
        if not item.get('matched_element_id') and not all(.55<box[k]/r[k]<1.85 for k in ('w','h')):
            continue
        if any(t is not item and t.get('matched_element_id')==el['id'] and compatible(t['rect']) for t in items):
            continue
        item.update(matched_element_id=el['id'],matched_element_kind='texture',base_width=box['w'],
                    base_height=box['h'],rect=box,match_reason='共享库中有覆盖范围更完整的特征匹配',
                    match_confidence='high',appearance_desc=el.get('appearance_desc') or el['name'],
                    effect_desc='已按完整源图定位。保持源图比例，结合原稿判断边缘蒙版、透明度与遮挡。')
    for el,a,m,flip,q in poses:
        _registered_pose(items,el,gray,a,m,flip,q)

def detail(a):
    f=a.astype('float32')
    return np.clip(f-cv2.GaussianBlur(f,(0,0),3),-45,45)


def _edge_match(src,ref):
    """Signed high frequency overlap. Penalize unobserved extra edges and omitted detail."""
    a,b=detail(src),detail(ref)
    return float(2*(a*b).sum()/max(1.,(a*a+b*b).sum()))


def _center_in(r,box):
    return all(box[p]<=r[p]+r[l]/2<=box[p]+box[l] for p,l in [('x','w'),('y','h')])


def _overlap(a,b):
    return all(a[p]<b[p]+b[l] and b[p]<a[p]+a[l] for p,l in [('x','w'),('y','h')])


def _whole_instances(items,support,gray):
    """Resolve subpart-vs-whole ambiguities only when the registered source explains both."""
    for ident,(el,box,score) in sorted(support.items(),key=lambda i:-i[1][2]):
        if score<.52:
            continue
        bound=[i for i in items if i.get('element_kind')=='texture' and
               str(i.get('matched_element_id'))==str(ident) and i.get('rect') and _center_in(i['rect'],box)]
        # The model may suggest only a related variant. A much better aligned
        # alternative can replace that automatic suggestion after checking the
        # shared patch. Never add a new layer just because it scored well.
        if not bound and score<.64:
            continue
        item=bound[0] if bound else None
        r=item['rect'] if item else box
        # A registered original can supply a clipped detail and its surrounding artwork
        # as a single instance. Do not merge actual repetitions of the same source.
        fragments=r['w']*r['h']<.36*box['w']*box['h']
        competing=[]
        for other in items:
            if other is item or other.get('element_kind')!='texture':
                continue
            key=other.get('matched_element_id')
            if key==ident or key not in support or not other.get('rect'):
                continue
            alt,ob,quality=support[key]
            if quality+.21>=score or not _center_in(ob,box) or not _center_in(box,ob):
                continue
            if not _center_in(other['rect'],ob):
                continue
            # Keep independent foreground/background layers. Two alternatives must
            # explain the same local edges, even if their outer margins differ.
            x=max(box['x'],ob['x'])
            y=max(box['y'],ob['y'])
            right=min(box['x']+box['w'],ob['x']+ob['w'])
            bottom=min(box['y']+box['h'],ob['y']+ob['h'])
            if right-x<48 or bottom-y<48:
                continue
            def patch(entry,src):
                path=get_nas_element_image_variant_path(entry['image_hash'],'original')
                with Image.open(path) as image:
                    raster=sample(image)
                view=cv2.resize(raster,(src['w'],src['h']),interpolation=cv2.INTER_AREA)
                return view[y-src['y']:bottom-src['y'],x-src['x']:right-src['x']]
            try:
                similar=_edge_match(patch(el,box),patch(alt,ob))
            except (OSError,ValueError,cv2.error):
                continue
            if similar>.23 and (fragments or other.get('match_reason')=='多点特征与位置一致'
                    or (item is None and score-quality>=.27 and len(bound)==0)):
                competing.append(other)
        replace_only=item is None
        if replace_only:
            if len(competing)!=1:
                continue
            item=competing.pop()
            item.update(matched_element_id=ident,matched_element_kind='texture',
                        appearance_desc=el.get('appearance_desc') or el.get('name',''))
        if replace_only or competing or (fragments and len(bound)==1 and
             all(not _overlap(i['rect'],box) for i in items if i is not item and i.get('rect'))):
            for other in competing:
                items.remove(other)
            item.update(rect=box,base_width=box['w'],base_height=box['h'],
                        name=el.get('name') or item['name'],match_confidence='high',
                        match_reason='同一图元的局部与整体特征一致，按完整原图定位',
                        effect_desc='源文件整体已配准，包含内部细节，只绘制一次。黑底发光素材用 screen 并消融边缘。')
    return items


def _registered_pose(items,el,ref,image,m,flip,quality):
    """Only emit a pose if distinctive visible pixels agree inside every named area."""
    uses=[item for item in items if item.get('matched_element_id')==el['id']
          and item.get('element_kind')=='texture' and item.get('rect')]
    if not uses or quality<9:
        return
    angle=np.degrees(np.arctan2(m[1,0],m[0,0]))
    if abs(angle)<3 and not flip:
        return
    h,w=image.shape
    cx,cy=m@[w/2,h/2,1]
    size=np.linalg.norm(m[:,0])
    tw,th=round(w*size),round(h*size)
    if min(tw,th)<55 or max(tw,th)>max(ref.shape)*1.8:
        return
    if flip:
        image=cv2.flip(image,1)
    for item in uses:
        r=item['rect']
        x,y,bw,bh=(int(r[k]) for k in ('x','y','w','h'))
        if min(bw,bh)<25:
            return
        T=m.copy()
        T[:,2]-=[x,y]
        local=cv2.warpAffine(image,T,(bw,bh),borderMode=cv2.BORDER_REPLICATE)
        goal=ref[y:y+bh,x:x+bw]
        if local.shape!=goal.shape:
            return
        a,b=detail(local),detail(goal)
        points=(abs(a)>max(1.2,np.percentile(abs(a),88)))
        if points.sum()<75 or np.std(b[points])<1:
            return
        sim=np.sum(a[points]*b[points])/max(1.,np.linalg.norm(a[points])*np.linalg.norm(b[points]))
        if sim<.32:
            # Foreground lettering can obscure the middle of a registered layer.
            # Demand at least two independent visible regions with signed detail.
            votes=0
            for seg in np.array_split(np.arange(bw),4):
                hit=points[:,seg]
                if hit.sum()<120:
                    continue
                u,v=a[:,seg][hit],b[:,seg][hit]
                corr=float((u*v).sum()/max(1.,np.linalg.norm(u)*np.linalg.norm(v)))
                votes+=corr>.34
            if quality<12 or sim<.16 or votes<2:
                return
    # Only collapse when the same geometrical transform explains the proposed parts.
    lead=uses[0]
    for item in uses[1:]:
        items.remove(item)
    box=lead['rect']
    if len(uses)>1:
        for axis,key in [('x','w'),('y','h')]:
            low=min(t['rect'][axis] for t in uses)
            high=max(t['rect'][axis]+t['rect'][key] for t in uses)
            box[axis],box[key]=low,high-low
        lead.update(base_width=box['w'],base_height=box['h'])
    note=(f"多点配准得到同一连续图层。可见框不同于绘制框，仅用一张完整原图，"
          f"以画布为父级，left:{round(cx-tw/2)}px;top:{round(cy-th/2)}px;width:{tw}px;"
          f"height:{th}px;transform-origin:center;transform:rotate({angle:.2f}deg)"
          +(" scaleX(-1)" if flip else "")+"。颜色、遮挡按原稿。")
    lead['effect_desc']=(note+str(lead.get('effect_desc') or ''))[:560]
