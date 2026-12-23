from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.harness import HarnessSettings, merge_harness, parse_harness
from app.runners import ClaudeCodeCLIRunner, get_agent_runner
from app.runners.base import AgentRunContext


def test_png_output_defaults_match_and_existing_overrides_survive():
    assert parse_harness(None).gen_max_output_tokens == 100000
    assert parse_harness('{"gen_early_stop":false}').gen_max_output_tokens == 100000
    assert AgentRunContext.__dataclass_fields__["max_tokens"].default == 100000
    for chosen in (32768, 48000, 125000, 128000):
        old = parse_harness('{"gen_max_output_tokens":%d}' % chosen)
        assert merge_harness(old, {"gen_early_stop": False}).gen_max_output_tokens == chosen
    with pytest.raises(ValidationError):
        HarnessSettings(gen_max_output_tokens=128001)


def test_new_limits_preserve_other_saved_preferences():
    assert parse_harness(None).gen_v0_rsi_max_rounds == 2
    saved = parse_harness('{"gen_v0_rsi_max_rounds":6,"gen_timeout_seconds":7200,"gen_early_stop":false,"gen_max_output_tokens":48000}')
    assert saved.gen_v0_rsi_max_rounds == 4
    assert saved.gen_timeout_seconds == 3600
    assert not saved.gen_early_stop
    assert saved.gen_max_output_tokens == 48000
    for field, limit in (("gen_v0_rsi_max_rounds", 4), ("gen_timeout_seconds", 3600)):
        assert getattr(merge_harness(saved, {field: limit}), field) == limit
        with pytest.raises(ValidationError):
            merge_harness(saved, {field: limit + 1})


def test_cc_required_never_falls_back_when_cli_is_absent():
    assert Settings.model_fields["ds_static_batch_enabled"].default is False
    with patch("shutil.which", return_value=None):
        assert isinstance(get_agent_runner("cc_required"), ClaudeCodeCLIRunner)


def test_settings_modal_defaults_agree_with_backend():
    src = Path(__file__).resolve().parents[2] / "frontend" / "src" / "components"
    if not src.exists():
        pytest.skip("backend-only installation")
    for name in ("ApiKeyModal.tsx", "PromptConfigModal.tsx"):
        assert f"gen_max_output_tokens: {HarnessSettings().gen_max_output_tokens}," in (src / name).read_text(encoding="utf8")


def test_png_timeout_and_prompt_defaults(monkeypatch):
    from app import harness
    assert Settings.model_fields["run_timeout_seconds"].default == 1800
    assert AgentRunContext.__dataclass_fields__["timeout_seconds"].default == 1800
    monkeypatch.setattr(harness.settings, "run_timeout_seconds", 1800)
    assert parse_harness(None).gen_timeout_seconds == 1800
    assert parse_harness('{"gen_timeout_seconds":600}').gen_timeout_seconds == 600
    src = Path(__file__).resolve().parents[2] / "frontend" / "src" / "components"
    if src.exists():
        for name in ("ApiKeyModal.tsx", "PromptConfigModal.tsx"):
            assert "gen_timeout_seconds: 1800," in (src / name).read_text(encoding="utf8")
        prompt = (src / "PromptConfigModal.tsx").read_text(encoding="utf8").split("DEFAULT_V0_DIRECT_PROMPT =")[1].splitlines()[1]
        assert "纯静态" not in prompt and "键盘" in prompt


def _ctx(tmp_path):
    return AgentRunContext(run_id="r", project_id="p", user_ldap="user", project_dir=tmp_path,
        prompt="create", session_id=None, pending_revert_note=None, baseline_version=0, model_name="deepseek-flash",
        elements_manifest={"reference_image_path":".context/elements/reference_design.png"})


def test_contact_sheet_keeps_duplicate_bindings_and_source_bytes(tmp_path):
    from app.runners.cc_cli import _build_cc_prompt
    from PIL import Image
    ctx = _ctx(tmp_path)
    folder = tmp_path / ".context" / "elements"
    folder.mkdir(parents=True)
    items = []
    sources = {}
    for i in range(3):
        key = str(i)*64
        image = folder / (key+".png")
        Image.new("RGBA", (320+i, 120), (128,0,0,110)).save(image)
        sources[image] = image.read_bytes()
        items.append(dict(element_kind="texture", image_hash=key, name="test",
                          bbox_rel=dict(x_pct=i,y_pct=3,w_pct=15,h_pct=20)))
    ctx.elements_manifest["elements"] = items + [dict(items[1], name="second placement")]
    prompt = _build_cc_prompt(ctx)
    assert "textures_preview.jpg" in prompt
    assert (tmp_path/".context"/"textures_preview.jpg").exists()
    assert prompt.count("./assets/"+("1"*64)+".png") == 2
    assert "second placement" in prompt
    assert all(f.read_bytes() == raw for f,raw in sources.items())


def test_feedback_requires_nonempty_verified_controls():
    from app.run_manager import _controls_verified
    trial = dict(mode="native_controls", status="partial", passed=False, initial_unchanged=True,
                 checks=[dict(id=1,ok=True)], actions=[dict(id=1,kind="press")], explicit_controls=1)
    assert _controls_verified(trial)
    for bad in [dict(checks=[]), dict(actions=[],checks=[],explicit_controls=0), dict(explicit_controls=2),
                dict(initial_unchanged=False), dict(missing=["Search"]), dict(checks=[dict(id=2,ok=True)]),
                dict(checks=[dict(id=1,ok=False)])]:
        assert not _controls_verified(dict(trial,**bad))


@pytest.mark.asyncio
@pytest.mark.parametrize("has_review,explicit",[(False,False),(True,False),(True,True)])
async def test_cc_waits_for_successful_edits(tmp_path, monkeypatch, has_review, explicit):
    import json
    from unittest.mock import AsyncMock, Mock
    from app.runners import cc_cli
    ctx = _ctx(tmp_path)
    ctx.prompt_override = "review"
    monkeypatch.delenv("CLAUDE_CODE_EXTRA_BODY",raising=False)
    if has_review:
        ctx.refine_baseline = ".context/prior.png"
        ctx.session_id = "00000000-0000-0000-0000-000000000001"
    if explicit:
        ctx.thinking_tokens = 8000
    (tmp_path / "index.html").write_text("<body>" + "a"*300 + "</body>")
    seen=[]
    async def frames():
        for index in range(12):
            key = str(index)
            for role,block in [
                ("assistant",dict(type="tool_use",name="Edit",id=key,input={})),
                ("user",dict(type="tool_result",tool_use_id=key,is_error=index==1))
            ]:
                seen.append((role,index))
                yield json.dumps(dict(type=role,message=dict(content=[block]))).encode()
    proc=Mock(stdout=frames(), wait=AsyncMock(return_value=-15))
    proc.stdin.drain=AsyncMock()
    spawn=AsyncMock(return_value=proc)
    monkeypatch.delenv("CLAUDE_CODE_EFFORT_LEVEL",raising=False)
    monkeypatch.setattr(cc_cli.shutil,"which",lambda _: "claude")
    monkeypatch.setattr(cc_cli.asyncio,"create_subprocess_exec",spawn)
    await ClaudeCodeCLIRunner().run(ctx,AsyncMock())
    assert seen[-1] == ("user",10)
    env = spawn.call_args.kwargs["env"]
    assert env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "100000"
    if explicit:
        assert env["MAX_THINKING_TOKENS"] == "8000" and "CLAUDE_CODE_EXTRA_BODY" not in env
    elif has_review:
        assert json.loads(env["CLAUDE_CODE_EXTRA_BODY"]) == {"thinking":{"type":"disabled"}}
    else:
        assert env["CLAUDE_CODE_EFFORT_LEVEL"] == "low"
    proc.terminate.assert_called_once()


@pytest.mark.asyncio
async def test_offline_export_preserves_native_feedback_and_first_frame(tmp_path):
    import io
    import zipfile
    from playwright.async_api import async_playwright
    from app.interaction.action_tests import exercise
    from app.prototype import attach, generate
    from app.run_manager import _controls_verified
    from app.validator import build_offline_export_package, inject_offline_csp, validate_html_artifact
    from app.visual_rsi import discover_chromium_executable

    html = ('<!DOCTYPE html><html><head><title>Demo</title></head><body>'
            '<button type="button">Preferences</button><button disabled>Later</button>'
            '<div role="button" aria-label="Add">+</div><p>Read only</p></body></html>')
    result = await generate(inject_offline_csp(html),720,320,("","","unused",""),joint={"native_only":True})
    assert _controls_verified(result) and len(result["actions"]) == 2
    validated = validate_html_artifact(attach(html,result["actions"]))
    assert validated.ok
    data, mime, _ = build_offline_export_package(validated.normalized_html, "demo", 1)
    assert mime == "application/zip"
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        assert package.testzip() is None
        package.extract("index.html",tmp_path)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=discover_chromium_executable(),args=["--disable-gpu"])
        try:
            page = await browser.new_page(viewport={"width":720,"height":320},offline=True)
            errors = []
            page.on("pageerror",lambda exc: errors.append(str(exc)))
            await page.set_content(html)
            baseline = await page.screenshot()
            await page.goto((tmp_path/"index.html").as_uri())
            assert baseline == await page.screenshot()
            assert await page.locator("[data-pf-action]").count() == 2
            for action in result["actions"]:
                assert await exercise(page,action,result["actions"]) == "press_repeat"
            assert not errors
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_transparent_sibling_only_passes_blank_layout_space():
    from app.prototype import generate
    from app.run_manager import _controls_verified

    html = """<!doctype html><body><main style="position:relative;width:600px;height:120px">
      <button>Preferences</button>
      <div style="position:absolute;inset:0"><button style="float:right">More</button></div>
    </main></body>"""
    result = await generate(html,720,240,("","","unused",""),joint={"native_only":True})
    assert _controls_verified(result) and len(result['actions'])==2, result
    for markup in ('role="dialog" aria-modal="true" style="position:absolute;inset:0"',
                   'style="background:white;position:absolute;inset:0"'):
        blocked = html.replace('style="position:absolute;inset:0"',markup)
        result = await generate(blocked,720,240,("","","unused",""),joint={"native_only":True})
        assert not _controls_verified(result)
        assert [a["label"] for a in result["actions"]] == ["More"]


@pytest.mark.asyncio
@pytest.mark.parametrize("first", [[], [{"type":"text", "text":"{bad"}]])
async def test_extraction_has_one_bounded_recovery(first):
    import io
    from unittest.mock import AsyncMock
    from PIL import Image
    import httpx
    from app.deconstruct import extract_components_via_vision

    png = io.BytesIO()
    Image.new("RGB",(480,240),"white").save(png,format="PNG")
    replies = [httpx.Response(200,json={"content": first}),
               httpx.Response(200,json={"content":[{"type":"text","text":'{"items":[]}'}]})]
    with patch("app.deconstruct._post_gateway_messages",new=AsyncMock(side_effect=replies)) as send:
        items,_,repaired,_ = await extract_components_via_vision(
            png.getvalue(),480,240,"test","https://example.invalid","deepseek-flash")
    assert not items and repaired and send.await_count == 2
    assert send.await_args_list[0].args[-1]['max_tokens'] == 4096
    payload = send.await_args.args[-1]
    assert payload["thinking"] == {"type":"disabled"}
    assert payload["max_tokens"] == 8192
    assert all(m["content"] for m in payload["messages"])
    assert payload["messages"][0]["content"][0]["type"] == "image"
