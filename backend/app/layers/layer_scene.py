"""Compile the MasterGo DSL to editable, network-free DOM. No remote markup is executed."""
from __future__ import annotations
import base64
import hashlib
import io
import math
import re
from html import escape
from PIL import Image

def num(value, default=0, maximum=32768):
    try:
        x=float(value)
        return round(x,3) if math.isfinite(x) and abs(x)<=maximum else default
    except (TypeError,ValueError):
        return default

def walk(nodes, depth=0):
    if depth>40:
        raise ValueError("图层嵌套过深")
    for node in nodes:
        yield node,depth
        yield from walk(node.get('children',[]),depth+1)

def css_value(v):
    if not isinstance(v,str) or len(v)>2400 or re.search(r'\b(?:NaN|Infinity)\b',v,re.I) or not re.fullmatch(r'[-a-zA-Z0-9, #.()%+]+',v):
        return ''
    if any(t not in ('linear-gradient','radial-gradient','conic-gradient','rgb','rgba','blur','drop-shadow','brightness','contrast') for t in re.findall(r'([A-Za-z-]+)\s*\(',v)):
        return ''
    return v

def gradient_fallback(raw):
    """Infer a radial falloff only where the DSL lost both alphas of one color."""
    if not isinstance(raw,str) or len(raw)>512 or 'NaN' not in raw:
        return ''
    m=re.fullmatch(r'radial-gradient\(([^,()]+),\s*rgba\((\d+,\s*\d+,\s*\d+),\s*NaN\)\s*NaN%,\s*rgba\(\2,\s*NaN\)\s*100%\)',raw)
    if not m:
        return ''
    return css_value(f'radial-gradient({m[1]}, rgba({m[2]}, 0.5) 0%, rgba({m[2]}, 0) 100%)')


def path_reflection(matrix,layout,w,h):
    # Translation is already removed by the path bounding-box normalization.
    if not isinstance(matrix,str) or not matrix.startswith('matrix(') or not matrix.endswith(')'):
        return ''
    if any(layout.get(k) for k in ('flipH','flipV','rotateX','rotateY','rotate')):
        return ''
    try:
        a,b,c,d,_,_=map(float,re.split(r'[,\s]+',matrix[7:-1].strip()))
    except ValueError:
        return ''
    if not (abs(b)<1e-6 and abs(c)<1e-6 and abs(abs(a)-1)<1e-6 and abs(abs(d)-1)<1e-6):
        return ''
    return f'translate({w if a<0 else 0} {h if d<0 else 0}) scale({round(a)} {round(d)}) '


def bitmap_style(paint,layout):
    mode=str(paint.get('scaleMode') or '').upper()
    axes=layout.get('constraint') or {}
    scaled=all(axes.get(axis)=='SCALE' for axis in ('horizontal','vertical'))
    size={'FIT':'contain','FILL':'cover','CROP':'cover','STRETCH':'100% 100%'}.get(mode)
    if not size:
        size='100% 100%' if scaled else 'cover'
    f=paint.get('filters') or {}
    values=[]
    if isinstance(f,dict):
        for k,prop in [('contrast','contrast'),('saturation','saturate'),('hue','hue-rotate')]:
            x=num(f.get(k),None,10)
            if x is None:
                continue
            if k=='hue':
                values.append(f'{prop}({x*180:g}deg)')
            elif x>=0:
                values.append(f'{prop}({x:g})')
    return size,values


def path_shadow(value):
    # The parent's shadow follows the clipped child's alpha, not its box.
    length=r'(-?[\d.]+px)'
    m=re.fullmatch(r'\s*'+length+r'\s+'+length+r'\s+'+length+
                   r'\s+0(?:px)?\s+(#[0-9a-fA-F]{3,8}|rgba?\([0-9., %]+\))\s*',value)
    return 'drop-shadow('+' '.join(m.groups())+')' if m else ''


def png_asset(raw):
    with Image.open(io.BytesIO(raw)) as im:
        if im.format not in ('PNG','JPEG','WEBP') or im.width*im.height>22_000_000:
            raise ValueError('不支持的图片或尺寸')
        im.load()
        if im.format=='PNG':
            return raw
        buf=io.BytesIO()
        im.convert('RGBA').save(buf,'PNG')
        return buf.getvalue()

def content(t):
    # The DSL encodes numbered-list markers in the supplementary private-use area.
    return re.sub('[\U000f0010-\U000ffff0]',lambda m: str((ord(m[0])-0xf0010)//256+1)+'. '
                  if ord(m[0])%256==16 else m[0],t)

def color_key(value):
    return '--run-'+hashlib.sha256(value.encode()).hexdigest()[:8]

def rich_runs(text,start,colors,styles):
    """Return editable text runs using the DSL character offsets, independent of font runs."""
    breaks={0,len(text)}
    spans=[]
    for c in colors:
        a=max(0,int(c.get('start',0))-start)
        z=min(len(text),int(c.get('end',0))-start)
        values=styles.get(c.get('color'),[])
        if a>=z or not isinstance(values,list) or not values:
            continue
        fg=css_value(values[0])
        if not fg or not fg.startswith(('#','rgb')):
            continue
        breaks.update((a,z))
        spans.append((a,z,fg))
    parts=[]
    offsets=sorted(breaks)
    for a,z in zip(offsets,offsets[1:]):
        fg=next((v for u,w,v in spans if u<=a<w),None)
        data=escape(content(text[a:z].replace(chr(8232),chr(10))))
        if fg:
            data=f'<span style="color:var({color_key(fg)},{fg})">{data}</span>'
        parts.append(data)
    return ''.join(parts)


def style_map(data):
    return {k:v.get('value',[]) for k,v in data['styles'].items()}

def needed(data):
    styles=style_map(data)
    refs={}
    for n,_ in walk(data['nodes']):
        for primitive in [n,*n.get('path',[])]:
            key=primitive.get('fill')
            for index,v in enumerate(styles.get(key,[])):
                if isinstance(v,dict) and v.get('url'):
                    refs[(key,index)]=v['url']
    return refs

def safe_id(a):
    return 'layer-'+hashlib.sha256(a['id'].encode()).hexdigest()[:16]

class Scene:
    def __init__(self, data, assets):
        self.data=data
        self.nodes=list(walk(data['nodes']))
        if len(data['nodes'])!=1 or not 1<=len(self.nodes)<=1800:
            raise ValueError('请选择单一画板，最多 1800 个节点')
        self.styles=style_map(data)
        self.root=data['nodes'][0]
        self.width,self.height=[round(self.root['layoutStyle'][v]) for v in ('width','height')]
        if min(self.width,self.height)<64 or max(self.width,self.height)>8192 or self.width*self.height>24_000_000:
            raise ValueError('画板尺寸超出限制')
        self.files={}
        self.images={}
        self.dimensions={}
        for key,value in assets.items():
            b=png_asset(value)
            file='assets/'+hashlib.sha256(b).hexdigest()+'.png'
            self.files[file]=b
            self.images[key]=file
            self.dimensions[key]=Image.open(io.BytesIO(b)).size
        self.rects={}
        self.vectors=[]
        self.spec=[]
        self.shared_css=''
        self._index(self.root,0,0,'')
        self.plans={r['id']:r for r in self.spec}
        if len(self.plans)!=len(self.spec):
            raise ValueError('图层 ID 重复')

    def _index(self,n,x,y,parent):
        l=n['layoutStyle']
        if parent:
            x+=num(l.get('relativeX'))
            y+=num(l.get('relativeY'))
        w,h=num(l.get('width')),num(l.get('height'))
        key=n.get('fill')
        # A compound vector may carry its bitmap paint on a path, not the container.
        paints=[key]+[path.get('fill') for path in n.get('path',[])]
        key=next((v for v in paints if any(k[0]==v for k in self.images)),key)
        imgs=[(i,self.dimensions[k]) for k in self.images if k[0]==key for i in [k[1]]]
        row={'id':n['id'],'parent':parent,'role':n['type'],'name':n.get('name','')[:80],
            'rect':[round(t,2) for t in (x,y,w,h)]}
        if imgs:
            row.update(image=imgs,fill=key,blend=n.get('blendMode','normal'))
            raw=self.styles[key][imgs[0][0]]
            row['image_size'],row['image_filters']=bitmap_style(raw,l)
            row['inferred_size']=not raw.get('scaleMode')
            row['source_filters']=raw.get('filters',{})
        for paint_key in paints:
            for val in self.styles.get(paint_key,[]):
                if isinstance(val,str) and 'NaN' in val:
                    row['invalid_paint']='estimated_radial_falloff' if gradient_fallback(val) else 'unresolved'
        for k in ('opacity','mask','effect'):
            if k in n:
                row[k]=n[k]
        for k in ('rotate','rotateX','rotateY','flipV','flipH'):
            if k in l:
                row[k]=l[k]
        if 'text' in n:
            row['text']=content(''.join(t['text'] for t in n['text']))
        if 'effect' in n:
            row['effects']=self.styles.get(n['effect'],[])
        self.spec.append(row)
        for i,p in enumerate(n.get('path',[])):
            path=p.get('data','')
            if path and len(path)<200000 and re.fullmatch('[0-9MmLlHhVvCcSsQqTtAaZzEe.,+ -]+',path):
                self.vectors.append((safe_id(n)+'p'+str(i),path))
        for a in n.get('children',[]):
            self._index(a,x,y,n['id'])

    def paint(self,key):
        layers=[]
        for index,v in enumerate(self.styles.get(key,[])):
            if (key,index) in self.images:
                layers.append('url('+self.images[key,index]+')')
            elif gradient_fallback(v):
                layers.append(gradient_fallback(v))
            elif css_value(v):
                if v.startswith(('#','rgb')):
                    v=f'linear-gradient({v},{v})'
                layers.append(v)
        return ','.join(dict.fromkeys(layers))

    def render(self,patches=None,inline=False):
        extra=patches or {}
        valid=dict(self.vectors)
        def node(n,root=False):
            l=n['layoutStyle']
            sid=safe_id(n)
            key=n.get('fill')
            is_text=n['type']=='TEXT'
            w,h=[max(0 if n.get('path') else 1,num(l.get(k))) for k in ('width','height')]
            x,y=[num(l.get(k)) if not root else 0 for k in ('relativeX','relativeY')]
            p=f'position:absolute;left:{x}px;top:{y}px;width:{w}px;height:{h}px;'
            if root:
                p+='overflow:hidden;isolation:isolate;'
            row=self.plans[n['id']]
            if row['parent'] and n['type']=='LAYER':
                box=self.plans[row['parent']]['rect']
                if abs(w-box[2])<.1 and abs(h-box[3])<.1 and abs(x)+abs(y)<.1:
                    p+='width:100%;height:100%;'
            r=num(l.get('rotate'))
            flipx=-1 if bool(l.get('flipH')) != (abs(num(l.get('rotateY')))==180) else 1
            flipy=-1 if bool(l.get('flipV')) != (abs(num(l.get('rotateX')))==180) else 1
            if r or flipx<0 or flipy<0:
                # Apply each local reflection before the in-plane rotation.
                p+=f'transform:rotate({r}deg) scale({flipx},{flipy});'
            p+=f"opacity:{num(n.get('opacity'),1,1)};"
            mode=n.get('blendMode')
            if mode in ('plus-lighter','screen','lighten','darken','multiply','soft-light','overlay','color-dodge','hard-light','difference'):
                p+='mix-blend-mode:'+mode+';'
            radius=css_value(n.get('borderRadius'))
            if 'ELLIPSE' in n['type']:
                radius='50%'
            if radius:
                p+='border-radius:'+radius+';'
            masked=next((a for a in n.get('children',[]) if a.get('mask')=='outline'),None)
            if masked and abs(num(masked['layoutStyle'].get('width'))-w)<2 and abs(num(masked['layoutStyle'].get('height'))-h)<2:
                p+='overflow:hidden;border-radius:'+(css_value(masked.get('borderRadius')) or '0')+';'
            # Some exports flatten frame clipping into a same-size surface.
            for a in n.get('children',[]):
                al=a['layoutStyle']
                ar=css_value(a.get('borderRadius'))
                if ar and abs(num(al.get('width'))-w)<1 and abs(num(al.get('height'))-h)<1 and (
                        a.get('fill') or any(c.get('fill') and any((c.get('fill'),i) in self.images for i in range(4))
                            for c in n.get('children',[]))):
                    p+='overflow:hidden;border-radius:'+ar+';'
                    break
            bg=self.paint(key)
            filters=[]
            size='cover'
            if bg:
                if 'image' in row and key==row['fill']:
                    size=row['image_size']
                    filters.extend(row['image_filters'])
                p+=f'background-image:{bg};background-size:{size};background-position:50% 50%;background-repeat:no-repeat;'
            if n.get('strokeWidth') and n.get('strokeColor'):
                c=next((v for v in self.styles.get(n['strokeColor'],[]) if css_value(v)),None)
                if c:
                    color=re.search(r'#[0-9a-fA-F]{6,8}|rgba?\([^)]*\)',c)
                    if color:
                        p+=f"outline:{num(n['strokeWidth'])}px solid {color[0]};outline-offset:-{num(n['strokeWidth'])}px;"
            path_effect=''
            for eff in self.styles.get(n.get('effect'),[]):
                prop,_,value=eff.rstrip(';').partition(':')
                if prop in ('filter','backdrop-filter','box-shadow') and css_value(value):
                    # Applying a vector stroke's backdrop filter to its rectangular
                    # wrapper blurs sibling content inside hollow paths. Clip the
                    # filter to the actual vector just like its paint.
                    if prop=='filter':
                        filters.append(value.strip())
                        continue
                    if n.get('path') and prop=='box-shadow' and path_shadow(value):
                        filters.append(path_shadow(value))
                        continue
                    if n.get('path') and prop in ('backdrop-filter','box-shadow'):
                        path_effect+=prop+':'+value+';'
                        continue
                    if is_text and prop=='box-shadow':
                        continue
                    p+=prop+':'+value+';'
            if filters:
                p+='filter:'+' '.join(filters)+';'
            inner=''
            if is_text:
                align=n.get('textAlign','left')
                align=align if align in ('left','center','right') else 'left'
                p+=f'display:flex;align-items:center;justify-content:{{}};text-align:{align};'.replace('{}',{'left':'flex-start','right':'flex-end','center':'center'}[align])
                p+='white-space:'+('pre' if n.get('textMode')=='single-line' else 'pre-wrap')+';'
                if bg:
                    p+='background-clip:text;color:transparent;'
                else:
                    p+='color:white;'
                inner+='<span>'
                offset=0
                for item in n.get('text',[]):
                    font=self.styles.get(item.get('font'),{})
                    size=num(font.get('size'),16,512)
                    weight=num(font.get('weight'),400,1000)
                    line=num(font.get('lineHeight'),size*1.35,1600)
                    spacing=css_value(font.get('letterSpacing')) or 'normal'
                    family=str(font.get('family') or '')
                    family="'"+family+"'" if re.fullmatch(r"[\w .-]{1,100}",family) else 'sans-serif'
                    fs=f"font-family:{family},Arial,'Microsoft YaHei',sans-serif;font-size:var(--line-size,{size}px);font-weight:{weight};line-height:var(--line-step,{line}px);letter-spacing:var(--line-kern,{spacing})"
                    inner+=f'<span style="{fs}">'+rich_runs(item['text'],offset,n.get('textColor',[]),self.styles)+'</span>'
                    offset+=len(item['text'])
                inner+='</span>'
            for i,path in enumerate(n.get('path',[])):
                pid=sid+'p'+str(i)
                if pid not in valid:
                    continue
                paint=self.paint(path.get('fill'))
                if not paint:
                    continue
                left,top,vw,vh=self.rects.get(pid,(0,0,w,h))
                # The DSL path may be expressed in the parent or local coordinate space.
                # Align through its measured bounding box, independently of the artboard origin.
                scale=min(1,w/max(vw,1),h/max(vh,1)) if min(w,h)>2 else 1
                transform=path_reflection(path.get('transform'),l,vw*scale,vh*scale)+f'scale({scale}) translate({-left} {-top})'
                inner+=f'<svg width="0" height="0" style="position:absolute"><defs><clipPath id="{pid}"><path transform="{transform}" d="{valid[pid]}" fill-rule="evenodd" clip-rule="evenodd"/></clipPath></defs></svg>'
                # Zero-width/height DSL dividers describe a centre line. The stroke
                # still has non-zero ink and must extend evenly on either side.
                ox=-vw/2 if not w else 0
                oy=-vh/2 if not h else 0
                inner+=f'<i style="position:absolute;left:{ox}px;top:{oy}px;width:{max(w,scale*vw)}px;height:{max(h,scale*vh)}px;background-image:{paint};background-size:cover;background-position:center;background-repeat:no-repeat;clip-path:url(#{pid});transform:var(--source-paint-rotation,none);{path_effect}"></i>'
            inner+=''.join(node(a) for a in n.get('children',[]))
            # A paint primitive has a rectangular DOM box even where its path is transparent.
            # Only bound controls opt back into hit-testing in the offline runtime.
            if root or (n['type']=='PATH' and not n.get('children')):
                p+='pointer-events:none;'
            p+=extra.get(n['id'],'')
            return f'<div id="{sid}" data-layer="{escape(n["id"],quote=True)}" style="{p}">{inner}</div>'
        markup='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+escape(self.root.get('name',''))+'</title><style>*{box-sizing:border-box}body{margin:0;font-family:Arial,"Microsoft YaHei",sans-serif}</style><body>'+node(self.root,True)+'</body></html>'
        if self.shared_css:
            markup=markup.replace('</style>',self.shared_css+'</style>',1)
        if inline:
            for k,v in self.files.items():
                markup=markup.replace('url('+k+')','url(data:image/png;base64,'+base64.b64encode(v).decode()+')')
        return markup
