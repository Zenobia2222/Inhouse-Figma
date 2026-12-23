"""Use measured lines to reflow matching editable MasterGo type without replacing its text."""
import re
import unicodedata
from collections import defaultdict
from PIL import Image
from app.layers.layer_scene import color_key, num
from app.layers.layer_constraints import reflow as measured_reflow, control
from app.rendering.text_geometry import read_lines


def key(text):
    return re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',text)).casefold()


def locate_lines(rows, lines):
    groups=defaultdict(list)
    for line in sorted(lines,key=lambda t:(t[2],t[1])):
        if not key(line[0]):
            continue
        groups[key(line[0])].append([line])
        for prior in lines:
            if not 0<line[2]-prior[2]<2.6*prior[4] or abs(line[1]-prior[1])>prior[4]*.8:
                continue
            groups[key(prior[0])+key(line[0])].append([prior,line])
    for row in rows:
        if row['role']!='TEXT' or len(key(row.get('text','')))<2:
            continue
        x,y,w,h=row['rect']
        if w<40 or h<22:
            continue
        options=groups[key(row['text'])]
        if len(options)!=1:
            continue
        found=options[0]
        if abs(found[0][1]-x)>max(w*.3,55) or abs(found[0][2]-y)>max(h*2,105):
            continue
        yield row,found


def text_proposals(scene,ref):
    with Image.open(ref) as im:
        lines=read_lines(im)
    raw={n['id']:n for n,_ in scene.nodes}
    proposals=[]
    for row,found in locate_lines(scene.spec,lines):
        x,y,w,h=row['rect']
        ink_width=max(t[3] for t in found)
        ink_h=max(t[4] for t in found)
        n=raw[row['id']]
        if len(found)>1 and n.get('textMode')=='single-line':
            width=round(ink_width+ink_h*.60)
            height=round((found[1][2]-found[0][2])*2)
            reflow=f'width:{width}px;height:{height}px;white-space:normal;overflow-wrap:normal;'
        else:
            width,height=w,h
            reflow=''
        cx=found[0][1]
        if n.get('textAlign')=='center':
            cx-=(width-ink_width)/2
        elif n.get('textAlign')=='right':
            cx-=width-ink_width
        dy=round((found[0][2]+found[-1][2]+found[-1][4]-height)/2-y)
        dx=round(cx-x)
        css=f'translate:{dx}px {dy}px;'+reflow
        parent=control(scene,row)
        if parent:
            dx=round(found[0][1]+ink_width/2-x-w/2)
            if abs(dx)+abs(dy)>1 and abs(dx)<parent['rect'][2]*.5 and abs(dy)<parent['rect'][3]*1.3:
                proposals.append((parent,f'translate:{dx}px {dy}px;'))
            continue
        if row['parent'] and len(found)==1:
            a,b,c,d=scene.plans[row['parent']]['rect']
            if (x>=a and y>=b and x+w<=a+c+1 and y+h<=b+d+1 and
                    (x+dx<a-2 or x+dx+w>a+c+2 or y+dy<b-2 or y+dy+h>b+d+2)):
                continue
        if len(key(row.get('text','')))<3 or w<70:
            continue
        if n.get('text') and n.get('textAlign','left')=='left':
            font=scene.styles.get(n['text'][0].get('font'),{})
            measured=measured_reflow(row,found,num(font.get('size'),16))
            if measured:
                css=measured
        # Only repair placeholder black in a mixed run if the measured ink is chromatic.
        colors=[scene.styles.get(c.get('color'),[]) for c in n.get('textColor',[])]
        if len(colors)>1:
            color=found[0][5]
            channels=[int(color[i:i+2],16) for i in (1,3,5)]
            if max(channels)-min(channels)>62:
                for v in colors:
                    if v and v[0] in ('#000','#000000'):
                        css+=color_key(v[0])+':'+color+';'
                        break
        if abs(dx)+abs(dy)>1 or reflow or '--run-' in css or '--line-size' in css:
            proposals.append((row,css))
    return sorted(proposals,key=lambda pair:-pair[0]['rect'][2]*pair[0]['rect'][3])[:10]
