import numpy as np
import cv2
from app.layers.layer_effects import effects
from app.rendering.ambient_light import light
from app.matching.paired_texture import supplement_pairs
from app.rendering.static_geometry import feather_texture


def test_transparent_overlay_recovers_horizontal_ramp_but_not_uniform():
    bg = np.full((160, 240, 3), 36, np.uint8)
    view = np.full_like(bg, 190)
    alpha = np.linspace(0.26, 0.95, 240)[None, :, None]
    ref = (bg + (view - bg) * alpha).astype(np.uint8)
    node = dict(box=[0, 0, 240, 160], sel="img", normal=True, img=True, fadeOK=True)
    css = effects(ref, view, bg, [node], [], False)
    assert "90deg" in css["img"]["mask-image"]
    assert not effects(view, view, bg, [node], [], False)
    assert not effects(ref, view, bg, [node, dict(node)], [], False)
    assert not effects(ref, view, bg, [dict(node, fadeOK=False)], [], False)


def test_gradient_recovery_requires_visible_foreground_and_background():
    bg = np.full((300, 300, 3), 45, np.uint8)
    yy, xx = np.indices(bg.shape[:2])
    alpha = np.clip(1 - np.hypot(xx - 60, yy - 120) / 255, 0, 1)[:, :, None] * 0.5
    ref = (bg * (1 - alpha) + np.array([221, 179, 198]) * alpha).astype(np.uint8)
    view = bg.copy()
    view[80:220, 105:212] = ref[80:220, 105:212] = 230
    box = [0, 0, 300, 300]
    hint = light(ref, view, bg, box)
    assert abs(hint["x"] - 60) < 30 and abs(hint["y"] - 120) < 30
    assert not light(ref, bg, bg, box)
    assert not light(view, view, bg, box)


def test_blur_leaves_foreground_text_alone():
    rng = np.random.default_rng(44)
    view = rng.integers(85, 255, size=(280, 230, 3), dtype=np.uint8)
    bg = np.full_like(view, 20)
    ref = view.copy()
    ref[165:] = cv2.GaussianBlur(view, (0, 0), 5)[165:]
    n = dict(box=[0, 0, 230, 280], sel="img", normal=True, img=True, fadeOK=True)
    assert "body::after" in effects(ref, view, bg, [n], [], True)
    assert not effects(ref, view, bg, [n], [["Total", 45, 219, 78, 28, "#fff"]], True)
    assert not effects(ref, view, bg, [n], [], False)


def test_decorations_require_paired_bright_strands_and_foreground_anchor():
    bg = np.full((1040, 1480, 3), 20, np.uint8)
    for x in [210, 775]:
        for offset in [0, 10, 20]:
            cv2.line(bg, (x, 322 + offset), (x + 175, 242 + offset), (50, 118, 185), 3)
    lines = [["Queue", 452, 252, 230, 48, "#ffffff"]]
    items = [dict(rect=dict(x=195, y=216, w=806, h=162), element_kind="texture")]
    overlarge = []
    supplement_pairs(bg[:750, :1240], overlarge, lines, 8)
    assert not overlarge
    supplement_pairs(bg, items, lines, 8)
    assert len(items) == 2 and all(it["element_kind"] == "texture" for it in items)
    assert all(it["rect"]["x"] + it["rect"]["w"] <= 452 or it["rect"]["x"] >= 682 for it in items)
    blank = []
    supplement_pairs(bg, blank, [], 8)
    assert not blank
    bg[:, 750:] = 20
    supplement_pairs(bg, blank, lines, 8)
    assert not blank


def test_edge_mask_is_limited_to_selected_texture():
    digest = "b" * 64
    html = f'<img src="./assets/{digest}.png" style="position:absolute"><img src="./assets/other.png">'
    out = feather_texture(html, digest)
    assert out.count("mask-composite:intersect") == 1
    assert out.count("style=") == 1 and out.endswith('<img src="./assets/other.png">')


def test_decorative_trail_does_not_cover_text_or_controls():
    from app.matching.raised_texture import add_trail

    box = (135, 250, 170, 120)
    items = []
    add_trail(items, [["Start", 170, 310, 60, 19, "#fff"]], box, 10)
    assert not items
    items = [dict(element_kind="control", rect=dict(x=141, y=335, w=160, h=33))]
    add_trail(items, [], box, 10)
    assert len(items) == 1
    add_trail(items, [], (401, 45, 130, 80), 10)
    add_trail(items, [], (401, 45, 130, 80), 10)
    assert len(items) == 2


def test_detect_raised_card_after_rescaling_and_moving():
    from pathlib import Path
    from PIL import Image
    from app.matching.raised_texture import raised

    path = Path(__file__).parents[1] / "app/preset_assets/clinical/protocol_scanning.png"
    with Image.open(path) as im:
        im.thumbnail((320, 320))
        tile = im.resize((246, 136)).convert("RGBA")
        scene = Image.new("RGB", (875, 580), (22, 34, 48))
        scene.paste(tile, (352, 253), tile)
        view = np.array(scene)
        for x in range(422, 550, 9):
            view[188:291, x : x + 2] = (48, 185, 215)
        frames = [["Other", 179, 305, 137, 84], ["Running", 383, 298, 185, 91], ["Next", 597, 305, 137, 84]]
        hits = list(raised(view, frames, {"a": im}))
        assert len(hits) == 1
        assert abs(hits[0][2][0] - 352) < 6
        assert not list(raised(view, frames, {"a": im, "b": im}))
        assert not list(raised(view, frames[1:], {"a": im}))


def test_instance_opacity_is_relative_and_excludes_overlapping_layers():
    bg = np.full((200, 300, 3), 15, np.uint8)
    view = np.full_like(bg, 195)
    goal = np.full_like(bg, 123)
    goal[20:40, 50:200] = 245
    node = dict(box=[0, 0, 300, 200], sel="img", normal=True, img=True, fadeOK=True, opacity=0.8)
    assert effects(goal, view, bg, [node], [], False) == {"img": {"opacity": "0.480"}}
    assert not effects(goal, view, bg, [node, dict(node)], [], False)
    assert not effects(bg, view, bg, [node], [], False)
    assert not effects(view, view, bg, [node], [], False)
