import pytest
from app.visual_rsi import (
    RenderAuditResult,
    PixelFidelityResult,
    VisualCritiqueResult,
    combine_scores_with_hard_gate,
    candidate_rank_key,
    render_html_to_png_and_metrics,
)
from app.run_manager import _restore_rsi_files


def test_verified_pass_and_selection():
    audit = RenderAuditResult(visible_text_len=20)
    pixel = PixelFidelityResult(available=True, pixel_score=91)
    inputs = dict(audit=audit, pixel=pixel, critic_fidelity=91, critic_converged=True, issues=[], target_score=90)
    assert combine_scores_with_hard_gate(**inputs)[1]
    for change in (dict(critic_converged=False), dict(critic_fidelity=None), dict(target_score=92),
                   dict(audit=RenderAuditResult(available=False)), dict(pixel=PixelFidelityResult(available=False))):
        assert not combine_scores_with_hard_gate(**{**inputs, **change})[1]

    def rank(score, ok):
        crit = VisualCritiqueResult(available=True, overall_score=score, converged=ok)
        return candidate_rank_key(validation_ok=True, audit=audit, pixel=pixel, critique=crit, round_idx=1)

    assert rank(90, True) > rank(91, False)
    assert not RenderAuditResult(available=False).hard_constraints_ok
    assert not combine_scores_with_hard_gate(
        pixel=PixelFidelityResult(available=False),
        audit=audit,
        critic_fidelity=99,
        critic_converged=True,
        issues=[],
    )[1]


def test_selected_snapshot(tmp_path):
    (tmp_path / "styles.css").write_text("stale")
    _restore_rsi_files(tmp_path, {"index.html": "winner"})
    assert not (tmp_path / "styles.css").exists()
    assert (tmp_path / "index.html").read_text() == "winner"


@pytest.mark.asyncio
async def test_hidden_texture(tmp_path):
    html = """<main>Sample content here</main><div style="opacity:0">
    <img data-pf-role="texture" width="50" height="50"
    src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="></div>"""
    audit = await render_html_to_png_and_metrics(html, tmp_path / "screen.png")
    if not audit.available:
        pytest.skip(audit.error)
    assert audit.invisible_texture_count == 1
    assert not audit.hard_constraints_ok
