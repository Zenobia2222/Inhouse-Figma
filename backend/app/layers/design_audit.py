"""Check rendered DOM against source DSL without a raster reference or a second renderer."""
import hashlib
import json
import math

from app.layers.layer_scene import content, num

MEASURE = """()=>Array.from(document.querySelectorAll('[data-layer]'),e=>{
 const s=getComputedStyle(e),r=e.getBoundingClientRect(),m=new DOMMatrix(s.transform==='none'?undefined:s.transform);
 const runs=Array.from(e.querySelectorAll(':scope > span > span'),t=>{
   const v=getComputedStyle(t);
   return [v.fontFamily,parseFloat(v.fontSize),v.fontWeight,parseFloat(v.lineHeight)];
 });
 return {id:e.dataset.layer,parent:e.parentElement?.dataset.layer||null,
   local:[s.left,s.top,s.width,s.height].map(parseFloat),box:[r.left,r.top,r.width,r.height],
   matrix:[m.a,m.b,m.c,m.d],opacity:Number(s.opacity),blend:s.mixBlendMode,
   overflow:s.overflow,mask:s.maskImage!=='none'||s.clipPath!=='none',
   imageSize:s.backgroundSize,gradient:s.backgroundImage.includes('gradient('),
   images:(s.backgroundImage.match(/url\\(/g)||[]).length,
   filter:s.filter,backdrop:s.backdropFilter,shadow:s.boxShadow,
   pathImages:Array.from(e.querySelectorAll(':scope > i'),t=>getComputedStyle(t).backgroundImage).filter(v=>v.includes('url(')).length,
   paths:e.querySelectorAll(':scope > i').length,
   text:runs.length?e.textContent:'',runs};
})"""


def inspect_source(scene, measurements):
    by_id={x['id']:x for x in measurements}
    issues=[]
    warnings=[]
    checked=[]
    def issue(n,k,expected,got):
        issues.append(dict(id=n['id'],field=k,expected=expected,actual=got))
    def visit(n,parent=None):
        ident=n['id']
        checked.append(ident)
        m=by_id.get(ident)
        if m is None:
            issue(n,'node',ident,None)
        else:
            if m['parent']!=parent:
                issue(n,'parent',parent,m['parent'])
            l=n['layoutStyle']
            expected=[num(l.get(key)) for key in ('relativeX','relativeY','width','height')]
            if not parent:
                expected[:2]=[0,0]
            if max(abs(a-b) for a,b in zip(expected,m['local']))>.51:
                issue(n,'local_xywh',expected,m['local'])
            alpha=num(n.get('opacity'),1,1)
            if abs(alpha-m['opacity'])>.001:
                issue(n,'opacity',alpha,m['opacity'])
            mode=n.get('blendMode','normal')
            if mode not in ('pass-through','PASS_THROUGH',m['blend']):
                issue(n,'blendMode',mode,m['blend'])
            angle=math.radians(num(l.get('rotate')))
            sx=-1 if bool(l.get('flipH')) != (abs(num(l.get('rotateY')))==180) else 1
            sy=-1 if bool(l.get('flipV')) != (abs(num(l.get('rotateX')))==180) else 1
            c,s=math.cos(angle),math.sin(angle)
            matrix=[c*sx,s*sx,-s*sy,c*sy]
            if any(abs(a-b)>.001 for a,b in zip(matrix,m['matrix'])):
                issue(n,'rotation_or_flip',matrix,m['matrix'])
            if 'text' in n:
                value=content(''.join(run['text'] for run in n['text']))
                if value!=m['text']:
                    issue(n,'text',value,m['text'])
                if len(n['text'])!=len(m['runs']):
                    issue(n,'text_runs',len(n['text']),len(m['runs']))
                for run,shown in zip(n['text'],m['runs']):
                    font=scene.styles.get(run.get('font'),{})
                    if 'size' in font and abs(num(font['size'])-shown[1])>.1:
                        issue(n,'font_size',font['size'],shown[1])
                    if font.get('family') and font['family'] not in shown[0]:
                        issue(n,'font_family',font['family'],shown[0])
            source=scene.plans[ident]
            if source.get('invalid_paint'):
                warnings.append(dict(id=ident,field='invalid_paint',source=source['invalid_paint']))
                if source['invalid_paint']=='estimated_radial_falloff' and not m.get('gradient'):
                    issue(n,'missing_gradient',True,False)
            if 'image' in source and source.get('fill')==n.get('fill'):
                if source.get('inferred_size'):
                    warnings.append(dict(id=ident,field='image_fit',source=source['image_size']))
                if source.get('source_filters'):
                    for rule in source.get('image_filters',[]):
                        if rule.split('(')[0]+'(' not in m['filter']:
                            issue(n,'image_filter',rule,m['filter'])
                    warnings.append(dict(id=ident,field='image_adjustments',source=source['source_filters']))
            if sx!=sy and abs(s)>.001:
                warnings.append(dict(id=ident,field='transform_order',source='local rotation then axis reflection'))
            for effect in scene.styles.get(n.get('effect'),[]):
                key=effect.split(':')[0].strip()
                prop={'filter':'filter','backdrop-filter':'backdrop','box-shadow':'shadow'}.get(key)
                if not prop or m[prop]=='none':
                    warnings.append(dict(id=ident,field='effect',source=effect[:140]))
            if n.get('mask'):
                warnings.append(dict(id=ident,field='mask',source=n['mask']))
            images=sum(1 for key,index in scene.images if key==n.get('fill'))
            if images!=m['images']:
                issue(n,'image_count',images,m['images'])
            bitmap_paths=sum(any(key==p.get('fill') for key,index in scene.images) for p in n.get('path',[]))
            if bitmap_paths!=m.get('pathImages',0):
                issue(n,'path_images',bitmap_paths,m.get('pathImages',0))
            paths=sum(bool(p.get('fill')) for p in n.get('path',[]))
            if paths!=m['paths']:
                issue(n,'filled_paths',paths,m['paths'])
        for child in n.get('children',[]):
            visit(child,ident)
    visit(scene.root)
    if [m['id'] for m in measurements]!=checked:
        issue(scene.root,'document_order',len(checked),len(measurements))
    return dict(source='MasterGo DSL',layer=scene.root['id'],
                digest=hashlib.sha256(json.dumps(scene.data,sort_keys=True).encode()).hexdigest(),
                source_count=len(checked),rendered_count=len(measurements),
                mismatches=issues,manual_checks=warnings,measured=measurements,
                note='核对父级内坐标、变换矩阵、节点顺序及文字等。未测量最终字体字形、遮挡、混合结果和像素保真度。')
