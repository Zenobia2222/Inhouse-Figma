from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image, ImageDraw

from app.harness import parse_harness
from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback
from app.harness import build_generation_prompt, is_v0_static_reconstruction
from app.visual_rsi import (
    PixelFidelityResult,
    RenderAuditResult,
    VisualCritiqueResult,
    build_rsi_refine_prompt,
    candidate_rank_key,
    combine_scores_with_hard_gate,
    compute_pixel_fidelity,
    extract_rich_design_spec,
    render_html_to_png_and_metrics,
    run_visual_critic,
)


def _make_structured_png(path: Path, w: int = 960, h: int = 600, bg=(12, 20, 36), accent=(14, 165, 233)) -> None:
    im = Image.new("RGB", (w, h), bg)
    draw = ImageDraw.Draw(im)
    # Top bar
    draw.rectangle((0, 0, w, 40), fill=(22, 34, 58))
    # Left sidebar
    draw.rectangle((0, 40, 160, h), fill=(16, 26, 46))
    # Accent button
    draw.rectangle((w - 140, h - 55, w - 20, h - 15), fill=accent)
    im.save(path, format="PNG")


def test_mastergo_reference_is_not_a_png_reconstruction(tmp_path: Path):
    context = AgentRunContext(
        run_id="run", project_id="project", user_ldap="user", project_dir=tmp_path,
        prompt="还原画板", session_id=None, baseline_version=0, pending_revert_note=None,
        mastergo_bundle_id="bundle", elements_manifest={"reference_image_path": ".context/elements/reference_design.png"},
    )
    assert not is_v0_static_reconstruction(context)
    prompt = build_generation_prompt(context)
    assert ".context/mastergo/index.json" in prompt
    assert "V0 静态" not in prompt


def test_v0_static_prompt_track_covers_create_and_redesign(tmp_path: Path):
    manifest = {
        "reference_image_path": ".context/elements/reference_design.png",
        "reference_images": [
            {"index": 1, "name": "主设计稿", "path": ".context/elements/reference_design.png", "orig_width": 1920, "orig_height": 1200}
        ],
        "design_spec": {
            "dominant_palette": [{"hex": "#0c1424", "pct": 65.0}, {"hex": "#16223a", "pct": 20.0}],
            "accent_palette": [{"hex": "#0ea5e9", "pct": 2.5}],
            "structural_bands": {"estimated_top_bar_height_px": 64, "top_strip_hex": "#16223a"},
            "element_specs": [
                {
                    "element_id": "el_tex",
                    "bbox_px": {"x": 100, "y": 200, "w": 300, "h": 240},
                    "fill_hex": "#101828",
                    "border_hex": "#334155",
                }
            ],
        },
        "elements": [
            {
                "element_id": "el_tex",
                "name": "脑部影像",
                "category": "临床场景",
                "source": "private_crop",
                "description": "MRI 影像图",
                "element_kind": "texture",
                "image_hash": "a" * 64,
                "file_ext": "png",
                "bbox_rel": {"x_pct": 5.2, "y_pct": 16.7, "w_pct": 15.6, "h_pct": 20.0},
            },
            {
                "element_id": "el_ctl",
                "name": "开始扫描按钮",
                "category": "操作反馈",
                "source": "private_crop",
                "description": "蓝色主按钮",
                "element_kind": "control",
                "image_hash": "b" * 64,
                "file_ext": "png",
                "bbox_rel": {"x_pct": 80.0, "y_pct": 90.0, "w_pct": 10.0, "h_pct": 5.0},
            },
        ],
    }

    for mode in ("create", "redesign"):
        ctx = AgentRunContext(
            run_id="run_test",
            project_id="prj_test",
            user_ldap="zhangsan",
            project_dir=tmp_path,
            prompt="1:1 静态还原",
            session_id=None,
            baseline_version=0,
            pending_revert_note=None,
            elements_manifest=manifest,
            mode=mode,
            viewport_width=1920,
            viewport_height=1200,
        )
        assert is_v0_static_reconstruction(ctx) is True
        prompt = build_generation_prompt(ctx)
        assert "【本轮模式：重新设计】" not in prompt
        assert "【本轮模式：V0 静态 1:1 高保真视觉还原】" in prompt
        assert "1920×1200" in prompt
        assert "无需单独 `Read` 局部裁剪图" in prompt
        assert "[贴图] 图元「脑部影像」" in prompt
        assert "x=100px, y=200px, w=300px, h=240px" in prompt
        assert "#0c1424" in prompt

    # Non-V0 revise mode must NOT trigger V0 static track
    ctx_rev = AgentRunContext(
        run_id="run_rev",
        project_id="prj_test",
        user_ldap="zhangsan",
        project_dir=tmp_path,
        prompt="给按钮加弹窗",
        session_id="sess1",
        baseline_version=1,
        pending_revert_note=None,
        elements_manifest=manifest,
        mode="revise",
        viewport_width=1920,
        viewport_height=1200,
    )
    assert is_v0_static_reconstruction(ctx_rev) is False

    # prompt_override short-circuits build_generation_prompt
    ctx_ov = AgentRunContext(
        run_id="run_ov",
        project_id="prj_test",
        user_ldap="zhangsan",
        project_dir=tmp_path,
        prompt="ignored",
        session_id="sess1",
        baseline_version=0,
        pending_revert_note=None,
        prompt_override="CUSTOM_REFINE_PROMPT",
    )
    assert build_generation_prompt(ctx_ov) == "CUSTOM_REFINE_PROMPT"


def test_rich_design_spec_and_pixel_fidelity(tmp_path: Path):
    ref = tmp_path / "ref.png"
    same = tmp_path / "same.png"
    diff_img = tmp_path / "diff_target.png"
    heatmap = tmp_path / "heatmap.png"

    _make_structured_png(ref)
    _make_structured_png(same)
    _make_structured_png(diff_img, bg=(220, 225, 235), accent=(239, 68, 68))

    spec = extract_rich_design_spec(
        ref,
        viewport_w=1920,
        viewport_h=1200,
        elements=[{"element_id": "e1", "name": "btn", "bbox_rel": {"x_pct": 85, "y_pct": 90, "w_pct": 12, "h_pct": 6}}],
    )
    assert spec["dominant_palette"]
    assert spec["element_specs"][0]["bbox_px"]["x"] == 1632

    res_same = compute_pixel_fidelity(ref, same, viewport_w=960, viewport_h=600)
    assert res_same.available is True
    assert res_same.pixel_score >= 99.5

    res_diff = compute_pixel_fidelity(ref, diff_img, diff_out_png=heatmap, viewport_w=960, viewport_h=600)
    assert res_diff.available is True
    assert res_diff.pixel_score < 50.0
    assert len(res_diff.worst_zones) > 0
    assert heatmap.is_file()


@pytest.mark.parametrize(("score", "expected"), [(84, False), (85, True)])
def test_default_fidelity_threshold(score, expected):
    assert parse_harness(None).gen_v0_rsi_target_score == 85
    assert parse_harness('{"gen_v0_rsi_target_score":90}').gen_v0_rsi_target_score == 90
    audit = RenderAuditResult(available=True, viewport_w=1920, viewport_h=1200, scroll_width=1920, scroll_height=1200, visible_text_len=120)
    _, converged = combine_scores_with_hard_gate(
        pixel=PixelFidelityResult(available=True, pixel_score=score),
        audit=audit, critic_fidelity=score, critic_converged=True, issues=[],
    )
    assert converged is expected


def test_hard_constraint_gate_overrides_critic_score():
    pixel = PixelFidelityResult(available=True, pixel_score=95.0, ssim_score=96.0, color_sim=95.0, edge_sim=92.0)

    # Passing hard constraints + high score -> converged
    ok_audit = RenderAuditResult(available=True, viewport_w=1920, viewport_h=1200, scroll_width=1920, scroll_height=1200, visible_text_len=120)
    score_ok, conv_ok = combine_scores_with_hard_gate(
        pixel=pixel, audit=ok_audit, critic_fidelity=93.0, critic_converged=True, issues=[], target_score=90
    )
    assert score_ok >= 93.0
    assert conv_ok is True

    # Missing texture or broken image -> hard cap <= 75 and converged=False
    bad_audit = RenderAuditResult(
        available=True,
        viewport_w=1920,
        viewport_h=1200,
        scroll_width=1920,
        scroll_height=1200,
        broken_images=1,
        missing_texture_hashes=["a" * 64],
        visible_text_len=120,
    )
    score_bad, conv_bad = combine_scores_with_hard_gate(
        pixel=pixel, audit=bad_audit, critic_fidelity=95.0, critic_converged=True, issues=[], target_score=90
    )
    assert score_bad <= 75.0
    assert conv_bad is False

    # Lexicographic y_best prefers passing round 1 over failing round 2
    r1 = candidate_rank_key(
        validation_ok=True,
        audit=ok_audit,
        pixel=pixel,
        critique=VisualCritiqueResult(overall_score=92.0),
        round_idx=1,
    )
    r2 = candidate_rank_key(
        validation_ok=True,
        audit=bad_audit,
        pixel=pixel,
        critique=VisualCritiqueResult(overall_score=75.0),
        round_idx=2,
    )
    assert r1 > r2


@pytest.mark.asyncio
async def test_visual_critic_enforces_hard_gate_on_mock_response(tmp_path: Path):
    ref = tmp_path / "ref.png"
    ren = tmp_path / "ren.png"
    _make_structured_png(ref)
    _make_structured_png(ren)

    pixel = compute_pixel_fidelity(ref, ren, viewport_w=960, viewport_h=600)
    bad_audit = RenderAuditResult(
        available=True,
        viewport_w=1920,
        viewport_h=1200,
        scroll_width=1920,
        scroll_height=1350,
        overflow_y=True,
        visible_text_len=100,
    )
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "fidelity_score": 96,
                            "layout_score": 96,
                            "color_score": 96,
                            "text_score": 96,
                            "asset_score": 96,
                            "converged": True,
                            "summary": "看起来很像",
                            "issues": [],
                        }
                    ),
                }
            }
        ]
    }
    with patch("app.visual_rsi._post_gateway_messages", new=AsyncMock(return_value=mock_resp)):
        crit = await run_visual_critic(
            reference_png=ref,
            rendered_png=ren,
            audit=bad_audit,
            pixel=pixel,
            gateway_base_url="https://api.example.com/v1",
            api_key="sk-dummy",
            model_id="uih-oa-6.3",
            protocol="openai",
            target_score=90,
        )
    assert crit.available is True
    assert crit.converged is False
    assert crit.overall_score <= 75.0

    refine = build_rsi_refine_prompt(
        round_idx=2,
        rendered_rel_path=".context/v0_render_r1.png",
        diff_rel_path=None,
        audit=bad_audit,
        pixel=pixel,
        critique=crit,
        viewport_w=1920,
        viewport_h=1200,
        target_score=90,
    )
    assert "纵向视口溢出" in refine
    assert "1920×1200" in refine


def test_pixel_fidelity_bright_white_1920x1200_no_float_cancellation(tmp_path: Path):
    """Guard against float32 summed-area-table cancellation on pure-white 1920x1200 UI screens."""
    white = tmp_path / "white.png"
    Image.new("RGB", (1920, 1200), (255, 255, 255)).save(white, format="PNG")
    res = compute_pixel_fidelity(white, white, viewport_w=1920, viewport_h=1200)
    assert res.available is True
    assert res.ssim_score >= 99.9
    assert res.color_sim >= 99.9
    assert res.pixel_score >= 99.9
    assert res.worst_zones == []


def test_exact_black_dominant_hex_and_texture_bbox_snapping(tmp_path: Path):
    """Verify pure #000000 stays #000000 (not #060606) and clipped logo crops expand cleanly."""
    from app.deconstruct import snap_texture_crop_bbox

    im = Image.new("RGB", (400, 200), (0, 0, 0))
    draw = ImageDraw.Draw(im)
    # Bright circular avatar at x=160..210, y=50..100 on pure black
    draw.ellipse((160, 50, 210, 100), fill=(220, 230, 240))
    p = tmp_path / "black_avatar.png"
    im.save(p, format="PNG")

    spec = extract_rich_design_spec(p, viewport_w=400, viewport_h=200)
    assert spec["dominant_palette"][0]["hex"] == "#000000"

    # Simulated VLM box shifted 20px right, slicing through left side of the avatar
    sx, sy, sw, sh = snap_texture_crop_bbox(im, 180, 48, 40, 56)
    assert sx <= 160
    assert sx + sw >= 210


def test_fft_shift_detector_sign_and_directional_diff(tmp_path: Path):
    """Verify FFT shift detector reports exact signed (move_x_px, move_y_px) toward target."""
    ref = tmp_path / "ref_shift.png"
    ren = tmp_path / "ren_shift.png"
    diff_out = tmp_path / "diff_shift.png"

    # Reference has a crisp UI card at x=120..240, y=100..200 inside R1C1 (0..320, 0..300)
    im_ref = Image.new("RGB", (1920, 1200), (234, 234, 234))
    ImageDraw.Draw(im_ref).rectangle((120, 100, 240, 200), fill=(60, 120, 220), outline=(20, 20, 20), width=4)
    im_ref.save(ref, format="PNG")

    # Rendered has the SAME card shifted 16px LEFT and 12px UP (x=104..224, y=88..188)
    im_ren = Image.new("RGB", (1920, 1200), (234, 234, 234))
    ImageDraw.Draw(im_ren).rectangle((104, 88, 224, 188), fill=(60, 120, 220), outline=(20, 20, 20), width=4)
    im_ren.save(ren, format="PNG")

    pix = compute_pixel_fidelity(ref, ren, diff_out_png=diff_out, viewport_w=1920, viewport_h=1200)
    assert diff_out.is_file()
    r1c1 = next(z for z in pix.worst_zones if z["zone"] == "R1C1")
    sh = r1c1.get("suggested_shift_px")
    assert sh is not None
    # Rendered is 16px too far LEFT and 12px too far UP -> must suggest moving RIGHT (+16) and DOWN (+12)
    assert 12 <= sh["move_x_px"] <= 20
    assert 8 <= sh["move_y_px"] <= 16


def test_cv_inspector_blueprint_dom_reconciliation_and_zoom_strips(tmp_path: Path):
    """Verify Reverse-MasterGo CV box extraction, DOM-vs-CV reconciliation, and 1:1 zoom strips."""
    from app.rendering.cv_inspector import (
        extract_cv_layout_blueprint,
        format_cv_blueprint_for_prompt,
        reconcile_dom_vs_cv_boxes,
        render_zoomed_comparison_strips,
    )

    ref = tmp_path / "cv_ref.png"
    ren = tmp_path / "cv_ren.png"
    im = Image.new("RGB", (1920, 1200), (234, 234, 234))
    draw = ImageDraw.Draw(im)
    # Dark topbar + light patient tab
    draw.rectangle((0, 0, 1920, 72), fill=(0, 0, 0))
    draw.rectangle((600, 12, 950, 70), fill=(210, 210, 210))
    # Stacked left inputs
    for idx in range(5):
        y = 180 + idx * 55
        draw.rectangle((144, y, 420, y + 36), fill=(248, 248, 248), outline=(190, 190, 190), width=1)
    # Primary blue CTA button
    draw.rectangle((1670, 1110, 1870, 1160), fill=(22, 132, 240))
    im.save(ref, format="PNG")
    im.save(ren, format="PNG")

    bp = extract_cv_layout_blueprint(ref, viewport_w=1920, viewport_h=1200)
    assert bp["topbar_segments"], "Must detect topbar patient tab"
    assert bp["row_rhythms"], "Must detect 5-row stacked left input rhythm"
    assert bp["row_rhythms"][0]["count"] == 5
    assert abs(bp["row_rhythms"][0]["median_step_y"] - 55.0) <= 2.0

    prompt_txt = format_cv_blueprint_for_prompt(bp)
    assert "CV 逆向标尺精密几何蓝图" in prompt_txt
    assert "步距=55.0px" in prompt_txt

    # Simulated DOM button shifted 10px left and 6px up from target (1670, 1110, 200x50)
    dom_nodes = [{"tag": "button.start", "text": "开始检查", "x": 1660, "y": 1104, "w": 192, "h": 46}]
    mismatches = reconcile_dom_vs_cv_boxes(dom_nodes, bp)
    assert len(mismatches) == 1
    assert 8 <= mismatches[0]["delta"]["dx"] <= 12
    assert 4 <= mismatches[0]["delta"]["dy"] <= 8

    strips = render_zoomed_comparison_strips(
        ref_png=ref,
        rendered_png=ren,
        diff_png=None,
        worst_zones=[{"zone": "R1C1", "score": 82.0, "rect_px": [0, 0, 320, 300]}, {"zone": "R2C1", "score": 80.0, "rect_px": [0, 300, 320, 600]}],
        out_dir=tmp_path / "zooms",
        round_idx=1,
    )
    assert len(strips) == 2
    assert (tmp_path / "zooms" / "v0_zoom_r1_1.png").is_file()
    assert (tmp_path / "zooms" / "v0_zoom_r1_2.png").is_file()


@pytest.mark.asyncio
async def test_layer3_css_micro_calibrator_improves_shifted_html(tmp_path: Path):
    """Verify Layer 3 Playwright coordinate-descent calibrator snaps a shifted control closer to reference."""
    from app.rendering.css_calibrator import run_css_micro_calibration

    ref_png = tmp_path / "cal_ref.png"
    target_html = (
        "<!doctype html><html><head><style>"
        "html,body{margin:0;width:1920px;height:1200px;overflow:hidden;background:#eaeaea;}"
        ".cta{position:absolute;left:400px;top:300px;width:240px;height:60px;background:#1684f0;color:#fff;font-size:18px;border:0;border-radius:8px;}"
        "</style></head><body><button class='cta'>开始检查</button></body></html>"
    )
    shifted_html = target_html.replace("left:400px;top:300px;", "left:392px;top:306px;")
    await render_html_to_png_and_metrics(target_html, ref_png, viewport_w=1920, viewport_h=1200)

    cal = await run_css_micro_calibration(
        inlined_html=shifted_html,
        ref_png=ref_png,
        worst_zones=[{"zone": "R2C2", "rect_px": [320, 300, 640, 600], "score": 82.0}],
        viewport_w=1920,
        viewport_h=1200,
        max_evals=30,
        max_seconds=15.0,
    )
    assert cal.applied is True
    assert cal.after_pixel_score > cal.before_pixel_score
    assert ".cta" in cal.css_block


@pytest.mark.asyncio
async def test_visual_critic_repairs_unescaped_quotes_json_once(tmp_path: Path):
    ref = tmp_path / "ref.png"
    ren = tmp_path / "ren.png"
    _make_structured_png(ref)
    _make_structured_png(ren)
    pixel = compute_pixel_fidelity(ref, ren, viewport_w=960, viewport_h=600)
    ok_audit = RenderAuditResult(available=True, viewport_w=1920, viewport_h=1200, scroll_width=1920, scroll_height=1200, visible_text_len=120)

    broken_resp = MagicMock()
    broken_resp.status_code = 200
    broken_resp.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": '{"fidelity_score": 92, "summary": "按钮"开始检查"位置微偏", "issues": []}',
                }
            }
        ]
    }
    repaired_resp = MagicMock()
    repaired_resp.status_code = 200
    repaired_resp.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "fidelity_score": 92,
                            "layout_score": 91,
                            "color_score": 94,
                            "text_score": 92,
                            "asset_score": 91,
                            "converged": True,
                            "summary": "按钮「开始检查」位置微偏，整体已达标",
                            "issues": [],
                        }
                    ),
                }
            }
        ]
    }
    mock_post = AsyncMock(side_effect=[broken_resp, repaired_resp])
    with patch("app.visual_rsi._post_gateway_messages", new=mock_post):
        crit = await run_visual_critic(
            reference_png=ref,
            rendered_png=ren,
            audit=ok_audit,
            pixel=pixel,
            gateway_base_url="https://api.example.com/v1",
            api_key="sk-dummy",
            model_id="uih-oa-6.3",
            protocol="openai",
            target_score=90,
        )
    assert mock_post.await_count == 2
    assert crit.available is True
    assert crit.fidelity_score == 92.0
    assert crit.converged is True


@pytest.mark.asyncio
async def test_real_headless_browser_render_1920x1200(tmp_path: Path):
    out_png = tmp_path / "smoke_1920x1200.png"
    html = (
        "<!doctype html><html><head><style>"
        "html,body{margin:0;width:1920px;height:1200px;overflow:hidden;background:#0c1424;color:#fff;}"
        "</style></head><body><main><button data-pf-component='scan_btn' data-pf-role='button'>开始检查</button></main></body></html>"
    )
    res = await render_html_to_png_and_metrics(
        html,
        out_png,
        viewport_w=1920,
        viewport_h=1200,
        required_texture_hashes=["a" * 64],
    )
    assert res.available is True, res.error
    assert out_png.is_file()
    assert res.overflow_x is False and res.overflow_y is False
    assert res.control_count == 1
    assert res.missing_texture_hashes == ["a" * 64]
    assert res.hard_constraints_ok is False


def test_run_manager_v0_rsi_y_best_rollback_and_session_hygiene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """End-to-end verify: Round 1 (88%) vs Round 2 regression (65%) rolls back to Round 1 & clears session_id."""
    import io
    import time
    from fastapi.testclient import TestClient
    from app.config import settings
    from app.main import app

    monkeypatch.setattr(settings, "run_timeout_seconds", 1800)
    monkeypatch.setattr(settings, "storage_work_dir", str(tmp_path / "work"))
    monkeypatch.setattr(settings, "storage_nas_dir", str(tmp_path / "nas"))
    monkeypatch.setattr(settings, "require_byok", False)
    monkeypatch.setattr(settings, "llm_api_key", "sk-test-dummy-key")

    calls: list[dict] = []

    class TwoRoundFakeRunner(BaseAgentRunner):
        engine_name = "codex_cli"

        async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
            assert (ctx.viewport_width, ctx.viewport_height) == (1920, 1200)
            idx = len(calls) + 1
            calls.append({"round": idx, "prompt_override": ctx.prompt_override, "session_id": ctx.session_id})
            marker = f"ROUND_{idx}_CONTENT"
            (ctx.project_dir / "index.html").write_text(
                f"<!doctype html><html><body><main><h1>{marker}</h1></main></body></html>",
                encoding="utf-8",
            )
            return f"sess_round_{idx}"

    async def fake_render(html, out_png, **kwargs):
        _make_structured_png(out_png)
        return RenderAuditResult(
            available=True,
            viewport_w=1920,
            viewport_h=1200,
            scroll_width=1920,
            scroll_height=1200,
            visible_text_len=50,
            out_png=str(out_png),
        )

    critic_scores = iter([86.0, 68.0])

    async def fake_critic(**kwargs):
        assert kwargs["target_score"] == 90
        sc = next(critic_scores)
        return VisualCritiqueResult(
            available=True,
            fidelity_score=sc,
            overall_score=sc,
            converged=False,
            summary=f"score {sc}",
            issues=[{"region": "top", "severity": "medium", "detail": "minor", "fix_hint": "tweak"}],
        )

    buf = io.BytesIO()
    Image.new("RGB", (400, 250), (15, 25, 45)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    with patch("app.run_manager.get_agent_runner", return_value=TwoRoundFakeRunner()), patch(
        "app.run_manager.render_html_to_png_and_metrics", side_effect=fake_render
    ), patch("app.run_manager.run_visual_critic", side_effect=fake_critic):
        with TestClient(app) as client:
            assert client.post("/api/auth/login", json={"username": "zhangsan", "password": "123456"}).status_code == 200
            # Configure max_rounds=2 on user harness
            client.put(
                "/api/user/api-key",
                json={"api_key": "sk-user-key-12345678", "harness": {"gen_v0_rsi_max_rounds": 2, "gen_v0_rsi_target_score": 90}},
            )
            proj = client.post("/api/projects", json={"name": "RSI Rollback Test"}).json()
            pid = proj["id"]
            page_id = next(p["id"] for p in proj["pages"] if p["page_type"] == "screen")

            up = client.post(f"/api/projects/{pid}/deconstruct/image", files={"file": ("d.png", png_bytes, "image/png")})
            assert up.status_code == 200
            ref_hash = up.json()["source_hash"]

            run_resp = client.post(
                f"/api/pages/{page_id}/runs",
                json={"prompt": "1:1 还原", "mode": "create", "auto_match_elements": False, "reference_image_hash": ref_hash,
                      "viewport_width": 1440, "viewport_height": 991},
            )
            assert run_resp.status_code == 202
            run_id = run_resp.json()["id"]

            done_row = None
            for _ in range(100):
                rows = client.get(f"/api/pages/{page_id}/runs").json()
                row = next(r for r in rows if r["id"] == run_id)
                if row["status"] != "running":
                    done_row = row
                    break
                time.sleep(0.05)
            assert done_row is not None and done_row["status"] == "success"
            assert done_row["events"][-1]["rsi_stage"].startswith("V1 · ")
            assert len(client.get(f"/api/pages/{page_id}/versions").json()) == 1
            assert len(calls) == 2
            assert calls[0]["prompt_override"] is None
            assert calls[1]["prompt_override"] is not None
            assert calls[1]["session_id"] == "sess_round_1"

            # Final V1 HTML MUST be Round 1 (86% > 68%), and session_id MUST be reset to None!
            prev = client.get(f"/api/pages/{page_id}/versions/1/preview")
            assert "ROUND_1_CONTENT" in prev.text
            assert "ROUND_2_CONTENT" not in prev.text
            proj_after = client.get(f"/api/projects/{pid}").json()
            pg_after = next(p for p in proj_after["pages"] if p["id"] == page_id)
            assert pg_after["session_id"] is None
