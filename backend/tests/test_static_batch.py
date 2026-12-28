"""Synthetic cross-layout checks independent of product screenshots."""

import numpy as np
import pytest
from PIL import Image
from app.rendering.layout_alignment import _align, _local_guard, align_layout
from app.runners.base import SafeWorkspaceTools, AgentRunContext
from app.harness import build_generation_prompt
from app.rendering.static_geometry import static_preview
from app.matching.texture_geometry import refine_texture, snap_photo
from app.visual_rsi import render_html_to_png_and_metrics
from app import storage


def test_texture_grid_and_current_round(tmp_path):
    root = tmp_path / ".context/elements"
    root.mkdir(parents=True)
    ref = ".context/elements/source.png"
    Image.new("RGB", (480, 300), "white").save(tmp_path / ref)
    elements = []
    for i in range(11):
        digest = f"{i:064x}"
        path = root / (digest + ".png")
        Image.new("RGBA", (96, 54), "orange").save(path)
        elements.append(
            dict(
                image_hash=digest,
                element_kind="texture",
                file_ext="png",
                local_image_path=path.relative_to(tmp_path).as_posix(),
            )
        )
    ctx = AgentRunContext(
        "r",
        "p",
        "u",
        tmp_path,
        "create",
        None,
        0,
        None,
        elements_manifest=dict(reference_image_path=ref, elements=elements),
        viewport_width=480,
        viewport_height=300,
    )
    tools = SafeWorkspaceTools(tmp_path)
    prompt = build_generation_prompt(ctx)
    paths = [f"./assets/{item['image_hash']}.png" for item in elements]
    assert len(set(paths)) == 11 and all(path in prompt for path in paths)
    assert ".context/textures_preview.jpg" in prompt
    with Image.open(tmp_path / ".context/textures_preview.jpg") as sheet:
        assert sheet.size == (1200, 624)
    html = ('<!doctype html><html><head><link rel="stylesheet" href="styles.css"></head>'
            f'<body><img src="{paths[10]}">Hello texture grid</body></html>')
    tools.write_file("index.html", html)
    tools.write_file("styles.css", "body{color:red}")
    for name in ("v0_render_r1", "v0_render_r2", "v0_diff_r1"):
        Image.new("RGB", (480, 300), "green").save(tmp_path / ".context" / (name + ".png"))
    ctx.prompt_override = "use .context/v0_render_r1.png and .context/v0_diff_r1.png"
    assert build_generation_prompt(ctx) == ctx.prompt_override
    tools.edit_file("index.html", "Hello", "Bonjour")
    tools.edit_file("styles.css", "color:red}", "color:red}p{margin:0}")
    updated = tools.read_file("index.html")
    style = tools.read_file("styles.css")
    assert "Bonjour" in updated and "color:red" in style and "margin:0" in style
    assert paths[10] in updated
    assert static_preview(ctx, updated, style, tools)
    assert not static_preview(ctx, "<style>", style, tools)
    for invalid in ('<script src="https://example.org/script.js"></script>', '<img src=".context/assets.png">'):
        assert not static_preview(ctx, updated.replace("</body>", invalid + "</body>"), style, tools)
    from app.rendering.static_geometry import missing_textures
    assert missing_textures(updated.replace(paths[10], "@T99@"), {paths[10]: "@T11@"}) == ["@T11@"]


def test_no_change_on_blank_or_ambiguous_input():
    blank = np.full((360, 640, 3), 180, np.uint8)
    box = dict(x=50, y=70, w=275, h=170)
    assert snap_photo(blank, box) == box
    assert refine_texture(blank, Image.new("RGBA", (64, 64), (0, 0, 0, 0)), box) == (box, True)
    assert not _align(blank[:, :, 0], blank[:, :, 0], [dict(box=(50, 70, 275, 170), img=True)])


def test_photo_bounds_and_mismatch():
    rng = np.random.default_rng(863)
    ref = np.full((512, 800, 3), 255, np.uint8)
    ref[113:403, 100:502] = rng.integers(0, 150, (290, 402, 3), dtype=np.uint8)
    box = snap_photo(ref, dict(x=91, y=121, w=404, h=284))
    assert box == dict(x=100, y=113, w=402, h=290)
    other = Image.fromarray(rng.integers(40, 255, (90, 120, 3), dtype=np.uint8))
    assert not refine_texture(ref, other, box)[1]
    assert refine_texture(ref, Image.fromarray(ref[113:403, 100:502]), box)[1]


def test_global_gain_does_not_excuse_local_loss():
    ref = np.zeros((640, 960), np.uint8)
    before = ref + 10
    after = ref.copy()
    after[160:200, 320:360] = 200
    assert after.mean() < before.mean()
    assert not _local_guard(ref, before, after)
    assert _local_guard(ref, before, ref)


def test_windows_transient_conflict(tmp_path, monkeypatch):
    replace = storage.os.replace
    calls = []

    def transient(*args):
        calls.append(1)
        if len(calls) == 1:
            exc = PermissionError()
            exc.winerror = 5
            raise exc
        return replace(*args)

    monkeypatch.setattr(storage.os, "replace", transient)
    out = tmp_path / "sample.txt"
    storage.atomic_write_text(out, "ready")
    assert out.read_text() == "ready" and len(calls) == 2


@pytest.mark.asyncio
async def test_relative_offset_and_noop(tmp_path):
    target = tmp_path / "ref.png"
    doc = """<html><body style="margin:0;overflow:hidden;background:#fff">
    <h1>Booking details</h1><div style="position:absolute;top:310px;left:0;width:700px;height:90px">
    <button style="background:#145f65;color:white;position:absolute;left:280px;top:20px;width:170px;height:55px">
    Confirm and continue</button></div></body></html>"""
    opts = dict(viewport_w=700, viewport_h=400)
    res = await render_html_to_png_and_metrics(doc, target, **opts)
    assert res.available and res.hard_constraints_ok
    assert not await align_layout(doc, target, 700, 400)
    broken = doc.replace("top:20px", "top:330px")
    bad = await render_html_to_png_and_metrics(broken, tmp_path / "bad.png", **opts)
    assert bad.offscreen_control_count == 1 and not bad.hard_constraints_ok
    css = await align_layout(broken, target, 700, 400)
    assert "top:20px" in css


def test_canvas_check_uses_requested_viewport():
    from app.rendering.static_geometry import wrong_canvas

    for width, height in ((1920, 1200), (1280, 720), (960, 800)):
        assert wrong_canvas("html,body{width:812px;height:537px}", width, height)
        assert not wrong_canvas(f"body{{width:{width}px;height:{height}px}}", width, height)
        assert not wrong_canvas("main{width:480px}body{width:100%;height:100vh}", width, height)
        assert not wrong_canvas(".body{width:480px}html{max-width:840px}", width, height)


def test_dark_motif_in_wide_proposal():
    from PIL import ImageDraw

    asset = Image.new("RGB", (142, 142), "black")
    pen = ImageDraw.Draw(asset)
    pen.ellipse((10, 6, 125, 112), outline="white", width=5)
    pen.rectangle((41, 25, 96, 118), outline="#ff7533", width=7)
    pen.polygon([(92, 15), (105, 61), (55, 120)], fill="#5d78ff")
    ref = Image.new("RGB", (760, 460), "#202125")
    ref.paste(asset, (282, 145))
    box = dict(x=140, y=135, w=426, h=156)
    result, ok = refine_texture(np.asarray(ref), asset, box)
    assert ok and abs(result["w"] - 142) < 8 and abs(result["x"] - 282) < 8
    blank = np.zeros((460, 760, 3), np.uint8)
    assert refine_texture(blank, asset, box)[0] == box


def test_missing_texture_check_distinguishes_references_from_mentions():
    from app.rendering.static_geometry import missing_textures
    aliases = {"./assets/one.png": "@T1@", "./assets/two.png": "@T2@"}
    page = """<!--<img src="./assets/two.png">--><img src="assets/one.png">
        <div data-src="./assets/two.png">./assets/two.png</div>"""
    assert missing_textures(page, aliases) == ["@T2@"]
    assert not missing_textures(page + '<img src="./assets/two.png"/>', aliases)


def test_rendered_section_comments_are_not_treated_as_skeletons():
    from app.run_manager import normalize_section_labels as parse

    assert "<!--" not in parse("<!-- Footer --><footer class='links'><a>About us</a></footer>")
    for fragment in ("<!-- FOOTER -->", "<!-- Footer --><footer></footer>", "<!-- TODO -->"):
        assert fragment in parse(fragment)
