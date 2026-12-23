import time

import pytest

from app.run_manager import _bounded_review, _restore_rsi_files
from app.visual_rsi import (
    PixelFidelityResult, RenderAuditResult, VisualCritiqueResult,
    candidate_rank_key, combine_scores_with_hard_gate, render_html_to_png_and_metrics,
    build_rsi_refine_prompt,
)


def test_unreviewed_pixel_score_cannot_replace_reviewed_candidate():
    audit = RenderAuditResult(visible_text_len=30)
    pixel = PixelFidelityResult(available=True, pixel_score=99)
    args = dict(audit=audit, pixel=pixel, validation_ok=True)
    reviewed = VisualCritiqueResult(available=True, overall_score=86)
    assert candidate_rank_key(**args, critique=reviewed, round_idx=1) > candidate_rank_key(
        **args, critique=None, round_idx=2)
    for score, verdict in [(None, True), (99, False)]:
        assert not combine_scores_with_hard_gate(
            audit=audit, pixel=pixel, critic_fidelity=score, critic_converged=verdict, issues=[]
        )[1]


def test_restore_removes_only_new_generated_files(tmp_path):
    for name in ["styles.css", "index.html", "app.js", "keep.txt"]:
        (tmp_path / name).write_text("new")
    _restore_rsi_files(tmp_path, {"index.html": "old"})
    assert (tmp_path / "index.html").read_text() == "old"
    assert (tmp_path / "keep.txt").is_file()
    assert not (tmp_path / "styles.css").exists()
    assert not (tmp_path / "app.js").exists()


@pytest.mark.asyncio
async def test_review_without_budget_does_not_call_gateway():
    assert await _bounded_review(time.monotonic()) is None


@pytest.mark.asyncio
async def test_render_identifies_double_offset_and_overflow(tmp_path):
    html = """<body style="margin:0">Real page text here
    <div class="panel" style="position:absolute;left:280px;top:10px;width:60px">
      <img class="symbol" data-pf-role="texture" width="20" height="20"
           style="position:absolute;left:280px;top:10px"
           src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==">
    </div></body>"""
    audit = await render_html_to_png_and_metrics(html, tmp_path / "page.png", viewport_w=320, viewport_h=320)
    if not audit.available:
        pytest.skip(audit.error)
    assert audit.overflow_x and audit.invisible_texture_count == 1
    node = next(n for n in audit.layout_issues if n["element"] == "img.symbol")
    assert node["parentOrigin"] == [280, 10] and node["box"][:2] == [560, 20]
    prompt = build_rsi_refine_prompt(round_idx=2, rendered_rel_path="page.png",
                                     diff_rel_path=None, audit=audit, pixel=None, critique=None)
    assert "img.symbol" in prompt and "div.panel" in prompt
