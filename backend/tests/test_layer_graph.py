"""Synthetic layer contract tests, independent of the evaluation pages."""
import base64
import io
import json
from types import SimpleNamespace as NS
import numpy as np
from PIL import Image
import pytest
from app.layers.layer_graph import (Graph,Layer,design_graph,png_graph,project,mark_images,
                             model_context,save_trace)
from app.layers.layer_compiler import accept,compile_graph,capture,feedback,match

def test_similarity_including_crop_and_rotated_draw():
    src=np.array([[x,y] for x in (30,100,185) for y in (60,110,160)],np.float32)
    angle=-.16
    mat=np.array([[np.cos(angle),-np.sin(angle)],[np.sin(angle),np.cos(angle)]])
    dst=((src-100)@mat.T+[120,72]).astype('float32')
    pose=project(src,dst,(200,200),[20,0,200,170],320,220)
    assert pose['draw']==pytest.approx([20,-28,200,200],abs=.02)
    assert pose['angle']==pytest.approx(np.degrees(angle),abs=.02)
    assert project(src,dst+500,(200,200),[20,0,200,170],320,220) is None
    assert project(src[:4],dst[:4],(200,200),[20,0,200,170],320,220) is None

def test_distinct_instances_and_identity(tmp_path):
    path='./assets/'+'a'*64+'.png'
    aliases={path:'@T1@'}
    Image.new('RGB',(16,18)).save(tmp_path/'item.png')
    ctx=NS(viewport_width=300,viewport_height=200,elements_manifest={'elements':[
        dict(export_asset_path=path,local_path='item.png',instance_id=i,source='shared',
             bbox_rel=dict(x_pct=i*10,y_pct=15,w_pct=7,h_pct=10)) for i in (1,2)]})
    graph=png_graph(ctx,aliases,NS(_resolve_rel=lambda k:tmp_path/k),None,[])
    a,b=graph.records()
    assert a['id']!=b['id'] and a['src']==b['src']=='@T1@'
    assert a['box']==[30,30,21,20] and b['box'][0]==60
    assert b['native']==[16,18] and model_context(graph).count('@T1@')==2
    doc=mark_images(f'<img data-pf-source="7" src="{path}"><img src="unknown" data-pf-source=1>',aliases)
    assert doc.count('data-pf-source')==1 and 'data-pf-source="1"' in doc
    (tmp_path/'.context').mkdir()
    save_trace(tmp_path,'r-123',graph,'private-field')
    assert 'private-field' not in next((tmp_path/'.context').glob('graph*')).read_text(encoding='utf8')

def test_all_design_text_and_parent_offsets():
    spec=[dict(id='p',role='FRAME',rect=[12,23,500,500],parent='')]
    spec+=[dict(id=f'node-{n}',parent='p',role='TEXT',text=f'line {n}',rect=[14,30+n,23,15],opacity=.6) for n in range(190)]
    g=design_graph(NS(spec=spec,width=520,height=540,nodes=[(r,None) for r in spec],styles={}))
    assert len(g.records())==191 and 'line 189' in model_context(g)
    assert g.records()[-1]['local']==[2,196,23,15] and g.records()[-1]['style']['opacity']==.6
    g.add_ink([('line 189',14,220,23,14,'#fff')])
    assert g.layers[-1].ink==[14,220,23,14]
    g.layers.append(g.layers[1])
    with pytest.raises(ValueError):g.records()

def test_local_harm_rejected_and_repeated_labels_matched_by_distance():
    g=Graph(300,300,'png')
    g.add_ink([('Next',2,2,40,20,'#fff'),('Next',200,60,40,20,'#fff')])
    items=[dict(label='Next',sel='body',box=r.ink) for r in reversed(g.layers)]
    assert [m['box'] for r,m in match(g,items)]==[r.ink for r in g.layers]
    old=np.zeros((40,40,3),np.uint8)
    ref=old.copy()
    ref[:20]=255
    assert accept(old,ref,ref)
    assert not accept(old,255-old,ref)
    assert not accept(old,old,ref)

@pytest.mark.asyncio
async def test_same_browser_repair_and_rollback_in_both_routes():
    from playwright.async_api import async_playwright
    from app.visual_rsi import discover_chromium_executable
    buf=io.BytesIO()
    Image.new('RGB',(30,30),'#226644').save(buf,'PNG')
    src='data:image/png;base64,'+base64.b64encode(buf.getvalue()).decode()
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(executable_path=discover_chromium_executable(),args=['--disable-gpu'])
        try:
            page=await browser.new_page(viewport={'width':128,'height':100},java_script_enabled=False)
            await page.route('**/*',lambda r:r.abort())
            async def snapshot():return await page.screenshot()
            for origin in ['mastergo','png']:
                g=Graph(128,100,origin,[Layer('x','IMAGE',[16,12,30,30],source='@T2@',native=[30,30])])
                style='position:absolute;left:16px;top:12px;width:30px;height:30px;mix-blend-mode:screen;'
                tag=(f'<img style="{style}" src="{src}" data-pf-source="2">' if origin=='png' else
                     f'<div id="layer-1234567812345678" data-layer="x" style="{style}background-image:url({src})"></div>')
                doc='<body style="margin:0;background:white"><main style="background:white;isolation:isolate;height:100px">'+tag+'</main></body>'
                await page.set_content(doc.replace('mode:screen','mode:normal'))
                ref=np.array(Image.open(io.BytesIO(await snapshot())).convert('RGB'))
                await page.set_content(doc)
                before=await snapshot()
                css=await compile_graph(page,g,ref,snapshot)
                assert 'mix-blend-mode:normal' in css
                assert await snapshot()==before
                assert g.events[-1]['after'][0]['blend']=='normal'
                measured=await capture(page,g)
                assert measured[0]['blend']=='screen' and 'screen' in feedback(g,measured)
                assert not await compile_graph(page,g,np.full_like(ref,255),snapshot)
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_design_critique_and_browser_feedback_are_independent(monkeypatch):
    from app.layers import layer_review
    graph=Graph(50,50,'mastergo',[Layer('a','IMAGE',[0,0,12,12],source='@abc')])
    graph.measured=[dict(id='a',box=[1,2,11,11],blend='normal')]
    scene=NS(graph=graph)
    sends=[]
    class Client:
        def __init__(self,**kw):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def post(self,url,headers,json):
            sends.append(json['messages'][0]['content'][-1]['text'])
            return NS(raise_for_status=lambda:None,json=lambda:dict(content=[dict(text='{"changes":[]}')]))
    monkeypatch.setattr(layer_review.httpx,'AsyncClient',Client)
    buf=io.BytesIO()
    Image.new('RGB',(50,50),'#cccccc').save(buf,'PNG')
    for review in (None,{'issues':['retry-feedback']}):
        await layer_review.propose(scene,('https://localhost','dummy','example','anthropic'),
                                   buf.getvalue(),None,feedback=review)
    assert all('normal' in prompt for prompt in sends)
    assert 'retry-feedback' not in sends[0] and 'retry-feedback' in sends[1]


def test_low_keypoint_anchor_and_photograph_colour():
    import time
    from app.layers.layer_registration import recover
    from app.layers.layer_compiler import image_rules
    rng=np.random.default_rng(29)
    pic=rng.integers(0,255,(36,36),dtype=np.uint8)
    image=np.stack([pic,pic,pic,np.full_like(pic,255)],axis=2)
    frame=np.full((210,300),255,np.uint8)
    frame[116:152,51:87]=pic
    pose=recover(frame,image,[51,45,36,36],time.monotonic()+2)
    assert pose and pose['draw']==[51,116,36,36]
    image[:,:,3]=0
    assert recover(frame,image,[51,45,36,36],time.monotonic()+2) is None
    item=dict(box=[0,0,36,36],ref='img',blend='normal',alpha=1,filter='none',plain=True)
    assert not list(image_rules(Layer('x','IMAGE',[0,0,36,36]),item))

def test_section_label_with_populated_wrapper():
    from app.runners.static_batch import _parse
    def parse(body):
        return _parse('<html><style>div{color:red}</style><body>'+body+'</body></html>',{},False,None)[0]
    assert '<!--' not in parse('<!-- footer --><div class="site-footer">Hi</div>')
    assert '<!--' in parse('<!-- Header --><div class="unrelated">Hi</div>')
    assert '<!--' in parse('<!-- footer --><div id="footer"></div>')


@pytest.mark.parametrize('vertical',[False,True])
def test_isolated_transparent_contour_no_text_or_peers(vertical):
    import cv2,time
    from app.layers.layer_registration import contour_fit
    mask=np.zeros((75,120,4),np.uint8)
    cv2.ellipse(mask,(58,34),(49,28),0,0,360,(240,240,240,255),-1)
    if vertical:mask=np.ascontiguousarray(mask.transpose(1,0,2))
    h,w=mask.shape[:2]
    ref=np.zeros((260,280),np.uint8)
    ref[52:52+h,77:77+w]=mask[:,:,3]
    options=contour_fit(ref,mask,[64,40,w*1.35,h*1.28],time.monotonic()+4)
    assert any(np.max(np.abs(np.array(r)-[77,52,w,h]))<6 for r in options)
    assert not contour_fit(np.zeros_like(ref),mask,[64,40,w,h],time.monotonic()+4)


def test_render_budget_shortfall_is_explicit_and_shared_source_opens_once():
    g=Graph(260,270,'png',[Layer(str(i),'IMAGE',[x,60,48,48],source='sample',native=[48,48])
                             for i,x in enumerate([8,110,190])])
    buf=io.BytesIO()
    Image.new('RGBA',(48,48),'#008080').save(buf,'PNG')
    calls=[]
    def load():
        calls.append(1)
        return io.BytesIO(buf.getvalue())
    frame=np.zeros((270,260,3),np.uint8)
    g.register(frame,{'sample':load},seconds=0)
    assert g.export()['incomplete']==['0','1','2']
    g.register(frame,{'sample':load})
    assert calls==[1] and not g.incomplete
