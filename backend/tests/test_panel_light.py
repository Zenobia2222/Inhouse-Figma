import numpy as np
from app.rendering.panel_light import panel_rules


def _panels():
    return [
        dict(
            sel="body",
            bg="none",
            rect=[0, 0, 800, 480],
            samples=[[x, y] for x in range(40) for y in range(24)],
        )
    ]


def test_uniform_match_and_sparse_details_do_not_create_glow():
    bg = np.full((480, 800, 3), 30, dtype=np.uint8)
    image = bg.copy()
    image[21:33, 61:96] = 238
    assert not panel_rules(image, bg, _panels())
    assert not panel_rules(bg, bg, _panels())
    assert not panel_rules(bg, bg, [])


def test_broad_missing_glow_fit_and_original_background_retained():
    bg = np.full((480, 800, 3), 20, dtype=np.uint8)
    yy, xx = np.indices(bg.shape[:2])
    alpha = np.clip(1 - np.hypot((xx - 400) / 460, (yy - 120) / 288), 0, 1)[:, :, None] * 0.48
    ref = (bg * (1 - alpha) + np.array([208, 90, 55]) * alpha).astype(np.uint8)
    panels = _panels()
    existing = "linear-gradient(black, #151515)"
    panels[0]["bg"] = existing
    prop = panel_rules(ref, bg, panels)["body"]["background-image"]
    assert prop.count("radial-gradient") <= 3
    assert "50.0% 25.0%" in prop and prop.endswith(existing)
    assert "url(" not in prop
    weaker = panel_rules(ref, bg, panels, 0.5)["body"]["background-image"]
    assert weaker.endswith(existing) and weaker != prop
    assert "0.2400)" in weaker


def test_ignore_high_frequency_details():
    bg = np.full((480, 800, 3), 30, dtype=np.uint8)
    busy = bg.copy()
    busy[:, ::10] = 240
    busy[:, 1::10] = 240
    assert not panel_rules(busy, bg, _panels())


def test_local_risk_reduces_strength_and_retry_is_rechecked():
    from app.rendering.layout_alignment import _light_strength, _regressions

    before = np.zeros((480, 800), dtype=np.uint8)
    after = before.copy()
    after[:80, :120] = 40
    strength = _light_strength(before, before, after)
    assert 0.07 < strength < 0.09
    assert list(_regressions(before, before, after))
    assert not list(_regressions(before, before, (after * strength).astype(np.uint8)))
