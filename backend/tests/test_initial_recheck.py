"""Native controls must preserve a stable first frame, including after a cold paint."""
import pytest
from playwright.async_api import Page

from app.prototype import generate


async def inspect_native(styles=""):
    return await generate(
        f"<html><style>{styles}</style><body><button>More</button></body></html>",
        480,
        340,
        ("", "", "test", ""),
        joint={"native_only": True},
    )


@pytest.mark.asyncio
async def test_stable_first_frame_needs_no_retry():
    report = await inspect_native()
    assert report["actions"] and report["initial_unchanged"]
    assert "initial_recheck" not in report


@pytest.mark.asyncio
async def test_real_visual_change_cannot_pass():
    report = await inspect_native("button[data-pf-action] { transform: translateX(60px) }")
    assert not report["actions"]
    assert not report["initial_recheck"]["stable"]


@pytest.mark.asyncio
@pytest.mark.parametrize("changed_frames,accepted", [({1}, True), ({2}, False), ({1, 4}, False)])
async def test_cold_paint_needs_three_matching_frames(monkeypatch, changed_frames, accepted):
    original = Page.screenshot
    frames = []

    async def sample(page, **kwargs):
        frames.append(len(frames) + 1)
        data = await original(page, **kwargs)
        # Diagnostic only. Introduce a differing byte stream in this unit test.
        return data + b"unstable" if len(frames) in changed_frames else data

    monkeypatch.setattr(Page, "screenshot", sample)
    report = await inspect_native()
    assert report["initial_recheck"]["stable"] is accepted
    assert bool(report["actions"]) is accepted
    # A mismatch at the first comparison short-circuits the fourth capture.
    assert len(frames) == (3 if changed_frames == {2} else 4)
