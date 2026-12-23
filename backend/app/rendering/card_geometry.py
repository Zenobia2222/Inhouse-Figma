"""Recover aligned groups of cards from long parallel boundaries and text anchors."""
import cv2
import numpy as np


def _peaks(diff, start, end):
    span = diff[:,start:end]
    if not span.size:
        return []
    vector = np.abs(span.mean(axis=1)).max(axis=1)
    support = (np.max(np.abs(span), axis=2)>3).mean(axis=1)
    ids = np.nonzero((vector[1:-1]>4.5) & (vector[1:-1]>=vector[:-2])
                     & (vector[1:-1]>vector[2:]) & (support[1:-1]>.52))[0]+1
    return (ids+1).tolist()


def _tone(region):
    return "#%02x%02x%02x" % tuple(np.median(region,axis=(0,1)).astype(int))


def cards(pixels, lines):
    height,width = pixels.shape[:2]
    if not lines or height*width > 5_000_000:
        return []
    candidates = []
    for i,(text,x,y,w,h,_) in enumerate(lines):
        if not 1.8 < w / max(h,1) < 18 or w<36:
            continue
        nearby = [t for t in lines if abs(t[2]-y)<1.6*h and .48<w/max(t[3],1)<1.95
                  and .6<h/max(t[4],1)<1.6 and abs(t[1]-x)<6*w]
        if len(nearby)>=3:
            candidates.append(i)
    if len(candidates)<3:
        return []
    img = cv2.GaussianBlur(pixels, (3,3), .7).astype(np.float32)
    dy = np.diff(img,axis=0)
    dx = np.diff(img,axis=1).transpose(1,0,2)
    possible = []
    for i in candidates:
        text,x,y,w,h,_ = lines[i]
        xx=_peaks(dx,max(0,y-h//3),min(height,y+h*4))
        yy=_peaks(dy,x,x+w)
        left=[z for z in xx if x-w*.8 < z < x-2]
        right=[z for z in xx if x+w+2 < z < x+w*2]
        top=[z for z in yy if y-2.7*h < z < y-3]
        bottom=[z for z in yy if y+1.5*h < z < y+10*h]
        if not (left and right and top and bottom):
            continue
        a,b,c=left[-1],top[-1],right[0]
        # A bottom border spans most of the row, unlike text and indicators.
        endings=[]
        for d in bottom:
            span=dy[d-1,a+5:c-5]
            if (np.max(np.abs(span),axis=1)>3).mean()>.75 and c-a<5*(d-b):
                endings.append(d)
        if not endings:
            continue
        d=endings[0]
        if not (1.04*w<c-a<2.9*w and 2*h<d-b<11*h and (d-b)*(c-a)<width*height*.15):
            continue
        possible.append((i,a,b,c,d))
    out=[]
    for i,a,b,c,d in possible:
        w,h=c-a,d-b
        row=[p for p in possible if abs(p[4]-d)<.15*h and abs(p[2]-b)<.35*h
             and .52<w/(p[3]-p[1])<1.9]
        if len(set(p[1] for p in row))<3 or any(p[0]!=i and p[1]<c-5 and p[3]>a+5 for p in row):
            continue
        # Boundary fragments at an occlusion can be mistaken for a side.
        # Infer only when one side agrees with a repeated row's spacing.
        typical = int(np.median([p[3]-p[1] for p in row]))
        positions = sorted(p[1] for p in row)
        step = int(np.median(np.diff(positions)))
        if w < .97*typical:
            if a+typical<=width and not any(a<r<a+typical-3 for r in positions):
                c=a+typical
        elif 1.13*typical < w <= 1.25*typical and a==positions[0] and abs(positions[1]-step+typical-c)<typical*.08:
            a=max(0,c-typical)
        w=c-a
        tones=[_tone(pixels[b+int(h*f)-2:b+int(h*f)+2, a+w//7:c-w//7]) for f in (.09,.50,.92)]
        out.append([lines[i][0],a,b,w,h,*tones])
    return sorted(out,key=lambda r:(r[2]//48,r[1]))


def missing_faces(ref, view, frames):
    """Use continuous boundaries of repeated panels to distinguish missing fills from flat artwork."""
    if len(frames) < 3 or ref.shape != view.shape:
        return []
    result = []
    for frame in frames:
        _, x, y, w, h, *_ = frame
        if min(w, h) < 40 or min(x, y) < 4 or x+w+4 >= ref.shape[1] or y+h+4 >= ref.shape[0]:
            continue

        def edges(im):
            a = im[y-4:y+h+5, x-4:x+w+5].astype(np.float32)
            return np.array([np.median(abs(edge)) for edge in (
                a[7, w//8:-w//8] - a[1, w//8:-w//8],
                a[-8, w//8:-w//8] - a[-2, w//8:-w//8],
                a[h//8:-h//8, 7] - a[h//8:-h//8, 1],
                a[h//8:-h//8, -8] - a[h//8:-h//8, -2],
            )])

        wanted, actual = edges(ref), edges(view)
        if np.count_nonzero((wanted >= 8) & (actual <= 3)) < 3:
            continue
        roi = np.s_[y+h//3:y+2*h//3, x+w//6:x+5*w//6]
        flat = view[roi].astype(np.float32)
        # A uniform missing region must differ from the design. Never paint over a picture.
        if np.max(np.percentile(flat, 85, axis=(0, 1)) - np.percentile(flat, 15, axis=(0, 1))) > 12:
            continue
        if np.median(abs(ref[roi].astype(np.float32) - flat)) > 7:
            result.append(frame)
    return result


_GEOMETRY = """targets=>{
 const normalized=t=>t.toLowerCase().replace(/[^a-z0-9\\u3400-\\u9fff]/g,'');
 const selector=el=>{
   let s='';
   while(el && el!==document.body){
      if(!el.parentElement)return '';
      s='>:nth-child('+(Array.prototype.indexOf.call(el.parentElement.children,el)+1)+')'+s;
      el=el.parentElement;
   }
   return 'body'+s;
 };
 const rules={};
 const nodes=[...document.querySelectorAll('body *')].filter(el=>el instanceof HTMLElement);
 if(nodes.length>1500)return rules;
 if(targets.missing){
   for(const [label,x,y,w,h,top,mid,bottom] of targets.missing){
     const found=nodes.filter(el=>{
       if(!el.matches('div,p,span,strong,b,label,small')||el.children.length||
          normalized(label).length<2||normalized(el.textContent)!==normalized(label))return false;
       const r=el.getBoundingClientRect(),cs=getComputedStyle(el);
       return r.width>0 && r.height>0 && r.width<=w*1.1 && r.height<h*.6 &&
         r.x+r.width/2>x && r.x+r.width/2<x+w && r.y+r.height/2>y && r.y+r.height/2<y+h &&
         cs.position==='absolute' && cs.transform==='none' && cs.overflow==='visible' &&
         cs.backgroundImage==='none' && cs.backgroundColor==='rgba(0, 0, 0, 0)' &&
         ['normal','none'].includes(getComputedStyle(el,'::before').content);
     });
     if(found.length!==1)continue;
     const el=found[0],r=el.getBoundingClientRect();
     const sx=r.width/el.offsetWidth,sy=r.height/el.offsetHeight;
     if(!(sx>.6 && sy>.6 && sx<1.6 && sy<1.6))continue;
     rules[selector(el)+'::before']={content:'""',position:'absolute','pointer-events':'none',
         'z-index':'-1',left:Math.round((x-r.left)/sx-el.clientLeft)+'px',top:Math.round((y-r.top)/sy-el.clientTop)+'px',
         width:Math.round(w/sx)+'px',height:Math.round(h/sy)+'px','border-radius':Math.round(.15*Math.min(w,h))+'px',
         background:'linear-gradient(180deg,'+top+','+mid+' 50%,'+bottom+')'};
   }
   return rules;
 }
 if(targets.layers){
   const samples=[];
   const isolated=el=>{
     for(let p=el.parentElement;p;p=p.parentElement){
       const style=getComputedStyle(p);
       if(style.opacity!=='1'||style.maskImage!=='none'||style.filter!=='none')return false;
     }
     return true;
   };
   const used=new Set();
   for(const [label,x,y,w,h] of targets.layers){
     const options=[];
     for(const el of nodes){
       if(!el.matches('img[data-pf-role="texture"]')||!el.naturalWidth||used.has(el)||!el.offsetParent)continue;
       const r=el.getBoundingClientRect(), cs=getComputedStyle(el);
       if(cs.position!=='absolute'||cs.transform!=='none'||cs.scale!=='none'||
          r.width<w*.72||r.width>w*1.42||r.height<h*.8||r.height>h*1.8||
          Math.abs(r.x+r.width/2-x-w/2)>w*.42||Math.abs(r.bottom-y-h)>h*.6)continue;
       const canvas=document.createElement('canvas');
       canvas.width=canvas.height=128;
       const ctx=canvas.getContext('2d');
       let data;
       try{
         ctx.drawImage(el,0,0,128,128);
         data=ctx.getImageData(0,0,128,128).data;
       }catch(e){continue}
       const rows=new Uint8Array(128),cols=new Uint8Array(128);
       for(let i=0;i<128*128;i++){
         if(data[i*4+3]>100){rows[i>>7]++;cols[i%128]++}
       }
       const a=cols.findIndex(n=>n>64),b=rows.findIndex(n=>n>64);
       const fw=cols.findLastIndex(n=>n>64)+1-a,fh=rows.findLastIndex(n=>n>64)+1-b;
       if(a<0||b<5||fw<78||fh<68||Math.abs((el.naturalWidth*fw*h)/(el.naturalHeight*fh*w)-1)>.14||
          rows.slice(b,b+fh).filter(n=>n>=fw*.84).length<fh*.84)continue;
       options.push({el,r,cs,a,b,fw,fh});
     }
     if(options.length!==1)continue;
     const {el,r,cs,a,b,fw,fh}=options[0],parent=el.offsetParent;
     if(!Number.isFinite(parseFloat(cs.left)+parseFloat(cs.top)))continue;
     const left=Math.round(parseFloat(cs.left)+x-a*w/fw-r.x);
     const top=Math.round(parseFloat(cs.top)+y-b*h/fh-r.y);
     rules[selector(el)]={left:left+'px',top:top+'px',width:Math.round(128*w/fw)+'px',
         height:Math.round(128*h/fh)+'px','object-fit':'fill','border-radius':'0'};
     const p=parent.getBoundingClientRect();
     if(parent!==document.body && p.width<=w*1.2 && p.height<=h*1.4 &&
        parent===el.parentElement && normalized(parent.textContent).includes(normalized(label)))
         rules[selector(parent)]={overflow:'visible'};
     if(targets.sample && samples.length<16 && cs.mixBlendMode==='normal' && cs.filter==='none' &&
        cs.maskImage==='none' && isolated(el)){
       const canvas=document.createElement('canvas');
       canvas.width=48;canvas.height=32;
       const ctx=canvas.getContext('2d');
       ctx.drawImage(el,a*el.naturalWidth/128,b*el.naturalHeight/128,
          fw*el.naturalWidth/128,fh*el.naturalHeight/128,0,0,48,32);
       const under=[];
       for(const node of nodes){
          if(node!==el && !node.matches('div,section,span,li,article,figure'))continue;
          const area=node.getBoundingClientRect();
          if(Math.abs(area.x-x)>w*.05||Math.abs(area.width-w)>w*.07||
             Math.abs(area.y-y)>h*.07||Math.abs(area.height-h)>h*.09)continue;
          const style=getComputedStyle(node);
          if(style.backgroundImage.includes('url(')||style.mixBlendMode!=='normal')continue;
          if(style.backgroundColor!=='rgba(0, 0, 0, 0)'||style.backgroundImage!=='none')
             under.push(selector(node));
       }
       samples.push({sel:selector(el),face:[x,y,w,h],under,opacity:+cs.opacity,
          pixels:Array.from(ctx.getImageData(0,0,48,32).data)});
     }
     used.add(el);
   }
   return targets.sample?{rules,samples}:rules;
 }
 if(targets.offsets){
   for(const el of nodes){
     const cs=getComputedStyle(el),parent=el.offsetParent;
     if(!parent||cs.position!=='absolute'||el.matches('img')||cs.transform!=='none')continue;
     const p=parent.getBoundingClientRect(),r=el.getBoundingClientRect();
     if((p.x<18&&p.y<18)||r.width>innerWidth*.7||r.height>innerHeight*.4)continue;
     const name=normalized(el.textContent);
     if(name.length<2||name.length>100)continue;
     const matching=targets.offsets.filter(([text,x,y,w,h])=>{
        const key=normalized(text);
        return key.length>=2 && name.includes(key)
          && x+w/2>=r.left-p.left-20 && x+w/2<=r.right-p.left+20
          && y+h/2>=r.top-p.top-20 && y+h/2<=r.bottom-p.top+20
          && (x+w/2<r.left-18||x+w/2>r.right+18||y+h/2<r.top-18||y+h/2>r.bottom+18);
     });
     if(!matching.length)continue;
     const props={};
     if(p.y>18&&r.y-p.y>=0&&r.y-p.y+r.height<=innerHeight+2)
       props.top=Math.round(parseFloat(cs.top)-p.y)+'px';
     if(p.x>18&&r.x-p.x>=0&&r.x-p.x+r.width<=innerWidth+2)
       props.left=Math.round(parseFloat(cs.left)-p.x)+'px';
     if(Object.keys(props).length)rules[selector(el)]=props;
   }
   return rules;
 }
 const used=new Set;
 for(const [label,x,y,w,h,top,mid,bottom] of targets.cards){
    let best=null,loss=1e8;
    for(const el of nodes){
       if(used.has(el)||el.matches('img,button,input,select,textarea,a,video,svg'))continue;
       const r=el.getBoundingClientRect();
       if(r.width<w*.6||r.width>w*1.45||r.height<h*.6||r.height>h*1.45)continue;
       const dx=r.x+r.width/2-x-w/2,dy=r.y+r.height/2-y-h/2;
       if(Math.abs(dx)>w*.62||Math.abs(dy)>h*.6)continue;
       const cs=getComputedStyle(el);
       if(cs.transform!=='none'||cs.position==='fixed'||cs.scale!=='none')continue;
       const cost=Math.abs(dx)+Math.abs(dy)+Math.abs(w-r.width)*.25+Math.abs(h-r.height)*.25+
              (normalized(el.textContent).includes(normalized(label))?0:w*.2);
       if(cost<loss){loss=cost;best=el}
    }
    if(!best||!best.offsetParent) continue;
    const cs=getComputedStyle(best),p=best.offsetParent.getBoundingClientRect();
    if(cs.position==='static'||cs.translate!=='none')continue;
    used.add(best);
    const props={position:'absolute',left:Math.round(x-p.x-best.offsetParent.clientLeft)+'px',
      top:Math.round(y-p.y-best.offsetParent.clientTop)+'px',width:w+'px',height:h+'px',margin:'0px',
      'box-sizing':'border-box'};
    if(best.tagName!=='IMG' && !best.querySelector('img') && !cs.backgroundImage.includes('url('))
       props.background='linear-gradient(180deg,'+top+','+mid+' 50%,'+bottom+')';
    rules[selector(best)]=props;
 }
 return Object.keys(rules).length>=3?rules:{};
}"""
