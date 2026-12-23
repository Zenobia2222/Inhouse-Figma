from pathlib import Path
import numpy as np
from PIL import Image
from app.matching.layered_assets import template, confident


def test_resized_translucent_layers_with_foreground_and_unrelated_labels():
    catalog = Path(__file__).parents[1] / "app/preset_assets/clinical"
    assets = {p.stem: Image.open(p).convert('RGBA') for p in catalog.glob("protocol*.png")}
    templates = {k: template(v) for k,v in assets.items()}
    bg = Image.new('RGB',(930,550),(31,39,45))
    frames = []
    placements = [(88,157,"protocol_done_qc_error"), (280,230,"protocol_done"), (550,178,"protocol_done_qc_error")]
    for x,w,name in placements:
        asset = assets[name]
        h = round(w*asset.height/asset.width)
        tile = asset.resize((w,h))
        bg.paste(tile,(x,312-h),tile)
        frames.append(["different", x,312-round(.6*w), w, round(.6*w)])
    scene = np.array(bg)
    scene[245:254,129:212] = 239
    scene[226:240,295:448] = 220
    scene[:,550:730] = .74*scene[:,550:730] + .26*np.array([31,39,45])
    hits = list(confident(scene,frames,templates))
    assert [hit[1] for hit in hits] == [p[2] for p in placements]
    assert .68 < hits[-1][3] < .8
    for face,key,box,alpha in hits:
        assert box[1] < face[1]-12
        assert abs(box[1]+box[3]-312)<2
    assert not list(confident(scene,frames[:1],templates))
    assert not list(confident(np.full_like(scene,45),frames,templates))
    ambiguous = dict(templates)
    ambiguous.update({k+"_copy":v for k,v in templates.items()})
    assert not list(confident(scene,frames,ambiguous))


def test_opaque_photo_and_sparse_silhouettes_ignored():
    assert template(Image.new("RGB",(130,100),"green")) is None
    assert template(Image.new("RGBA",(130,100))) is None




import pytest


@pytest.mark.asyncio
async def test_browser_anchors_texture_to_face_and_keeps_labels():
    import base64
    from playwright.async_api import async_playwright
    from app.rendering.card_geometry import _GEOMETRY
    from app.rendering.layout_alignment import _css, discover_chromium_executable

    raw = (Path(__file__).parents[1]/"app/preset_assets/clinical/protocol_done.png").read_bytes()
    src = base64.b64encode(raw).decode("ascii")
    doc = f"""<body style="margin:0"><div style="position:absolute;left:83px;top:137px;
    width:240px;height:144px;overflow:hidden"><img data-pf-role="texture"
    style="position:absolute;left:0;top:0;width:240px;height:181px"
    src="data:image/png;base64,{src}"><span style="position:relative">Queue</span></div></body>"""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=discover_chromium_executable())
        page = await browser.new_page(java_script_enabled=False)
        await page.set_content(doc)
        before = await page.locator("span").bounding_box()
        rules = await page.evaluate(_GEOMETRY, {"layers":[["Queue",83,137,240,144]]})
        await page.evaluate("css=>document.head.appendChild(document.createElement('style')).textContent=css", _css(rules))
        image = await page.locator("img").bounding_box()
        assert abs(image["y"]-100)<2
        assert abs(image["height"]+image["y"]-281)<2
        assert await page.locator("span").bounding_box()==before
        assert await page.locator("div").evaluate("el=>getComputedStyle(el).overflow")=="visible"
        request = {"layers": [["Queue", 83, 137, 240, 144]], "sample": True}
        assert len((await page.evaluate(_GEOMETRY, request))["samples"]) == 1
        await page.locator("img").evaluate("el=>el.style.maskImage='linear-gradient(black, transparent)'")
        assert not (await page.evaluate(_GEOMETRY, request))["samples"]
        await browser.close()




def test_duplicate_fill_requires_contrast_and_reliable_composition():
    from app.matching.layered_assets import face_composition
    rng = np.random.default_rng(8)
    rgba = rng.integers(40, 241, size=(32, 48, 4), dtype=np.uint8)
    rgba[:, :, 3] = 230
    ref = np.full((64, 96, 3), 20, dtype=np.uint8)
    ref[8:40, 32:80] = 20 + (rgba[:, :, :3].astype(float) - 20) * (230 / 255) * 0.72
    sample = dict(sel=".tile", face=[32, 8, 48, 32], under=[".fill"], opacity=1,
                  pixels=rgba.ravel().tolist())
    css = face_composition(ref, [sample])
    assert css[".fill"] == {"background": "none"}
    assert abs(float(css[".tile"]["opacity"]) - 0.72) < 0.02
    assert not face_composition(np.full_like(ref, 65), [sample])
    assert not face_composition(ref, [dict(sample, pixels=np.zeros_like(rgba).ravel().tolist())])



def test_instance_alignment_rejects_duplicates_but_preserves_other_rows_and_unique_assets():
    from app.matching.layered_assets import align_instances

    def tile(x, y=150, key="blue", kind="texture"):
        return dict(rect=dict(x=x,y=y,w=160,h=105),matched_element_id=key,element_kind=kind)
    items = [tile(42),tile(207),tile(246),tile(437),tile(246,300),tile(250,key="gold"),tile(242,kind="control")]
    hits = [([x,165,160,90],"blue",[x,150,160,105],None) for x in (45,225,405)]
    align_instances(np.zeros((520,800,3),np.uint8),[],{},{"blue":{"id":"blue"}},items,hits)
    assert [it["rect"]["x"] for it in items] == [45,225,405,246,250,242]
    assert items[-1]["element_kind"]=="control"
    assert items[-2]["matched_element_id"]=="gold"


def test_missing_faces_requires_three_edges_and_flat_unpainted_center():
    from app.rendering.card_geometry import missing_faces
    ref = np.zeros((320,720,3),np.uint8)
    frames = [[str(i),x,150,165,110,"#222","#222","#222"] for i,x in enumerate((45,245,445))]
    for _,x,y,w,h,*_ in frames:
        ref[y:y+h,x:x+w]=38
    view=ref.copy()
    view[150:260,245:410]=0
    assert missing_faces(ref,view,frames)==frames[1:2]
    view[185:235,260:385:2]=200
    assert not missing_faces(ref,view,frames)
    assert not missing_faces(ref,ref,frames)
    assert not missing_faces(ref,np.zeros_like(ref),frames[:2])
