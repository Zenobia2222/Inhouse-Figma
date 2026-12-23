"""Compile a layer graph against a live DOM, then accept only measured improvements."""
from __future__ import annotations
import asyncio
import math
from dataclasses import replace
import re
import time
import cv2
import numpy as np
from app.layers.layer_graph import key,dist

MEASURE=r"""()=>{
 const out=[];
 const anchor=(el)=>{
    let p='',n=el;
    while(n&&n!==document.body&&n.parentElement){
       if(/^layer-[a-f0-9]{16}$/.test(n.id)&&n.hasAttribute('data-layer'))return '#'+n.id+p;
       p='>:nth-child('+([].indexOf.call(n.parentElement.children,n)+1)+')'+p;
       n=n.parentElement;
    }
    return n===document.body?'body'+p:'';
 };
 const box=r=>[r.left,r.top,r.width,r.height].map(x=>Math.round(x*10)/10);
 for (const e of [...document.querySelectorAll('body *')].slice(0,3600)){
    if(!(e instanceof HTMLElement)||e.matches('style,script,template,noscript'))continue;
    const ref=e.hasAttribute('data-pf-source')?'@T'+e.getAttribute('data-pf-source')+'@':'';
    const id=e.getAttribute('data-layer')||'';
    const asset=ref||(id&&e.style.backgroundImage.includes('url('));
    const label=asset?'':(e.innerText||'').trim();
    if(!asset&&(!label||label.length>600||e.children.length&&
        ![...e.children].every(c=>c.matches('span,b,strong,i,em,u,mark,small,br')&&
          ['static','relative'].includes(getComputedStyle(c).position))))continue;
    const s=getComputedStyle(e),r=e.getBoundingClientRect();
    if(s.display==='none'||s.visibility!=='visible'||r.width<2||r.height<2)continue;
    const sel=anchor(e);
    if(!sel||sel.length>260)continue;
    const parent=e.offsetParent||document.body;
    const p=parent.getBoundingClientRect();
    const tr=s.translate==='none'?[0,0]:s.translate.split(' ').map(Number.parseFloat);
    const plain=s.transform==='none'&&s.scale==='none'&&s.rotate==='none';
    let ancestor=e.parentElement,alpha=+s.opacity,matrix=false,clip=null,clipSel=null;
    while(ancestor&&ancestor!==document.body){
       const sc=getComputedStyle(ancestor);
       if(sc.transform!=='none'||sc.rotate!=='none'||sc.scale!=='none')matrix=true;
       if(!clip&&(sc.overflowX!=='visible'||sc.overflowY!=='visible')){clip=box(ancestor.getBoundingClientRect());if(!ancestor.matches("button,a,[role=button]")&&ancestor.children.length<=6)clipSel=anchor(ancestor);}
       alpha*=+sc.opacity;ancestor=ancestor.parentElement;
    }
    const item={id,ref,sel,box:box(r),alpha:Math.round(alpha*100)/100,clip,
       clipSel,parent:box(p),origin:[p.left+parent.clientLeft,p.top+parent.clientTop],
       blend:s.mixBlendMode,z:s.zIndex,filter:s.filter,mask:s.maskImage!=='none',
       fit:e.tagName==='IMG'?s.objectFit:s.backgroundSize,transform:s.transform,
       plain:plain&&!matrix,matrix,position:s.position,tx:tr[0]||0,ty:tr[1]||0};
    if(asset){
       item.image=true;
       item.canAssign=!matrix&&s.position==='absolute'&&
          (e.tagName==='IMG'||!e.children.length)&&!s.clipPath.startsWith('polygon');
    }else{
       const range=document.createRange();range.selectNodeContents(e);
       const rs=[...range.getClientRects()].filter(t=>t.width>1&&t.height>1);
       if(rs.length===0)continue;
       const inner=e.querySelector('span[style*="font-size"]')||e;
       const ink=getComputedStyle(inner);
       const lines=new Set(rs.map(r=>Math.round((r.top+r.bottom)/6))).size;
       Object.assign(item,{label,lines,ink:box(range.getBoundingClientRect()),
          font:parseFloat(ink.fontSize),line:parseFloat(ink.lineHeight)||parseFloat(ink.fontSize)*1.2,
          family:ink.fontFamily,weight:ink.fontWeight,
          flow:s.display!=='inline'&&s.position!=='fixed'&&(s.backgroundImage==='none'||s.backgroundClip==='text')&&
          s.backgroundColor==='rgba(0, 0, 0, 0)'&&!e.matches('button,a,input,textarea,[role=button]'),
          linear:!e.children.length||!!id||[...e.children].every(c=>c.tagName==='BR')});
    }
    out.push(item);
 }
 return out
}"""

def rule(item,props):
    sel=item['sel']
    if not re.fullmatch(r'(?:body|#layer-[a-f0-9]{16})(?:>:nth-child\(\d+\))*',sel):
        return ''
    return sel+'{'+''.join(k+':'+v+'!important;' for k,v in props.items())+'}\n'

def px(x):
    return f'{x:.2f}px'

def match(graph,items):
    unused=set(range(len(items)))
    for layer in graph.layers:
        if layer.kind not in ('IMAGE','TEXT'):continue
        if graph.origin=='mastergo':
            candidates=[k for k in unused if items[k]['id']==layer.uid]
        elif layer.kind=='IMAGE':
            candidates=[k for k in unused if items[k]['ref']==layer.source]
        else:
            candidates=[k for k in unused if key(items[k].get('label',''))==key(layer.text)]
        if not candidates:
            yield layer,None
            continue
        def distance(i):
            return dist(layer.ink or layer.box or items[i]['box'],items[i].get('ink',items[i]['box']))
        pick=min(candidates,key=lambda i:(distance(i),len(items[i]['sel']),i))
        unused.remove(pick)
        yield layer,items[pick]

def image_rules(layer,item):
    if not layer.box:return
    x,y,w,h=item['box']
    is_img=bool(item['ref'])
    # Restore actual colours instead of assuming every transparent source glows.
    if item['blend'] not in ('normal','pass-through'):
        yield 'blend',{'mix-blend-mode':'normal'}
    if layer.pose and (item['canAssign'] or (item['plain'] and item['ref'])):
        u,v,p,q=layer.pose['draw']
        angle=layer.pose['angle']
        if (max(abs(u-x),abs(v-y),abs(w-p),abs(h-q))>1.2 or abs(angle)>.6 or not item['plain']):
            ox,oy=item['origin']
            props={'left':px(u-ox),'top':px(v-oy),'width':px(p),'height':px(q),'max-width':'none',
                   'max-height':'none','translate':'none','scale':'none','rotate':'none',
                   'transform-origin':'center','transform':f'rotate({angle}deg)','margin':'0',
                   'object-fit' if is_img else 'background-size':'fill' if is_img else '100% 100%'}
            if not item['canAssign']:
                props={'translate':px(u-x+(p-w)/2+item['tx'])+' '+px(v-y+(q-h)/2+item['ty']),
                       'scale':f'{p/w:.5f} {q/h:.5f}','transform-origin':'center','object-fit':'fill'}
            yield 'registration',props
    if item['alpha']>=.35 and item['alpha']<.96:
        yield 'opacity',{'opacity':'1'}
    if item['filter']!='none':
        yield 'filter',{'filter':'none'}
    if not item['plain']:return
    if not layer.pose and layer.native and min(layer.native)>0 and abs(w*layer.native[1]/(h*layer.native[0])-1)>.035:
        for mode in ('contain','cover'):
            if item['fit']!=mode:
                yield 'fit-'+mode,{'object-fit' if is_img else 'background-size':mode}
    if not layer.pose and graph_offset(layer,item):
        a,b,c,d=layer.box
        props={'translate':px(item['tx']+a-x)+' '+px(item['ty']+b-y)}
        if abs(c-w)+abs(d-h)>2 and item['canAssign']:
            props.update(width=px(c),height=px(d))
        yield 'window',props

def graph_offset(layer,item):
    x,y,w,h=item['box']
    a,b,c,d=layer.box
    return abs(a-x)+abs(b-y)>3 and max(abs(c-w)/w,abs(d-h)/h)<.28 and math.hypot(a-x,b-y)<max(125,w,h)

def text_rules(layer,item):
    if not item.get('label') or not layer.ink or not item['flow'] or not item['plain'] or not item['linear']:return
    x,y,w,h=item['ink']
    a,b,c,d=layer.ink
    if not item['font'] or len(key(layer.text))<2 or w<4 or h<6:return
    if item['lines']!=1:return
    dx=a+c/2-x-w/2
    dy=b+d/2-y-h/2
    if abs(dx)>max(56,w*.32) or abs(dy)>max(45,d*2):return
    props={}
    if abs(dx)+abs(dy)>1.4:
        props['translate']=px(dx+item['tx'])+' '+px(dy+item['ty'])
        yield 'text-position',props.copy()
    if w>16 and .72<c/w<1.32 and abs(w-c)>2:
        # Keep editable text. Fit glyph advances through font size and tracking,
        # never rasterise or horizontally stretch characters.
        ratio=(c+1)/w
        step=max(-.075,min(.07,ratio-1))
        size=item['font']*(1+step)
        kern=(c+1-w*(1+step))/max(1,len(layer.text))
        kern=max(-size*.06,min(size*.07,kern))
        if item['id']:
            props.update({'--line-size':px(size),'--line-kern':px(kern)})
        else:
            props.update({'font-size':px(size),'letter-spacing':px(kern),'line-height':px(item['line'])})
        yield 'text-width',props

def paragraph_rules(graph,items):
    # A paragraph that flowed differently has no single-line OCR match.
    lines=[r for r in graph.layers if r.ink and r.kind=='TEXT']
    for item in items:
        if not item.get('flow') or not item['linear'] or item['lines']<2 or not item['plain']:continue
        s=key(item['label'])
        if len(s)<14:continue
        x,y,w,h=item['ink']
        nearby=sorted([r for r in lines if x-w*.45<r.ink[0]<x+w*.45 and
                       y-max(h,60)<r.ink[1]<y+2*h+70],key=lambda r:r.ink[1])
        group=[]; prefix=''
        for row in nearby:
            fragment=key(row.text)
            if len(fragment)>3 and s.startswith(prefix+fragment):
                prefix+=fragment
                group.append(row)
                if prefix==s:break
        if prefix!=s or not 2<=len(group)<=10:continue
        advance=np.diff([r.ink[1] for r in group])
        step=float(np.median(advance))
        if step<8 or np.max(abs(advance-step))>max(4,step*.28):continue
        size=round(item['font']*min(1.18,max(.74,math.sqrt(len(group)/item['lines']))),2)
        target_width=max(r.ink[2] for r in group)+size*.54
        if not .72*w<target_width<1.38*w:continue
        a,b,c,d=group[0].ink
        dx=a-x
        dy=b-y-(step-d)/2
        if abs(dx)>50 or abs(dy)>max(75,h*.55):continue
        yield group[0],item,'paragraph',{'width':px(target_width),'font-size':px(size),
            'line-height':px(step),'translate':px(dx+item['tx'])+' '+px(dy+item['ty'])}

def accept(base,trial,ref):
    if base.shape!=trial.shape or ref.shape!=base.shape:return False
    change=cv2.cvtColor(cv2.absdiff(base,trial),cv2.COLOR_RGB2GRAY)
    x,y,w,h=cv2.boundingRect(change)
    if w*h<8:return False
    roi=np.s_[y:y+h,x:x+w]
    old=cv2.absdiff(base[roi],ref[roi])
    new=cv2.absdiff(trial[roi],ref[roi])
    gain=(old.astype(np.float32)-new).mean(axis=2)
    positive=float(np.maximum(gain,0).sum())
    negative=float(np.maximum(-gain,0).sum())
    if positive-negative<115 or negative>.72*positive:return False
    grid=cv2.resize(gain,(min(12,w),min(10,h)),interpolation=cv2.INTER_AREA)
    return bool(grid.min()>=-max(4.,.35*grid.max()))

def errors(pairs):
    return [dict(id=r.uid,box=t.get('ink',t['box']),opacity=t['alpha'],blend=t['blend'],
                 z=t['z'],parent=t['parent'],filter=t['filter'][:128],fit=t['fit'],clip=t['clip'],mask=t['mask'],transform=t['transform'],
                 family=(t.get('family') or '')[:110],font=t.get('font')) if t else dict(id=r.uid,unmatched=True)
            for r,t in pairs]

async def capture(page,graph):
    rows=await page.evaluate(MEASURE)
    return errors(match(graph,rows))

def feedback(graph,measurements):
    by_id={x.uid:x for x in graph.layers}
    rows=[]
    for m in measurements or []:
        layer=by_id.get(m['id'])
        if not layer:continue
        if layer.kind=='IMAGE':
            rows.append(m)
        elif layer.ink and m.get('box') and dist(layer.ink,m['box'])>4:
            rows.append({k:m[k] for k in ('id','box','font','family')})
    if not rows:return ''
    import json
    return '\n上一候选在浏览器中的实测结果。box 是渲染外框，文本为 Range，parent 是定位父框。unmatched 仅表示未自动关联。先核对原稿、裁切和变换，再决定是否修改。'+json.dumps(rows[:50],ensure_ascii=False,separators=(',',':'))

async def compile_graph(page,graph,reference,snapshot,seconds=7.,limit=42):
    start=time.monotonic()
    items=await page.evaluate(MEASURE)
    pairs=list(match(graph,items))
    sheet=await page.evaluate_handle("()=>document.head.appendChild(document.createElement('style'))")
    async def display(css):
        await sheet.evaluate('(style,v)=>style.textContent=v',css)
        data=await snapshot()
        return cv2.cvtColor(cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_COLOR),cv2.COLOR_BGR2RGB)
    info={'before':errors(pairs),'probes':[]}
    graph.events.append(info)
    css=''
    try:
        base=await display('')
        candidates=[]
        for layer,item in pairs:
            if not item:continue
            for kind,patch in (image_rules(layer,item) if layer.kind=='IMAGE' else text_rules(layer,item)):
                candidates.append((layer,item,kind,patch))
            if layer.kind=='IMAGE' and not layer.pose and item.get('canAssign') and item['plain']:
                for draw in layer.alternatives:
                    hypothesis=replace(layer,pose={'draw':draw,'angle':0})
                    for operation,props in image_rules(hypothesis,item):
                        if operation=='registration':
                            candidates.append((hypothesis,item,'contour',props))
            if layer.kind=='IMAGE' and layer.pose and item.get('clipSel'):
                x,y,w,h=layer.pose['draw']
                a,b,c,d=item['clip']
                if x<a-2 or y<b-2 or x+w>a+c+2 or y+h>b+d+2:
                    candidates.append((layer,dict(item,sel=item['clipSel']),'parent-clip',{'overflow':'visible'}))
        candidates.extend(paragraph_rules(graph,items))
        order=['registration','contour','blend','parent-clip','window','paragraph','fit-contain','fit-cover','filter','opacity','text-width','text-position']
        candidates.sort(key=lambda p:(order.index(p[2]),-p[1]['box'][2]*p[1]['box'][3]))
        locked=set()
        for layer,item,kind,patch in candidates[:limit]:
            if time.monotonic()-start>seconds:break
            if layer.uid in locked and kind in ('window','fit-contain','fit-cover','text-position','text-width'):continue
            change=rule(item,patch)
            if not change:continue
            trial=await display(css+change)
            ok=await asyncio.to_thread(accept,base,trial,reference)
            record=dict(id=layer.uid,operation=kind)
            if kind=='contour':
                # A misplaced layer moving off-canvas or behind a sibling can
                # improve the old region without explaining its new location.
                x,y,w,h=record['draw']=layer.pose['draw']
                roi=np.s_[max(0,round(y)):round(y+h),max(0,round(x)):round(x+w)]
                ok=ok and base[roi].size>0 and accept(base[roi],trial[roi],reference[roi])
            info['probes'].append(dict(record,adopted=bool(ok)))
            if ok:
                base=trial
                css+=change
                if kind in ('registration','contour','text-width','paragraph'):locked.add(layer.uid)
        await sheet.evaluate('(s,c)=>s.textContent=c',css)
        info['after']=errors(match(graph,await page.evaluate(MEASURE)))
        info['elapsed_ms']=round((time.monotonic()-start)*1000)
        return css
    finally:
        await sheet.evaluate('s=>s.remove()')
        await sheet.dispose()
