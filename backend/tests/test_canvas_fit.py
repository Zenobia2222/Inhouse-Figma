"""Fixed canvas invariants independent of image content and channel."""

import base64
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from app.storage import _fit_single_reference
from app.harness import build_generation_prompt
from app.visual_rsi import compute_pixel_fidelity, _encode_png_capped


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ((1920, 1200), [0, 0, 1920, 1200]),
        ((1920, 1080), [0, 60, 1920, 1140]),
        ((1280, 720), [0, 60, 1920, 1140]),
        ((1600, 1200), [160, 0, 1760, 1200]),
        ((1440, 991), [88, 0, 1832, 1200]),
        ((375, 812), [683, 0, 1237, 1200]),
    ],
)
def test_project_and_preserve_original(tmp_path, size, expected):
    src = tmp_path / "raw.png"
    dst = tmp_path / "target.png"
    Image.new("RGB", size, "white").save(src)
    raw = src.read_bytes()
    box = dict(x_pct=12.5, y_pct=25, w_pct=10, h_pct=10)
    items = [{"bbox_rel": box}, {"bbox_rel": dict(box, x_pct=60)}]
    fit = _fit_single_reference(src, dst, 1920, 1200, items)
    assert src.read_bytes() == raw
    assert fit["content_box"] == expected
    assert fit["scale"] == min(1920 / size[0], 1200 / size[1])
    with Image.open(dst) as canvas:
        assert canvas.size == (1920, 1200)
        assert list(canvas.getbbox()) == expected
    if size == (1920, 1200):
        assert dst.read_bytes() == raw
    left, top, right, bottom = expected
    for item, u in zip(items, (0.125, 0.6)):
        b = item["bbox_rel"]
        assert 19.2 * b["x_pct"] == pytest.approx(left + (right - left) * u)
        assert 12 * b["y_pct"] == pytest.approx(top + (bottom - top) * 0.25)
        assert 19.2 * b["w_pct"] == pytest.approx((right - left) * 0.1)
        assert 12 * b["h_pct"] == pytest.approx((bottom - top) * 0.1)
    assert box["x_pct"] == 12.5 and box["y_pct"] == 25


def test_exclude_bars_from_pixel_and_critic_inputs(tmp_path):
    src, dst, render, diff = [tmp_path / f"{x}.png" for x in ("src", "ref", "render", "diff")]
    Image.new("RGB", (1280, 720), "white").save(src)
    fit = _fit_single_reference(src, dst, 1920, 1200, [])
    box = fit["content_box"]
    changed = Image.open(dst).convert("RGB")
    changed.paste("red", (0, 0, 1920, 60))
    changed.paste("green", (0, 1140, 1920, 1200))
    changed.save(render)
    score = compute_pixel_fidelity(dst, render, content_box=box)
    assert score.available and score.mae_rgb == 0
    assert compute_pixel_fidelity(src, render).mae_rgb == 0
    assert _encode_png_capped(dst, crop=box) == _encode_png_capped(render, crop=box)
    assert Image.open(BytesIO(base64.b64decode(_encode_png_capped(render, 1920, crop=box)))).size == (
        1920,
        1080,
    )
    changed.paste("black", (0, 60, 480, 360))
    changed.save(render)
    bad = compute_pixel_fidelity(dst, render, content_box=box, diff_out_png=diff)
    assert bad.pixel_score < score.pixel_score and bad.worst_zones
    assert bad.worst_zones[0]["rect_px"][1] == 60
    assert Image.open(diff).size == (1920, 1200)


def test_refinement_does_not_apply_scale_twice():
    ctx = SimpleNamespace(
        elements_manifest={
            "canvas_fit": dict(source=[1280, 720], scale=1.5, content_box=[0, 60, 1920, 1140])
        },
        prompt_override="revise",
        viewport_width=1920,
        viewport_height=1200,
    )
    message = build_generation_prompt(ctx)
    assert "1920×1080" in message and "(0,60)" in message and "不要再缩放" in message
