import copy
import cv2
import numpy as np
from PIL import Image
import pytest
from playwright.async_api import async_playwright
from app.matching.layered_assets import _align_ordered_repeats
from app.layers.layer_scene import Scene
from app.matching.source_match import correct_bindings
from app.rendering.surface_fit import TARGETS, _panel, _icon
from app.rendering.anchor_fit import ANCHORS
from app.visual_rsi import discover_chromium_executable


def test_row_consensus_and_ambiguous_row():
    items = [dict(rect=dict(x=55+99*i,y=103,w=90,h=68),
                  matched_element_id='x',element_kind='texture') for i in range(3)]
    ranking = [(None,[(3 if i<2 else 9,'k',[70+120*i,150,105,72],.8,6),
                      (14,'other',[],.5,4)]) for i in range(3)]
    original=copy.deepcopy(items)
    assets={'k':{'id':'x'}}
    _align_ordered_repeats(items,assets,ranking[:2])
    assert items==original
    _align_ordered_repeats(items,assets,ranking)
    assert [s['rect']['x'] for s in items]==[70,190,310]
    items=copy.deepcopy(original)
    items[1]['rect']['y']=180
    frozen=copy.deepcopy(items)
    _align_ordered_repeats(items,assets,ranking)
    assert items==frozen


def test_weak_flip_cannot_preempt_full_match(monkeypatch,tmp_path):
    from app.matching import source_match as sm
    ref=np.zeros((560,640,3),np.uint8)
    f=tmp_path/'img.png'
    Image.new('RGB',(160,130)).save(f)
    monkeypatch.setattr(sm,'get_nas_element_image_variant_path',lambda *_:f)
    monkeypatch.setattr(sm,'_features',lambda _:None)
    poses=iter([(10,np.array([[.75,0.,80.],[0.,.75,85.]]),True),
                (34,np.array([[1.,0.,60.],[0.,1.,70.]]),False)])
    monkeypatch.setattr(sm,'_fit',lambda *_:next(poses))
    called=[]
    def pose(items,el,*args):
        if items[0]['matched_element_id']==el['id']:
            called.append(el['id'])
            items[0]['effect_desc']='多点配准'
    monkeypatch.setattr(sm,'_registered_pose',pose)
    catalog=[dict(id=k,name=k,image_hash=k*64,element_kind='texture') for k in 'ab']
    items=[dict(rect=dict(x=70,y=70,w=124,h=115),matched_element_id='a',element_kind='texture')]
    correct_bindings(ref,items,catalog)
    assert called==['b']
    assert items[0]['rect']==dict(x=60,y=70,w=160,h=130)


def test_vector_backdrop_respects_hollow_cutout():
    styles={'white':{'value':['#fff']},'blur':{'value':['backdrop-filter: blur(9px);']}}
    path={'id':'a','type':'PATH','layoutStyle':{'width':60,'height':60},'effect':'blur',
          'path':[{'data':'M0 0H60V60H0Z M2 2H58V58H2Z','fill':'white'}]}
    frame={'id':'b','type':'FRAME','layoutStyle':{'width':640,'height':480},'children':[path]}
    html=Scene({'styles':styles,'nodes':[frame]},{}).render()
    assert html.count('backdrop-filter')==1
    assert 'backdrop-filter' in html.split('<i style="')[1].split('">')[0]


def test_icon_vector_and_noop_for_empty_panel():
    target=np.full((270,420,3),12,np.uint8)
    el=dict(x=76,y=50,w=60,h=60,sel='button')
    assert not _icon(target,el)
    cv2.circle(target,(106,80),29,(85,85,85),-1)
    cv2.line(target,(93,80),(119,80),(244,244,244),5)
    cv2.line(target,(106,67),(106,93),(244,244,244),5)
    css=_icon(target,el)
    assert css and 'clip-path:path(' in css and 'url(' not in css
    assert not list(_panel(target,dict(x=10,y=120,w=320,h=117,sel='section')))


@pytest.mark.asyncio
async def test_coordinate_anchor_and_control_exclusions():
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(executable_path=discover_chromium_executable())
        try:
            page=await browser.new_page(viewport={'width':800,'height':940},java_script_enabled=False)
            await page.set_content("""<style>*{position:absolute;margin:0;font:18px/22px Arial}
            button{width:42px;height:42px}</style><body>
            <section style="top:240px;width:780px;height:580px">
            <div style="top:420px;left:100px;width:450px;height:150px">
            <span style="top:20px">Private booking</span>
            <span style="top:70px">Available flights</span></div></section>
            <button>Pay</button><button><svg></svg></button><button><i></i></button>""")
            lines=[['Private booking',100,444,132,14],['Available flights',100,494,130,14]]
            rules=await page.evaluate(ANCHORS,lines)
            assert list(rules.values())==[{'top':'180px'}]
            assert not await page.evaluate(ANCHORS,lines+lines)
            assert not await page.evaluate(ANCHORS,lines[:1])
            eligible=await page.evaluate(TARGETS)
            assert len(eligible)==1 and eligible[0]['kind']=='icon'
        finally:
            await browser.close()

def test_partial_requires_distinct_source_and_preserves_window(tmp_path,monkeypatch):
    from app.matching import sparse_binding as sb
    p=tmp_path/'sparse.png'
    Image.new('RGBA',(150,150),(10,20,175,42)).save(p)
    monkeypatch.setattr(sb,'get_nas_element_image_variant_path',lambda *_:p)
    monkeypatch.setattr(sb,'locate',lambda *_:[(.6,-50,-80,400,390)])
    ref=np.zeros((700,700,3),np.uint8)
    item={'rect':dict(x=40,y=65,w=145,h=90),'element_kind':'texture'}
    raw=copy.deepcopy(item)
    assets=[dict(id=k,image_hash=k*64,element_kind='texture') for k in 'ab']
    sb.partial_bindings(ref,[item],assets)
    assert item==raw
    sb.partial_bindings(ref,[item],assets[:1])
    assert item['matched_element_id']=='a' and item['rect']==raw['rect']
    assert 'left:-50px' in item['effect_desc']
    sb.partial_bindings(ref,[item],assets[1:])
    assert item['matched_element_id']=='a'


@pytest.mark.asyncio
async def test_blending_transparent_scope_not_text():
    import io,base64
    from app.rendering.layout_alignment import _MEASURE
    arr=np.zeros((120,120,3),np.uint8)
    arr[30:90,40:80,:]=255
    buf=io.BytesIO()
    Image.fromarray(arr).save(buf,'PNG')
    src='data:image/png;base64,'+base64.b64encode(buf.getvalue()).decode()
    image=f'<img data-pf-role="texture" style="mix-blend-mode:screen" src="{src}">'
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(executable_path=discover_chromium_executable())
        try:
            page=await browser.new_page(java_script_enabled=False)
            await page.set_content('<style>div{position:relative;z-index:1}</style><div>'+image+'</div><div>'+image+'Keep text</div>')
            nodes=await page.evaluate(_MEASURE)
            assert [n['sel'] for n in nodes if n.get('groupBlend')]==['body>:nth-child(1)']
        finally:
            await browser.close()
