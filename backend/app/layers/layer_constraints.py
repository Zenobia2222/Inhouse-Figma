"""Use the supplied DSL and a matching raster to test small, editable style corrections."""
import re
from app.layers.layer_scene import css_value

def broken_fills(scene):
    """Only interpolate absent alpha/stop values on a single, known two-stop fade."""
    for n,_ in scene.nodes:
        if n['type']!='LAYER' or n.get('children') or n.get('text'):
            continue
        styles=scene.styles.get(n.get('fill'),[])
        if not isinstance(styles,list) or len(styles)!=1:
            continue
        v=styles[0]
        if not isinstance(v,str) or 'NaN' not in v or not v.startswith(('linear-gradient(','radial-gradient(')):
            continue
        stops=re.findall(r'rgba\(\s*(\d+,\s*\d+,\s*\d+),\s*NaN\)\s+(NaN|0|100)%',v)
        if len(stops)!=2 or stops[0][0]!=stops[1][0] or stops[0][1]=='100' or stops[1][1]=='0':
            continue
        for alpha in (.25,.5,.75,1.):
            candidate=v.replace('NaN%', '0%', 1) if stops[0][1]=='NaN' else v
            candidate=candidate.replace('NaN%', '100%').replace('NaN)',str(alpha)+')',1).replace('NaN)','0)')
            if css_value(candidate):
                yield scene.plans[n['id']], 'background-image:'+candidate+';'

def control(scene,row):
    """If a label is centered in a small clipping control, move that control as one unit."""
    par=scene.plans.get(row['parent'])
    if not par or par['role'] not in ('FRAME','GROUP') or par.get('contains_image'):
        return
    x,y,w,h=row['rect']
    a,b,c,d=par['rect']
    if not (w<=c<=min(w*4.5,scene.width*.28) and h<=d<=h*2.2):
        return
    if abs(2*(x-a)+w-c)>max(6,c*.14) or abs(2*(y-b)+h-d)>max(6,d*.15):
        return
    children=[r for r in scene.spec if r['parent']==par['id']]
    if len(children)>5 or any((r.get('text') or r.get('contains_text')) and r!=row for r in children):
        return
    if not any(r['role']=='LAYER' and abs(r['rect'][2]-c)<1 and abs(r['rect'][3]-d)<1 for r in children):
        return
    return par

def reflow(row,found,font):
    """Match the line count and physical glyph size of a Chinese mixed-colour heading."""
    text=row['text']
    if len(found)!=2 or len(re.findall(r'[\u3400-\u9fff]',text))<len(text)*.52:
        return
    step=found[1][2]-found[0][2]
    heights=[f[4] for f in found]
    size=round(sum(heights)*.5)
    if not (.7*font<=size<=1.26*font and 1.05*size<=step<=2.2*size):
        return
    lines=[f[0].strip() for f in found]
    if not all(lines) or abs(found[0][1]-found[1][1])>size or len(lines[1])>len(lines[0]):
        return
    # Leave the original text, individual runs and explicit newlines intact.
    # Natural wrapping is constrained to the advance of the first row.
    prefix=re.split(r'[\u2028\n]',text)[0] if re.search(r'[\u2028\n]',text) else text[:len(lines[0])]
    width=round(sum(1 if ord(ch)>255 else .33 if ch.isspace() else .6 for ch in prefix)*size+size*.36)
    if abs(width-found[0][3])>2.2*size:
        return
    x,y,_,_=row['rect']
    dx=round(found[0][1]-x)
    dy=round(found[0][2]+(heights[0]-step)/2-y)
    return (f'translate:{dx}px {dy}px;width:{width}px;height:{step*2}px;'
            f'--line-size:{size}px;--line-step:{step}px;--line-kern:0px;'
            'white-space:pre-wrap;overflow-wrap:normal;')

def edge_lights(scene):
    """A large blurred path can encode both an affine transform and a node flip."""
    for n,_ in scene.nodes:
        r=scene.plans[n['id']]
        if r['role']!='PATH' or r['rect'][2]<scene.width*.18 or not (r.get('flipV') or r.get('flipH')):
            continue
        if not any('blur(' in str(v) for v in r.get('effects',[])):
            continue
        if not any('transform' in p for p in n.get('path',[])):
            continue
        yield r,'transform:none;'
        yield r,'transform:none;opacity:1;'
        yield r,'transform:none;mix-blend-mode:screen;opacity:1;'
