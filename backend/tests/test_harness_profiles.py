"""Regression coverage for shared business prompts and lightweight gateway calls."""

from __future__ import annotations

import ast
import re
from dataclasses import replace
from pathlib import Path
from typing import get_args
from unittest.mock import AsyncMock

import httpx
import pytest

from app import harness, llm_gateway
from app.runners.base import AgentRunContext
from app.sfs_manager import SFS_FROZEN_CONTRACT


@pytest.fixture
def ctx(tmp_path: Path) -> AgentRunContext:
    return AgentRunContext(
        run_id="test",
        project_id="p",
        user_ldap="user",
        project_dir=tmp_path,
        prompt="还原页面",
        session_id=None,
        baseline_version=0,
        pending_revert_note=None,
        elements_manifest={"reference_image_path": "ref.png"},
    )


@pytest.mark.parametrize("kind", get_args(harness.TaskKind))
def test_stable_profile(kind):
    assert len(harness.TASK_PROFILES) == len(get_args(harness.TaskKind)) == 9
    profile = harness.resolve_task_profile(kind)
    assert profile.task_kind == kind
    first = profile.compile("first-turn-input")
    second = profile.compile("second-turn-input")
    assert first.stable_prefix == second.stable_prefix == profile.stable_prefix
    assert first.stable_prefix.endswith("\n\n")
    assert first.full_text == first.stable_prefix + "first-turn-input"
    assert second.dynamic_suffix == "second-turn-input"
    assert first.content_hash == second.content_hash == profile.compile("").content_hash
    assert replace(first, stable_prefix="changed").content_hash != first.content_hash
    assert replace(first, template_version="next").content_hash != first.content_hash


def test_business_contracts():
    flow = harness.TASK_PROFILES["flow"].stable_prefix
    assert harness.MULTI_SCREEN_RUNTIME_PROTOCOL in flow
    for token in (
        ".pf-page-<slug>",
        ".context/source_pages/<slug>/",
        "重复 ID",
        "data-pf-logic",
        "不要复制或重建单页的 data-pf-runtime",
        "导航、返回",
        "保留未选页面",
    ):
        assert token in flow
    mg = harness.TASK_PROFILES["mastergo"].stable_prefix
    for token in (
        ".context/mastergo/index.json",
        "sections/chunk_*.json",
        "section_chunks",
        "node_id",
    ):
        assert token in mg
    assert SFS_FROZEN_CONTRACT in harness.TASK_PROFILES["sfs"].stable_prefix
    assert (
        harness.DC_CONTRACT_PROMPT in harness.TASK_PROFILES["deconstruct"].stable_prefix
    )


def test_display_tracks_runtime(ctx):
    display = harness.render_codex_frozen_contract()
    assert display == harness.CODEX_FROZEN_PROMPT_CONTRACT
    prompt = harness.build_minimal_codex_prompt(ctx, [])
    assert "4 条" in display
    for text in (display, prompt):
        assert re.findall(r"^(\d+)\. ", text, re.M) == ["1", "2", "3", "4"]
    for line in prompt.splitlines():
        if line.startswith(("2. ", "4. ")):
            assert line in display
    assert "干净目录" in prompt and "mastergo" not in prompt
    assert prompt.endswith(ctx.prompt)


@pytest.mark.parametrize("mode", ["create", "auto", "redesign"])
@pytest.mark.parametrize(
    "manifest",
    [
        {"reference_images": ["one"]},
        {"reference_image_path": "ref.png"},
        {"elements": [{"source": "private_crop"}]},
    ],
)
def test_reconstruction(ctx, mode, manifest):
    task = replace(ctx, mode=mode, elements_manifest=manifest)
    assert harness.is_design_reconstruction(task)
    assert harness.is_v0_static_reconstruction(task)
    assert harness.should_run_visual_rsi(task, 1)
    assert not harness.should_run_visual_rsi(task, 0)
    assert harness.should_verify_interactions(task)
    assert not harness.is_branch_integration(task)


@pytest.mark.parametrize(
    "overrides,flow",
    [
        ({"page_type": "flow"}, True),
        ({"generation_mode": "multi_screen"}, True),
        ({"mastergo_bundle_id": "bundle"}, False),
        ({"task_kind": "sfs"}, False),
        ({"elements_manifest": {}}, False),
        ({"mode": "revise"}, False),
        ({"baseline_version": 2, "mode": "redesign"}, False),
    ],
)
def test_non_static_tasks(ctx, overrides, flow):
    task = replace(ctx, **overrides)
    assert harness.is_flow_task(task) is flow
    assert not harness.is_v0_static_reconstruction(task)
    assert not harness.should_run_visual_rsi(task, 2)
    assert not harness.should_verify_interactions(task)
    assert not harness.is_branch_integration(task)


@pytest.mark.parametrize("mode", ["revise", "auto"])
def test_local_branch(ctx, mode):
    task = replace(ctx, mode=mode, baseline_version=3)
    assert harness.is_branch_integration(task)
    assert not harness.is_v0_static_reconstruction(task)
    for change in (
        {"page_type": "flow"},
        {"task_kind": "sfs"},
        {"mastergo_bundle_id": "mg"},
        {"elements_manifest": {"elements": [{"source": "private_crop"}]}},
    ):
        assert not harness.is_branch_integration(replace(task, **change))


@pytest.mark.parametrize(
    "prompt", ["仅静态", "无需交互", "STATIC ONLY", "no JavaScript"]
)
def test_static_only(ctx, prompt):
    task = replace(ctx, prompt=prompt)
    assert not harness.should_verify_interactions(task)
    assert harness.should_run_visual_rsi(task, 2)


@pytest.mark.parametrize(
    "protocol,path", [("openai", "chat/completions"), ("anthropic", "messages")]
)
def test_endpoints(protocol, path):
    assert llm_gateway.is_openai_chat(protocol) == (protocol == "openai")
    assert not llm_gateway.is_openai_chat("openai-responses")
    for suffix in ("", "/v1", "/v1/messages", "/v1/chat/completions"):
        assert (
            llm_gateway.normalize_messages_endpoint(
                f" https://example.test{suffix}/ ", protocol
            )
            == f"https://example.test/v1/{path}"
        )
    with pytest.raises(ValueError, match="网关地址"):
        llm_gateway.normalize_messages_endpoint(" ")


def test_gateway_payloads():
    blocks = [
        {"type": "text", "text": "a"},
        {"type": "image"},
        {"type": "text", "text": "b"},
    ]
    assert llm_gateway.extract_anthropic_text({"content": blocks}) == "a\nb"
    assert (
        llm_gateway.extract_chat_completion_text({"completion": "legacy"}) == "legacy"
    )
    for content, expected in [(blocks, "a\nb"), ("text", "text")]:
        assert (
            llm_gateway.extract_chat_completion_text(
                {"choices": [{"message": {"content": content}}]}
            )
            == expected
        )
    assert llm_gateway.strip_json_fences('before ```JSON\n{"x":2}\n```') == '{"x":2}'
    assert llm_gateway.strip_json_fences("before {} after") == "{}"
    assert llm_gateway.strip_json_fences("bad") == "bad"
    error = llm_gateway.gateway_error(
        httpx.Response(500, text="Bearer secret0123456789")
    )
    assert "secret" not in error


@pytest.mark.asyncio
async def test_gateway_transport_errors(monkeypatch):
    post = AsyncMock(side_effect=httpx.ReadTimeout("timeout"))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(httpx.ReadTimeout):
        await llm_gateway.post_gateway_messages("https://example.test", {}, {"test": 1})
    post.assert_awaited_once_with("https://example.test", headers={}, json={"test": 1})


@pytest.mark.parametrize(
    "path,blocked",
    [
        ("routers/settings.py", "app.runners"),
        ("visual_rsi.py", "app.deconstruct"),
        ("harness/profiles.py", "app.runners"),
        ("rendering/static_geometry.py", "app.runners"),
    ],
)
def test_import_boundaries(path, blocked):
    source = (Path(__file__).parents[1] / "app" / path).read_text(encoding="utf8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith(blocked)
        elif isinstance(node, ast.Import):
            assert all(not item.name.startswith(blocked) for item in node.names)
