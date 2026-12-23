import time
from types import SimpleNamespace
import numpy as np
import pytest
from PIL import Image
from playwright.async_api import async_playwright
from app.visual_rsi import discover_chromium_executable, VisualCritiqueResult
from app.matching.layered_assets import repeated_faces
from app.layers.layer_scene import rich_runs, color_key, css_value
from app.layers.layer_constraints import broken_fills, control, reflow
from app.rendering.anchor_fit import ANCHORS
from app.rendering.tone_fit import estimate, improved
from app.interaction.verify_effects import verify_effects

def test_faint_endpoints_require_two_independent_interiors_and_regular_spacing():
    def ranked(x,loss):
        face=[x,50,110,66]
        return face,[(loss,'faint',face,.79,5.),(14,'alt',face,.6,7.)]
    votes=[ranked(x,q) for x,q in zip((250,370,490,610),(7,2,3,7))]
    anchors=[([x,50,110,66],'bright',[],None) for x in (10,130)]
    assert len(list(repeated_faces(votes,anchors)))==4
    assert not list(repeated_faces(votes,anchors[:1]))
    assert not list(repeated_faces(votes[:2]+votes[3:],anchors))
    assert not list(repeated_faces([votes[0],votes[1],ranked(451,2),votes[-1]],anchors))

def test_mixed_fills_preserve_distinct_character_ranges_across_font_runs():
    styles={'base':['#FFFFFF'],'accent':['#fe5432']}
    spans=[dict(start=a,end=b,color=c) for a,b,c in [(0,2,'base'),(2,5,'accent'),(5,7,'base')]]
    for start,text,part in ((0,'abcdefg','cde'),(1,'bcdef','cde'),(3,'def','de')):
        assert f"var({color_key('#fe5432')},#fe5432)"+'">'+part+'</span>' in rich_runs(text,start,spans,styles)

def test_damaged_gradient_has_bounded_candidates_and_does_not_import_markup():
    broken='radial-gradient(50% 30% at 50% 5%, rgba(255, 50, 49, NaN) NaN%, rgba(255, 50, 49, NaN) 100%)'
    n=dict(type='LAYER',fill='p',id='1')
    scene=SimpleNamespace(nodes=[(n,0)],styles={'p':[broken]},plans={'1':n})
    assert not css_value(broken)
    options=list(broken_fills(scene))
    assert len(options)==4 and all('NaN' not in c and '100%' in c for _,c in options)
    for value in (broken+';url(https://example.invalid)',broken.replace('NaN','1')):
        scene.styles['p']=[value]
        assert not list(broken_fills(scene))

def test_color_fit_uses_flat_areas_and_rejects_regression():
    original=np.full((135,280,3),44,np.uint8)
    target=original.copy()
    y=np.linspace(1.,0.,135)
    target[:,:,2]+=np.round(47*y[:,None]).astype(np.uint8)
    assert 'gradient(' in estimate(original,target)
    assert not estimate(original,original)
    assert improved(original,target,target,(0,0,280,135))
    assert not improved(target,original,target,(0,0,280,135))
    noise=np.random.default_rng(28).integers(0,255,size=original.shape,dtype=np.uint8)
    assert not estimate(original,noise)

def test_centered_controls_move_together_and_not_whole_panels():
    row=dict(id='label',parent='action',text='提交',role='TEXT',rect=[46,36,48,28])
    par=dict(id='action',parent='',role='FRAME',rect=[0,25,140,50])
    face=dict(id='bg',parent='action',role='LAYER',rect=par['rect'])
    scene=SimpleNamespace(plans={'action':par},spec=[par,face,row],width=900)
    assert control(scene,row)==par
    scene.spec.append(dict(row,id='second'))
    assert control(scene,row) is None
    assert '--line-step:42px;' in reflow(dict(text='设计方案可行，马上实施。',rect=[0,0,400,42]),
        [['设计方案可行，',20,42,160,24],['马上实施。',21,84,125,24]],30)

@pytest.mark.asyncio
async def test_retry_only_for_missing_fields_within_budget(monkeypatch):
    from app import run_manager as runs
    seen=[]
    async def mock(**kwargs):
        seen.append(kwargs)
        return (VisualCritiqueResult(available=False,error='Visual critic JSON 缺少核心评分字段',latency_ms=77)
                if len(seen)==1 else VisualCritiqueResult(latency_ms=52,overall_score=48.0))
    monkeypatch.setattr(runs,'run_visual_critic',mock)
    choice=await runs._bounded_review(time.monotonic()+72,rendered_png='same')
    assert len(seen)==2 and seen[0]==seen[1] and choice.available and choice.latency_ms==129
    await runs._bounded_review(time.monotonic()+72)
    assert len(seen)==3
    seen.clear()
    choice=await runs._bounded_review(time.monotonic()+19)
    assert len(seen)==1 and not choice.available

@pytest.mark.asyncio
async def test_browser_restores_dom_and_calibration_corrects_scope(tmp_path):
    from app.rendering.css_calibrator import run_css_micro_calibration
    html="""<!doctype html><html><head><style>
    body{margin:0;background:#154861}a{position:absolute;left:54px;top:76px;color:white}
    .note{width:244px;height:112px;background:white}
    section{position:absolute;top:240px}</style></head><body>
    <nav><a class="note">View</a></nav><section class="note"><p>Story</p></section></body></html>"""
    path=tmp_path/'goal.png'
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=discover_chromium_executable())
        page=await browser.new_page(viewport=dict(width=480,height=360),java_script_enabled=False)
        await page.set_content(html.replace('<a class="note">','<a>'))
        await page.screenshot(path=path)
        with Image.open(path) as f:
            goal=np.array(f.convert('RGB'))
        await page.set_content(html)
        before=await page.content()
        css,detail=await verify_effects(page,goal,page.screenshot)
        assert css and detail[0]['kept'] and 'scope'==detail[0]['kind']
        assert await page.content()==before
        assert await verify_effects(page,goal,page.screenshot,max_frames=1)==('',[])
        await browser.close()
    result=await run_css_micro_calibration(inlined_html=html,ref_png=path,worst_zones=[],
        viewport_w=480,viewport_h=360,max_evals=8,max_seconds=15)
    assert result.applied and 'background:transparent' in result.css_block,result
    assert result.eval_count<=8

@pytest.mark.asyncio
async def test_mixed_heading_and_four_han_chars_vote_on_group_offset():
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=discover_chromium_executable())
        page=await browser.new_page(viewport=dict(width=960,height=700))
        await page.set_content("""<style>body{margin:0}section,article{position:absolute}
        section{left:38px;top:160px;width:800px;height:500px}
        article{left:300px;top:200px;width:400px;font:24px/40px Arial}</style>
        <section><article><div>可否<em>重新</em>开始</div><div>确认提交！</div></article></section>""")
        lines=[['可否重新开始',300,208,144,24],['确认提交',300,248,105,24]]
        rules=await page.evaluate(ANCHORS,lines)
        assert list(rules.values())==[{'left':'262px','top':'40px'}]
        assert not await page.evaluate(ANCHORS,lines[:1])
        await browser.close()
