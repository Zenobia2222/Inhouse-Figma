import numpy as np
import pytest
from PIL import Image
from app.rendering import text_geometry
from app.rendering.card_geometry import cards
from app.rendering.layout_alignment import align_layout
from app.visual_rsi import render_html_to_png_and_metrics


def test_local_ink_and_unreliable_labels():
    a = np.zeros((200, 400, 3), dtype=np.uint8)
    a[44:62, 62:86] = (210, 170, 80)
    a[44:62, 89:110] = (210, 170, 80)
    quad = [[55, 38], [115, 38], [115, 68], [55, 68]]
    lines = text_geometry.measure(a, [(quad, "Test", .96), (quad, "bad", .60)])
    assert lines == [["Test", 62, 44, 48, 18, "#d2aa50"]]


def test_ocr_failure_preserves_generation(monkeypatch):
    def missing():
        raise ImportError("unavailable")
    monkeypatch.setattr(text_geometry, "_engine", missing)
    assert text_geometry.read_lines(Image.new("RGB", (570, 320))) == []


def test_closest_repeated_label_and_distance_bound():
    a = dict(text="Total", box=[33,31,90,23], sel=".a")
    b = dict(text="Total", box=[240,33,90,23], sel=".b")
    labels = [["Total", 248,35,90,23,"#ffffff"], ["Total",30,29,90,23,"#aaaaaa"]]
    rules = text_geometry.text_rules([a,b], labels, 500, 310)
    assert rules == {".a":{"translate":"-3px -2px"}, ".b":{"translate":"8px 2px"}}
    assert not text_geometry.text_rules([a],labels[:1],500,310)


def test_panel_group_independent_of_screen_and_caption():
    a = np.zeros((460, 840, 3),dtype=np.uint8)
    lines = []
    for x,w,title in [(55,176,"North"), (249,201,"Central"), (468,178,"East"), (664,152,"West")]:
        a[153:261,x:x+w] = (75,150,225)
        lines.append([title,x+20,171,109,16,"#ffffff"])
    out = cards(a, lines)
    assert len(out) == 4
    assert abs(out[1][3]-201)<3
    assert out[1][-1] == "#4b96e1"
    assert not cards(np.zeros_like(a),lines)
    assert not cards(a,lines[:2])


@pytest.mark.asyncio
async def test_global_offset_on_visible_child_inside_parent(tmp_path):
    target = tmp_path / "booking.png"
    doc = """<!doctype html><body style="margin:0">
        <section style="position:absolute;left:55px;top:130px;width:550px;height:330px;background:#f1f5f8">
        <div style="position:absolute;left:55px;top:56px">
          <button style="width:180px;height:60px;background:#754434;color:white">Reserve</button>
        </div></section></body>"""
    opts = dict(viewport_w=720,viewport_h=510)
    assert (await render_html_to_png_and_metrics(doc,target,**opts)).available
    broken=doc.replace("left:55px;top:56px","left:110px;top:186px")
    lines=[["Reserve",180,204,46,16,"#ffffff"]]
    css = await align_layout(broken,target,720,510,lines)
    assert "top:56px" in css and "left:55px" in css
    assert not await align_layout(doc,target,720,510,lines)



@pytest.mark.asyncio
async def test_small_ink_only_used_for_matching_ocr():
    from playwright.async_api import async_playwright
    from app.rendering.layout_alignment import _MEASURE
    from app.visual_rsi import discover_chromium_executable

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=discover_chromium_executable())
        try:
            page = await browser.new_page()
            await page.set_content('<div style="font:12px Arial;position:absolute;left:120px;top:30px">18:45</div>')
            nodes = await page.evaluate(_MEASURE, True)
            item = next(n for n in nodes if n.get("text") == "18:45")
            x, y, w, h = item["box"]
            assert item["ink"] and 7 <= h < 11
            assert not any(n.get("text") == "18:45" for n in await page.evaluate(_MEASURE, False))
            assert not text_geometry.text_rules(nodes, [["19:00", x-40, y, w, h, "#fff"]], 800, 600)
            target = [["18:45", x-40, y, w, h, "#fff"]]
            assert text_geometry.text_rules(nodes, target, 800, 600)[item["sel"]]["translate"] == "-40px 0px"
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_texture_with_only_vertical_overflow_checks_both_axes():
    from playwright.async_api import async_playwright
    from app.rendering.layout_alignment import _MEASURE
    from app.visual_rsi import discover_chromium_executable

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=discover_chromium_executable())
        try:
            page = await browser.new_page(viewport={"width": 920, "height": 640})
            await page.set_content("""
                <div style="position:absolute;left:250px;top:510px;width:160px;height:110px">
                  <span style="position:absolute;left:260px;top:520px">ETA</span>
                  <div style="position:absolute;left:285px;top:590px;width:90px;height:5px;overflow:hidden"><i></i></div>
                  <img data-pf-role="texture" style="position:absolute;left:245px;top:480px;width:170px;height:140px">
                  <img data-pf-role="texture" style="position:absolute;left:5px;top:480px;width:150px;height:140px">
                </div>""")
            props = [n["props"] for n in await page.evaluate(_MEASURE) if "props" in n]
            assert props[:2] == [{"left": "10px", "top": "10px"}, {"left": "35px", "top": "80px"}]
            assert props[2:] == [{"left": "-5px", "top": "-30px"}, {"top": "-30px"}]
        finally:
            await browser.close()
