"""Align rendered editable glyphs, measured on the same browser as final export.

The reference is only used for comparing placement. No reference pixels or text are
added to the page. Every accepted rule is checked against a fresh browser render.
"""
import asyncio
import time

import cv2
import numpy as np

_MEASURE = """() => {
 const nodes=[];
 const pth = n => {
    let s='';
    for(;n&&n!==document.body;n=n.parentElement){
      if(!n.parentElement)return '';
      s='>:nth-child('+([].indexOf.call(n.parentElement.children,n)+1)+')'+s;
    }
    return 'body'+s;
 };
 for(const n of document.querySelectorAll('body *')) {
    if(!(n instanceof HTMLElement)||n.children.length||!n.textContent.trim()||
       !n.matches('div,span,p,strong,em,h1,h2,h3,h4,h5,h6,b,i,a,label,small,time,li,button'))continue;
    const cs=getComputedStyle(n),f=parseFloat(cs.fontSize);
    if(cs.visibility!=='visible'||cs.transform!=='none'||cs.opacity<.25||!(f>=11 && f<=150))continue;
    const r=document.createRange();r.selectNodeContents(n);
    const list=[...r.getClientRects()].filter(a=>a.width>1&&a.height>1);
    if(list.length!==1)continue;
    const a=list[0],box=n.getBoundingClientRect();
    if(a.width<12||a.height<9||a.height>175||a.width>innerWidth*.83||
       a.x<0||a.y<0||a.right>innerWidth||a.bottom>innerHeight)continue;
    const plain=cs.backgroundImage==='none'&&cs.backgroundColor==='rgba(0, 0, 0, 0)'&&
       cs.boxShadow==='none'&&box.height<2.1*f&&!n.matches('a,button,li');
    let tr=[0,0];
    if(cs.translate!=='none'){
       const t=cs.translate.split(' ');
       if(t.some(u=>!u.endsWith('px')))continue;
       tr=[parseFloat(t[0]),parseFloat(t[1]||'0')];
    }
    const sel=pth(n);if(!sel||sel.length>260)continue;
    nodes.push({sel,f,plain,tr,box:[a.x,a.y,a.width,a.height]});
    if(nodes.length>=145)break;
 }
 return nodes;
}"""


def _edges(a):
    a=a.astype('float32')
    return a-cv2.GaussianBlur(a,(0,0),1.45)


def propose(shot, blank, goal, nodes):
    h,w=goal.shape
    rendered=_edges(shot)
    target=_edges(goal)
    visible=cv2.absdiff(shot,blank)
    proposals=[]
    for item in nodes:
        x,y,tw,th=map(round,item['box'])
        if tw<10 or th<8 or x<0 or y<0:
            continue
        # Compare actual ink rather than line-box extents. Tiny punctuation and
        # partially occluded words cannot establish a safe translation by themselves.
        patch=visible[y:y+th,x:x+tw]
        yy,xx=np.where(patch>12)
        if xx.size<24 or np.ptp(xx)<tw*.4 or np.ptp(yy)<th*.25:
            continue
        left,top=int(x+xx.min()),int(y+yy.min())
        fw,fh=int(np.ptp(xx)+1),int(np.ptp(yy)+1)
        pad=min(28,max(6,int(.6*item['f'])))
        l,t=max(0,left-pad),max(0,top-pad)
        rx,ry=min(w,left+fw+pad),min(h,top+fh+pad)
        tpl=rendered[top:top+fh,left:left+fw]
        search=target[t:ry,l:rx]
        if min(tpl.shape)<5 or tpl.std()<3.:
            continue
        sim=cv2.matchTemplate(search,tpl,cv2.TM_CCOEFF_NORMED)
        old=sim[top-t,left-l]
        _,q,_,(u,v)=cv2.minMaxLoc(sim)
        dx,dy=l+u-left,t+v-top
        minimum=.45 if item['plain'] else .7
        if not item['plain'] and (abs(dx)>4 or abs(dy)>4):
            continue
        if q<minimum or q-old<.07 or not (dx or dy):
            continue
        if abs(dx)>fw*.46 or abs(dy)>max(6,fh*.8):
            continue
        # Alternative peaks far from the first indicate an ambiguous repeating pattern.
        other=sim.copy()
        other[max(0,v-3):v+4,max(0,u-3):u+4]=-1
        if other.max()>q-.029:
            continue
        tx,ty=item['tr']
        rule=item['sel']+'{translate:'+f'{tx+dx:.2f}px {ty+dy:.2f}px!important'+'}'
        proposals.append((rule,(max(0,l-2),max(0,t-2),min(w,rx+2),min(h,ry+2))))
    return proposals


def _compare(ref,before,after):
    return ((cv2.absdiff(before,ref).astype('float32')-cv2.absdiff(after,ref))
         + (np.abs(_edges(before)-_edges(ref))-np.abs(_edges(after)-_edges(ref)))*1.35)


async def fit_ink(page,reference,snapshot,seconds=4):
    started=time.monotonic()
    nodes=await page.evaluate(_MEASURE)
    if not nodes:
        return ''
    target=cv2.cvtColor(reference,cv2.COLOR_RGB2GRAY)
    await page.evaluate("()=>document.head.appendChild(document.createElement('style'))")
    async def render(css):
        await page.evaluate("css=>document.head.lastElementChild.textContent=css",css)
        return cv2.imdecode(np.frombuffer(await snapshot(),np.uint8),cv2.IMREAD_GRAYSCALE)
    before=await render('')
    off=','.join(n['sel'] for n in nodes)+'{color:transparent!important;-webkit-text-fill-color:transparent!important;text-shadow:none!important}'
    blank=await render(off)
    proposals=await asyncio.to_thread(propose,before,blank,target,nodes)
    if not proposals or time.monotonic()-started>seconds:
        await page.evaluate("()=>document.head.lastElementChild.textContent=''")
        return ''
    css='\n'.join(rule for rule,_ in proposals)
    trial=await render(css)
    gain=await asyncio.to_thread(_compare,target,before,trial)
    valid=[]
    for rule,(l,t,r,b) in proposals:
        local=gain[t:b,l:r]
        if local.sum()>max(75,.18*np.abs(local).sum()):
            valid.append(rule)
    if len(valid)<len(proposals):
        css='\n'.join(valid)
        if not css:
            await page.evaluate("()=>document.head.lastElementChild.textContent=''")
            return ''
        trial=await render(css)
        gain=await asyncio.to_thread(_compare,target,before,trial)
    if gain.mean()<=0 or cv2.resize(gain,(18,12),interpolation=cv2.INTER_AREA).min()<-1.0:
        await page.evaluate("()=>document.head.lastElementChild.textContent=''")
        return ''
    return css
