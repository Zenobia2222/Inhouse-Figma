import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from app.runners.base import AgentRunContext
from app.harness import build_generation_prompt
from app.schemas import SharedPlacementIn
from app.rendering.text_geometry import text_rules
from app.visual_rsi import PixelFidelityResult, RenderAuditResult, run_visual_critic


def test_ocr_center_correction_preserves_glyph_shape():
    node = dict(text="Label", plain=True, box=[50, 20, 80, 20], sel=".title", font=16, offset=[0,0])
    assert text_rules([node], [["Label", 60, 20, 70, 16, "#fff"]], 500, 300) == {
        ".title": {"translate":"5px -2px"}
    }


def test_two_effects_on_one_shared_file_survive_prompt(tmp_path):
    digest = "a"*64
    Image.new("RGB", (400, 400), "blue").save(tmp_path / "sample.png")
    elements = []
    for i, effect in enumerate(["fade bottom", "mirror horizontally"]):
        item = SharedPlacementIn(instance_id=str(i), element_id="e", element_kind="texture",
            bbox_rel=dict(x_pct=i*30,y_pct=0,w_pct=20,h_pct=25), effect_desc=effect)
        elements.append(dict(**item.model_dump(), source="shared", image_hash=digest,
            local_path="sample.png", export_asset_path="./assets/"+digest+".png"))
    ctx=AgentRunContext("r","p","u",tmp_path,"create",None,0,None,
        elements_manifest=dict(reference_image_path="sample.png",elements=elements),viewport_width=400,viewport_height=400)
    prompt = build_generation_prompt(ctx)
    placements = [line for line in prompt.splitlines() if line.startswith("- [贴图]")]
    assert len(placements) == 2
    assert all("./assets/" + digest + ".png" in line for line in placements)
    assert all(x in prompt for x in ("fade bottom","mirror horizontally"))


@pytest.mark.asyncio
@pytest.mark.parametrize("defect",["missing_layer","text_overlap","matte_edge"])
async def test_confirmed_composition_defect_blocks_pass(tmp_path,defect):
    f=tmp_path/"goal.png"
    Image.new("RGB",(320,320)).save(f)
    response=MagicMock(status_code=200)
    response.json.return_value={"content":[{"type":"text","text":json.dumps(
        dict(fidelity_score=98,converged=True,issues=[dict(defect=defect,severity="low",detail="visible")]))}]}
    with patch("app.visual_rsi._post_gateway_messages",new=AsyncMock(return_value=response)):
        c=await run_visual_critic(reference_png=f,rendered_png=f,audit=RenderAuditResult(visible_text_len=30),
            pixel=PixelFidelityResult(available=True,pixel_score=99),gateway_base_url="https://example.org",
            api_key="dummy",model_id="test")
    assert c.available and c.high_issue_count()==1 and not c.converged


def test_unrelated_flat_layer_is_not_moved():
    import base64
    import numpy as np
    import cv2
    from app.rendering.rendered_layers import proposals

    png = cv2.imencode(".png", np.zeros((96, 144), dtype=np.uint8))[1]
    sample = dict(box=[30, 20, 144, 96], sel="img", png=base64.b64encode(png).decode())
    assert proposals(np.zeros((360, 540), dtype=np.uint8), [sample]) == []


def test_mirrored_artwork_yields_trial_only_in_same_region():
    import base64
    import numpy as np
    import cv2
    from app.rendering.rendered_layers import proposals

    art = np.random.default_rng(44).integers(0, 255, (140, 210), dtype=np.uint8)
    ref = np.zeros((600, 800), dtype=np.uint8)
    ref[42:182, 85:295] = art[:, ::-1]
    encoded = base64.b64encode(cv2.imencode(".png", art)[1]).decode()
    s = dict(sel="img",box=[85,42,210,140],png=encoded,mask=False,screen=False)
    candidates = proposals(ref,[s])
    assert candidates and "scale(-" in candidates[0]["img"]["transform"]
    assert not proposals(ref,[dict(s,box=[450,350,210,140])])


@pytest.mark.asyncio
async def test_black_mat_with_shadow_offers_screen_without_shadow():
    import io
    import base64
    from playwright.async_api import async_playwright
    from app.rendering.layout_alignment import _MEASURE
    from app.visual_rsi import discover_chromium_executable

    buf = io.BytesIO()
    im = Image.new("RGB", (160, 160), "black")
    im.paste("white", (50, 50, 110, 110))
    im.save(buf, "PNG")
    src = base64.b64encode(buf.getvalue()).decode()
    async with async_playwright() as pw:
        b = await pw.chromium.launch(executable_path=discover_chromium_executable())
        p = await b.new_page()
        await p.set_content(f'<img data-pf-role="texture" style="filter:drop-shadow(0 0 7px blue)" src="data:image/png;base64,{src}">')
        props = [n["blend"] for n in await p.evaluate(_MEASURE) if "blend" in n]
        await b.close()
    assert props == [{"mix-blend-mode":"screen","filter":"none"}]


def test_region_retries_preserve_cascade_and_report_rejection_reason():
    from app.refinement_guard import _region_batches, _diagnosis
    rules = ["a{opacity:.5}", "b{color:red}", "a{color:blue}"]
    left, right = [[10, 20, 40, 10]], [[750, 20, 40, 10]]
    assert _region_batches(rules, [left, right, left], 900, 400) == [
        [rules[0], rules[2]], [rules[1]]]
    assert not _region_batches(rules, [left], 900, 400)
    assert not _region_batches(rules, [left, left, left], 900, 400)
    assert "无变化" in _diagnosis([], 0, 0, False)
    assert "局部变差" in _diagnosis([(0, 0, 30, 50)], -1, 1, True)


def test_child_selector_groups_can_be_trialled_independently():
    from app.refinement_guard import split_rules
    rules = ['body>:nth-child(1){opacity:.8}', 'main > div{color:red}']
    assert split_rules(''.join(rules)) == rules
    assert not split_rules('a{color:red}</style>')


def test_deduplicate_only_identical_css_renders(tmp_path):
    from app.run_manager import _same_css_render
    a, b = tmp_path / 'first.png', tmp_path / 'second.png'
    old = {'index.html':'<main/>', 'styles.css':'a{}'}
    new = dict(old, **{'styles.css':'b{}'})
    im = Image.new('RGB', (40, 30), 'white')
    im.save(a)
    im.save(b, compress_level=0)
    assert _same_css_render(old, new, a, b)
    assert not _same_css_render(old, {**new, 'index.html':'<section/>'}, a, b)
    im.putpixel((1, 1), (255, 255, 254))
    im.save(b)
    assert not _same_css_render(old, new, a, b)
    assert not _same_css_render(old, new, a, tmp_path / 'missing.png')

def test_zoom_strips_only_for_reviewed_round():
    from app.run_manager import review_strips
    strips = [{"rel_path": f".context/v0_zoom_r{n}.png"} for n in ("2_9", "1_1", "1_1", "1_2", "1_3", "11_1")]
    assert review_strips(".context/v0_render_r1.png", strips) == [
        ".context/v0_zoom_r1_1.png", ".context/v0_zoom_r1_2.png"]


def test_local_focus_protects_text_and_unchanged_images():
    import cv2
    import numpy as np
    from app.rendering.rendered_layers import focus_rules

    y, x = np.indices((240, 200))
    sharp = (70 + (x // 30 % 2) * 85 + (y // 4 % 2) * 65).astype(np.uint8)
    target = sharp.copy()
    target[135:] = cv2.GaussianBlur(sharp, (0, 0), 5)[135:]
    boxes = [[0, 0, 200, 240]]
    assert not focus_rules(sharp, sharp, [boxes, []])
    assert not focus_rules(target, sharp, [boxes, [[40, 130, 120, 230]]])
    assert not focus_rules(target, sharp, [])
    choice = focus_rules(target, sharp, [boxes, []])
    assert choice['body::after']['pointer-events'] == 'none'
    assert 'backdrop-filter' in choice['body::after']
