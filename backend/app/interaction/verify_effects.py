"""Browser postflight for the pixel effects of actual controls and shared assets.

Call await verify_effects(page, reference_rgb, snapshot) on a script-disabled
Chromium page after fonts have loaded. snapshot() must return PNG bytes at 1x.
Returns verified CSS and diagnostic records. The original DOM is restored.
"""
from __future__ import annotations
import time
import cv2
import numpy as np

_CANDIDATES = r"""()=>{
 const found=[];
 for(const e of document.querySelectorAll('img,a,button,[role=button]')){
   const c=getComputedStyle(e),r=e.getBoundingClientRect();
   if(r.width<12||r.height<10||c.opacity<.2||c.visibility!=='visible'||r.left<0||
      r.top<0||r.right>innerWidth||r.bottom>innerHeight)continue;
   let kind='',css='';
   if(e.tagName==='IMG'&&e.complete&&e.naturalWidth&&
      r.width*r.height<innerWidth*innerHeight*.09&&['screen','lighten','plus-lighter','multiply'].includes(c.mixBlendMode)){
       // A blend can make an image disappear on a light or dark parent.
       kind='blend'; css='mix-blend-mode:normal!important';
   }else if(e.tagName!=='IMG'&&e.children.length===0&&e.textContent.trim()&&c.position==='absolute'&&
      r.width*r.height>innerWidth*innerHeight*.05&&c.backgroundImage==='none'){
       const range=document.createRange();range.selectNodeContents(e);
       const t=range.getBoundingClientRect();
       if(t.width*t.height>=.07*r.width*r.height||t.height<6)continue;
       const shared=[...e.classList].some(k=>[...document.getElementsByClassName(k)].some(a=>a.tagName!==e.tagName&&a.children.length));
       if(!shared||!e.closest('nav,[role=navigation]'))continue;
       kind='scope'; css='padding:0!important;width:max-content!important;height:auto!important;background:transparent!important';
   }
   if(!kind)continue;
   let p=e,sel='';
   while(p&&p!==document.body&&p.parentElement){
     sel='>:nth-child('+([].indexOf.call(p.parentElement.children,p)+1)+')'+sel;
     p=p.parentElement;
   }
   if(!sel||sel.length>220||p!==document.body)continue;
   let sibling=null;
   if(kind==='blend'&&e.parentElement&&e.parentElement!==document.body){
     const parent=e.parentElement,p=parent.getBoundingClientRect(),s=getComputedStyle(parent);
     if(s.position==='absolute'&&s.translate==='none'&&s.transform==='none'&&s.overflow==='visible'&&
        p.width<4.5*r.width&&p.height<5*r.height&&p.width>1.4*r.width&&p.height>1.7*r.height&&
        parent.querySelectorAll('img').length===1){
        const options=[...parent.children].filter(n=>n!==e&&n.textContent.trim()&&
          n.children.length===0&&getComputedStyle(n).position==='absolute'&&getComputedStyle(n).translate!=='none');
        if(options.length===1){
           const child=options[0],t=getComputedStyle(child).translate.split(' ');
           if(t.length===2&&t.every(q=>q.endsWith('px'))){
              sibling={parent:'body'+sel.slice(0,sel.lastIndexOf('>')),child:[...parent.children].indexOf(child)+1,
                       move:t.map(parseFloat),rect:[p.left,p.top,p.width,p.height].map(Math.round)};
           }
        }
     }
   }
   if(sibling){
     const candidates=[...e.parentElement.children].filter(n=>n.matches('button,a,[role=button]'));
     if(candidates.length===1){
        const n=candidates[0],style=getComputedStyle(n),col=style.backgroundColor.match(/^rgb\((\d+), (\d+), (\d+)\)$/);
        const b=n.getBoundingClientRect();
        if(col&&style.position==='absolute'&&style.translate==='none'&&style.transform==='none'&&b.width>2*b.height)
           sibling.button={index:[...n.parentElement.children].indexOf(n)+1,color:col.slice(1).map(Number),
              rect:[b.x,b.y,b.width,b.height].map(Math.round)};
     }
   }
   found.push({kind,sibling,css:'body'+sel+'{'+css+'}',box:[r.x,r.y,r.width,r.height].map(Math.round)});
   if(found.length>=14)break;
 }
 return found;
}"""

def button_css(parent,spec,ax,ay,goal):
    if not spec:
        return ''
    x,y,w,h=spec['rect']
    px,py=round(x+ax),round(y+ay)
    left,top=max(0,px-w//3),max(0,py-h)
    view=goal[top:py+2*h,left:px+w+w//3]
    if not view.size:
        return ''
    keep=(np.max(abs(view.astype('int16')-spec['color']),axis=2)<17).astype('uint8')
    regions=cv2.connectedComponentsWithStats(keep)[2][1:]
    found=[(a+left,b+top,c,d) for a,b,c,d,area in regions
           if .78*w<c<1.29*w and .68*h<d<1.32*h and area>.63*c*d
           and abs(a+left+c/2-px-w/2)<.19*w and abs(b+top-py)<.95*h]
    if len(found)!=1:return ''
    u,v,w2,h2=found[0]
    return (parent+f">:nth-child({spec['index']})"+'{'
            f'translate:{u-px}px {v-py}px!important;width:{w2}px!important;height:{h2}px!important}}')


def refit(item,rendered,goal):
    """Recover a local translated or rescaled logo only from a strong, unique color match."""
    x,y,w,h=item['box']
    if min(w,h)<18 or max(w,h)>175 or max(w,h)>min(w,h)*3:
        return
    patch=rendered[y:y+h,x:x+w]
    if patch.std()<10:
        return
    H,W=goal.shape[:2]
    l,t=max(0,x-w),max(0,y-2*h)
    area=goal[t:min(y+3*h,H),l:min(x+2*w,W)]
    best=[]
    for scale in np.arange(.55,1.30,.025):
        ww,hh=round(w*scale),round(h*scale)
        if ww>=area.shape[1] or hh>=area.shape[0]:
            continue
        thumb=cv2.resize(patch,(ww,hh),interpolation=cv2.INTER_AREA)
        corr=cv2.matchTemplate(area,thumb,cv2.TM_CCOEFF_NORMED)
        _,q,_,(u,v)=cv2.minMaxLoc(corr)
        if q<.86:continue
        corr[max(0,v-hh//2):v+hh//2,max(0,u-ww//2):u+ww//2]=0
        if q-corr.max()<.10:continue
        best.append((q,u+l,v+t,ww,hh))
    if not best:
        return
    q,nx,ny,ww,hh=max(best)
    sel=item['css'].split('{')[0]
    dx,dy=nx-x,ny-y
    group=''
    sibling=item.get('sibling')
    x1,y1=min(x,nx),min(y,ny)
    right,bottom=max(x+w,nx+ww),max(y+h,ny+hh)
    if sibling:
        ax,ay=sibling['move']
        cx,cy,cw,ch=sibling['rect']
        if (abs(ax-dx-(ww-w)/2)<w*.35 and abs(ay-dy-(hh-h)/2)<h*.26
                and abs(ay)>h*.25 and abs(ay)<ch*.5 and abs(ax)<cw*.3):
            # A previously aligned label already confirms this translation.
            # Move its whole parent and cancel the label's local translation.
            parent=sibling['parent']
            group=(parent+f'{{translate:{ax}px {ay}px!important}}'
                   +parent+f">:nth-child({sibling['child']}){{translate:none!important}}")
            group+=button_css(parent,sibling.get('button'),ax,ay,goal)
            dx-=ax
            dy-=ay
            x1,y1=min(x1,cx,round(cx+ax)),min(y1,cy,round(cy+ay))
            right,bottom=max(right,cx+cw,round(cx+cw+ax)),max(bottom,cy+ch,round(cy+ch+ay))
    css=(group+sel+'{mix-blend-mode:normal!important;-webkit-box-reflect:unset!important;'
         f'translate:{dx}px {dy}px!important;width:{ww}px!important;height:{hh}px!important}}')
    return css,[x1,y1,right-x1,bottom-y1]


async def verify_effects(page, reference_rgb, snapshot, *, seconds=4., max_frames=24):
    deadline=time.monotonic()+seconds
    if max_frames<2 or seconds<=0:
        return "", []
    candidates=await page.evaluate(_CANDIDATES)
    if not candidates:
        return '', []
    def decode(raw):
        return cv2.cvtColor(cv2.imdecode(np.frombuffer(raw,np.uint8),cv2.IMREAD_COLOR),cv2.COLOR_BGR2RGB)
    base=decode(await snapshot())
    if base.shape!=reference_rgb.shape:
        raise ValueError("reference and rendering must have identical dimensions")
    handle=await page.evaluate_handle('()=>document.head.appendChild(document.createElement("style"))')
    applied=''
    details=[]
    try:
        frames=1
        for item in candidates:
            if time.monotonic()>=deadline or frames>=max_frames:
                break
            frames+=1
            await handle.evaluate('(node,css)=>node.textContent=css',applied+item['css'])
            changed=decode(await snapshot())
            x,y,w,h=item['box']
            if (item['kind']=='blend' and
                cv2.absdiff(base[y:y+h,x:x+w],changed[y:y+h,x:x+w]).mean()>4):
                fitted=refit(item,changed,reference_rgb)
                if fitted and frames<max_frames and time.monotonic()<deadline:
                    frames+=1
                    alt,region=fitted
                    await handle.evaluate('(node,css)=>node.textContent=css',applied+alt)
                    trial=decode(await snapshot())
                    conflict=await page.evaluate("""sel=>{
                        const e=document.querySelector(sel),r=e.getBoundingClientRect();
                        for(const t of e.parentElement.children){
                           if(t===e||!t.textContent.trim())continue;
                           const range=document.createRange();range.selectNodeContents(t);
                           for(const p of range.getClientRects()){
                             if(p.width>2&&p.height>3&&p.top<r.bottom-1&&p.bottom>r.top+1&&p.right>r.left&&p.left<r.right)return true;
                           }
                        }
                        return false;
                    }""",item['css'].split('{')[0])
                    if not conflict and cv2.norm(trial,reference_rgb,cv2.NORM_L1)<cv2.norm(changed,reference_rgb,cv2.NORM_L1):
                        item.update(css=alt,kind='refit',scored_box=region)
                        changed=trial
                        x,y,w,h=region
            # Include the perimeter where the translated container casts its shadow.
            pad=round(min(w,h)*.08) if item['kind']=='refit' and item.get('sibling') else 3
            roi=np.s_[max(0,y-pad):y+h+pad,max(0,x-pad):x+w+pad]
            before=cv2.absdiff(base,reference_rgb)
            after=cv2.absdiff(changed,reference_rgb)
            delta=before[roi].astype('float32')-after[roi]
            loss=delta.mean(axis=2)
            pos=float(np.maximum(loss,0).sum())
            neg=float(np.maximum(-loss,0).sum())
            local=float(loss.mean())
            tiles=cv2.resize(loss,(6,6),interpolation=cv2.INTER_AREA)
            keep=bool(local>2 and neg<pos*.18 and tiles.min()>-8 and
                      float(before.sum())-float(after.sum())>(pos-neg)*2.9 and
                      np.count_nonzero(loss>4)>.04*loss.size)
            if keep:
                applied+=item['css']+'\n'
                base=changed
            details.append({**item,'before':round(float(before[roi].mean()),3),
                            'after':round(float(after[roi].mean()),3),'kept':keep})
    finally:
        await handle.evaluate('node=>node.remove()')
        await handle.dispose()
    return applied,details


async def fit_effects(page, reference, snapshot, seconds=3.):
    css,_=await verify_effects(page,reference,snapshot,seconds=seconds)
    if css:
        await page.evaluate("css=>{const e=document.createElement('style');e.textContent=css;document.head.append(e)}",css)
    return css
