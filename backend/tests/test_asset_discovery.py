import numpy as np
import cv2
import pytest
from PIL import Image
from app.matching import asset_discovery as search


def test_locates_rescaled_unreported_texture(tmp_path, monkeypatch):
    rng = np.random.default_rng(654)
    src = cv2.GaussianBlur(rng.integers(0, 256, (282, 350, 3), dtype=np.uint8), (5, 5), .9)
    path = tmp_path / "texture.png"
    Image.fromarray(src).save(path)
    monkeypatch.setattr(search, "get_nas_element_image_variant_path", lambda *_: path)
    catalog = [dict(name="photo", id="id1", image_hash="b"*64, element_kind="texture")]
    ref = np.full((950, 540, 3), 128, np.uint8)
    ref[374:600, 123:403] = cv2.resize(src, (280, 226))
    items = []
    search.supplement(ref, items, catalog, 30)
    assert len(items) == 1
    assert items[0]["matched_element_id"] == "id1"
    assert np.allclose(list(items[0]["rect"].values()), [123, 374, 280, 226], atol=2)
    search.supplement(ref, items, catalog, 30)
    assert len(items) == 1
    assert not search.discover(np.full_like(ref, 122), catalog)


def test_crop_frame_and_text_rejection():
    # A smooth textured inset against a dark background, different aspect ratio and location.
    rng = np.random.default_rng(34)
    ref = np.full((780, 960, 3), 2, np.uint8)
    base = rng.integers(20, 240, (50, 64), dtype=np.uint8)
    ref[214:514, 450:834] = cv2.resize(base, (384, 300), interpolation=cv2.INTER_CUBIC)[:, :, None]
    boxes = search.discover(ref, [])
    assert len(boxes) == 1 and not boxes[0][1]
    assert np.allclose(list(boxes[0][0].values()), [450, 214, 384, 300], atol=2)
    ref[214:514, 450:834] = 250
    for y in range(248, 514, 32):
        cv2.putText(ref, "Invoice 1234.00", (477, y), 0, 1, (20, 30, 40), 2)
    assert not search.discover(ref, [])


def test_control_and_repeated_instances_survive(monkeypatch):
    first = dict(x=20, y=30, w=90, h=100)
    second = dict(first, x=320)
    extra = dict(first, x=500)
    items = [dict(rect=first, element_kind="texture", matched_element_id="wrong"),
             dict(rect=second, element_kind="texture", matched_element_id="wrong"),
             dict(rect=extra, element_kind="control")]
    monkeypatch.setattr(search, "discover", lambda *_: [(first, dict(id="right")), (extra, {})])
    search.supplement(None, items, [], 3)
    assert len(items) == 3
    assert any(it.get("matched_element_id") == "right" and it["rect"] == first for it in items)
    assert any(it.get("matched_element_id") == "wrong" and it["rect"] == second for it in items)
    assert any(it["element_kind"] == "control" and it["rect"] == extra for it in items)


def test_protect_control_inside_apparent_photo(monkeypatch):
    items = [dict(rect=dict(x=50, y=70, w=30, h=22), element_kind="control")]
    monkeypatch.setattr(search, "discover", lambda *_: [(dict(x=10, y=10, w=550, h=350), {})])
    search.supplement(None, items, [], 10)
    assert len(items) == 1


def test_same_asset_detail_does_not_duplicate(monkeypatch):
    full = dict(x=111, y=170, w=420, h=390)
    items = [dict(rect=dict(x=166, y=200, w=30, h=60), matched_element_id="a", element_kind="texture")]
    monkeypatch.setattr(search, "discover", lambda *_: [(full, dict(id="a"))])
    search.supplement(None, items, [], 30)
    assert len(items)==1 and items[0]["rect"] == full


def test_custom_image_preserves_native_source_and_fits_canvas(tmp_path):
    from app.storage import _fit_single_reference

    path = tmp_path / "phone.png"
    Image.new("RGB", (412, 873), "#f2f2f2").save(path)
    fitted = tmp_path / "reference_design.png"
    fit = _fit_single_reference(path, fitted, 1920, 1200, [])
    assert fit["source"] == [412, 873]
    assert Image.open(path).size == (412, 873)
    assert Image.open(fitted).size == (1920, 1200)



@pytest.mark.asyncio
async def test_recover_nested_image_with_real_browser(tmp_path):
    import base64
    import io
    from app.rendering.layout_alignment import align_layout
    from app.visual_rsi import render_html_to_png_and_metrics

    data = io.BytesIO()
    Image.new("RGB", (105, 105), "#bf1a3d").save(data, format="PNG")
    pic = base64.b64encode(data.getvalue()).decode()
    doc = f"""<!DOCTYPE html><html><body style="margin:0">
      <div style="position:absolute;left:30px;top:150px;width:560px;height:170px;overflow:hidden;background:#eaeaea">
      <img data-pf-role="texture" style="position:fixed;left:420px;top:205px;width:105px;height:105px"
           src="data:image/png;base64,{pic}"></div></body></html>"""
    target = tmp_path / "ref.png"
    res = await render_html_to_png_and_metrics(doc, target, viewport_w=620, viewport_h=380)
    assert res.available
    damaged = doc.replace("position:fixed", "position:absolute")
    css = await align_layout(damaged, target, 620, 380)
    assert "position:fixed" in css
    assert not await align_layout(doc, target, 620, 380)



def test_fade_only_when_upper_image_matches_lower_detail_missing():
    from app.rendering.layout_alignment import _fades

    rng = np.random.default_rng(9156)
    img = rng.integers(0, 256, (400, 500), dtype=np.uint8)
    node = dict(sel="body>:nth-child(1)", box=[80, 120, 160, 190], fadeOK=True)
    assert not _fades(img, img, [node])
    target = img.copy()
    target[240:315] = 0
    assert node["sel"] in _fades(target, img, [node])
    assert not _fades(255-target, img, [node])
    assert not _fades(target, img, [dict(node, fadeOK=False)])


@pytest.mark.asyncio
async def test_browser_default_margin_on_absolute_headings(tmp_path):
    from app.rendering.layout_alignment import align_layout
    from app.visual_rsi import render_html_to_png_and_metrics

    doc = """<!DOCTYPE html><body style="margin:0">
        <h2 style="position:absolute;top:60px;left:18px;margin:0">April report</h2>
        <div style="position:absolute;top:92px;left:18px">Views over time</div></body>"""
    target = tmp_path / "layout.png"
    assert (await render_html_to_png_and_metrics(doc, target, viewport_w=396, viewport_h=580)).available
    assert "margin:0px" in await align_layout(doc.replace(";margin:0",""), target, 396, 580)



@pytest.mark.asyncio
async def test_background_blending_is_verified_before_application(tmp_path):
    import base64
    import io
    from app.rendering.layout_alignment import align_layout
    from app.visual_rsi import render_html_to_png_and_metrics

    buf = io.BytesIO()
    Image.new("RGB", (160, 100), "#357383").save(buf, format="PNG")
    data = base64.b64encode(buf.getvalue()).decode()
    doc = f"""<!doctype html><body style="background:#607385">
    <img data-pf-role="texture" src="data:image/png;base64,{data}" style="mix-blend-mode:normal"></body>"""
    ref=tmp_path / "base.png"
    assert (await render_html_to_png_and_metrics(doc, ref, viewport_w=440, viewport_h=340)).available
    screen=doc.replace("mode:normal","mode:screen")
    assert "mix-blend-mode:normal" in await align_layout(screen,ref,440,340)
    correct=tmp_path / "screen.png"
    assert (await render_html_to_png_and_metrics(screen,correct,viewport_w=440,viewport_h=340)).available
    assert not await align_layout(screen,correct,440,340)



def test_no_duplicate_when_overlapping_copy_has_independent_detail():
    from app.matching.asset_discovery import _empty_duplicate

    ref = np.zeros((360,600,3),dtype=np.uint8)
    rng = np.random.default_rng(915)
    ref[80:280,200:400]=rng.integers(0,255,(200,200,3),dtype=np.uint8)
    first = dict(x=200,y=80,w=200,h=200)
    second = dict(x=100,y=80,w=200,h=200)
    assert _empty_duplicate(ref,first,second)
    ref[80:280,100:200] = ref[80:280,200:300]
    assert not _empty_duplicate(ref,first,second)
    assert not _empty_duplicate(ref,first,dict(x=0,y=80,w=200,h=200))
