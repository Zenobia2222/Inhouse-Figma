"""C2.3 integration tests with offline Codex and gateway boundaries."""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from app import commit_suggester, llm_gateway, llm_probe
from app import sfs_manager as sfs
from app.config import settings
from app.database import async_session_factory, init_db
from app.harness import CodexAdapter, FailureCategory, RunResult, UsageStats, telemetry
from app.interaction_doc import OrganizeRequirements, organize_requirements
from app.layers import layer_review
from app.models import Project, ProjectPage, ProjectVersion, SfsRun
from app.storage import get_nas_project_versions_dir, get_project_sfs_dir

SECRET = "private-byok-value"
PROMPT = "private-prompt-marker"
HTML = '<button data-action="save">保存</button><button data-action="closeDialog">关闭</button>'


def test_no_legacy_dispatch():
    assert "cc_cli" not in Path(sfs.__file__).read_text()
    assert "deepseek-" not in Path(layer_review.__file__).read_text()


@pytest_asyncio.fixture
async def version(monkeypatch):
    await init_db()
    monkeypatch.setattr(settings, "require_byok", False)
    user = uuid4().hex
    async with async_session_factory() as db:
        project = Project(name="C23", owner_ldap=user)
        db.add(project)
        await db.flush()
        page = ProjectPage(name="page", project_id=project.id, current_version=1)
        db.add(page)
        await db.flush()
        root = get_nas_project_versions_dir(user, project.id, page_id=page.id)
        entry = root / "v1_old" / "index.html"
        entry.parent.mkdir(parents=True)
        entry.write_text(HTML)
        row = ProjectVersion(
            project_id=project.id,
            page_id=page.id,
            version_num=1,
            run_id="run-c23",
            nas_path=str(entry),
        )
        db.add(row)
        await db.commit()
        yield db, user, page, row


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    ["v12", "zh", "selection", "override", "telemetry_down", "redesign", "bad_order"],
)
async def test_sfs_codex(version, monkeypatch, case):
    db, user, page, row = version
    manager = sfs.SfsManager()
    skill = "zh" if case == "zh" else "v12"
    selection = case == "selection"
    if case == "override":
        override = sfs.get_user_sfs_skill_path(user, skill)
        override.parent.mkdir(parents=True, exist_ok=True)
        override.write_text(
            "---\nallowed-tools: Bash\n---\n# reverse-sfs-v12 custom-marker"
        )
    if case == "redesign":
        lock = sfs.page_version_write_lock

        @asynccontextmanager
        async def switch_path(page_id):
            async with lock(page_id):
                new = Path(row.nas_path).parents[1] / "v1_rnew" / "index.html"
                new.parent.mkdir()
                new.write_text(HTML + "new-version")
                row.nas_path = str(new)
                await db.commit()
                yield

        monkeypatch.setattr(sfs, "page_version_write_lock", switch_path)
    records = Mock()
    if case == "telemetry_down":
        for method in (
            records.record_trace,
            records.record_generation,
            records.record_score,
        ):
            method.side_effect = RuntimeError("unavailable")
    monkeypatch.setattr(sfs, "telemetry", records)
    specs = []

    async def run(self, spec, emit):
        specs.append(spec)
        if selection:
            (spec.workspace_dir / "interactions.json").write_text(
                '[{"module":"文档","element":"保存","action":"点击","result":"保存成功"}]'
            )
        else:
            headings = list(sfs._TOP_LEVEL_ORDER[skill])
            if case == "bad_order":
                headings.reverse()
            (spec.workspace_dir / "SFS-draft.md").write_text(
                "".join(f"# {h}\n" for h in headings) + "save"
            )
        return RunResult(
            True,
            None,
            PROMPT,
            42,
            UsageStats(8, 0, 2),
            FailureCategory.NONE,
            "",
            0,
            "",
            0,
            True,
            1,
        )

    monkeypatch.setattr(CodexAdapter, "run", run)
    job = await manager.start_run(
        db,
        user,
        page,
        "selection" if selection else "version",
        1,
        False,
        PROMPT,
        targets=[{"outer_html": HTML}] if selection else None,
        skill_override=skill,
    )
    await manager.tasks[job.id]
    saved = await db.get(SfsRun, job.id, populate_existing=True)
    assert saved.status == ("failed" if case == "bad_order" else "success"), (
        saved.error_message_safe
    )
    (spec,) = specs
    assert spec.session_policy.mode == "ephemeral" and spec.task_kind == "sfs"
    assert (
        "allowed-tools:" not in spec.prompt
        and "宿主已生成 static-facts.json" in spec.prompt
    )
    assert "禁止执行上传的 HTML/JS" in spec.prompt
    assert "scripts/extract_html_facts.py" not in spec.prompt
    assert ("custom-marker" in spec.prompt) == (case == "override")
    root = get_project_sfs_dir(user, page.project_id, job.id)
    if case == "redesign":
        assert "new-version" in (root / "input/index.html").read_text()
    if selection:
        assert (root / "交互需求文档.md").read_text() == saved.markdown
    elif case == "bad_order":
        assert "章节顺序错误" in saved.error_message_safe
    else:
        assert "未覆盖的交互动作" in saved.markdown
        records.record_score.assert_any_call(job.id, name="action_coverage", value=0.5)
    replay = [m async for m in manager.stream(job.id, after_seq=1)]
    assert (
        replay[-1]["event"] == "done"
        and json.loads(replay[-1]["data"])["status"] == saved.status
    )
    assert json.loads(replay[0]["data"])["seq"] == 2
    assert records.record_trace.call_args.kwargs["name"] == "sfs.run"
    generation = records.record_generation.call_args.kwargs
    assert (
        generation["usage"] == UsageStats(8, 0, 2) and generation["duration_ms"] == 42
    )
    assert generation["failure_category"] == (
        "validation" if case == "bad_order" else "none"
    )
    records.record_score.assert_any_call(job.id, name="ok", value=case != "bad_order")
    assert PROMPT not in str(records.mock_calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_extractor_reaped(tmp_path, monkeypatch, cancel):
    started = asyncio.Event()

    async def hang():
        started.set()
        await asyncio.Future()

    proc = Mock(communicate=hang, wait=AsyncMock())
    launch = AsyncMock(return_value=proc)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    monkeypatch.setattr(sfs, "_FACT_TIMEOUT_SECONDS", 5 if cancel else 0.02)
    task = asyncio.create_task(sfs._extract_facts(tmp_path, tmp_path / "facts"))
    await started.wait()
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(RuntimeError, match="事实提取超时"):
            await task
    assert launch.await_args.args[:2] == (sys.executable, "-I")
    proc.kill.assert_called_once()
    proc.wait.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["uih-oa-6.3", "claude-test"])
@pytest.mark.parametrize("broken", [True, False])
async def test_direct_clients(version, monkeypatch, model, broken):
    db, _, _, row = version
    chat = model == "uih-oa-6.3"
    record = Mock(side_effect=RuntimeError if broken else None)
    monkeypatch.setattr(telemetry, "record_generation", record)
    gateway = "https://example.test/v1"
    requests = []
    outputs = iter(
        [
            "更新保存按钮",
            '[{"title":"保存","summary":"提交","ids":[1]}]',
            '{"changes":[]}',
            "{}",
        ]
    )

    async def post(self, url, headers, json):
        requests.append((url, headers, json))
        text = next(outputs)
        if chat:
            payload = {
                "choices": [{"message": {"content": text}}],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 3,
                    "prompt_tokens_details": {"cached_tokens": 0},
                },
            }
        else:
            payload = {
                "content": [{"type": "text", "text": text}],
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 3,
                    "cache_read_input_tokens": 0,
                },
            }
        payload["usage"]["private"] = SECRET
        return httpx.Response(200, request=httpx.Request("POST", url), json=payload)

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    await commit_suggester.schedule_ai_commit_suggestion(
        version_id=row.id,
        run_id=row.run_id,
        prompt=PROMPT,
        assistant_summary=PROMPT,
        mode="auto",
        gateway_url=gateway,
        model_name=model,
        api_key=SECRET,
    )
    await db.refresh(row)
    assert row.suggested_commit_message == "更新保存按钮"
    body = OrganizeRequirements(
        rules=[dict(control="保存", trigger="点击", detail=PROMPT)]
    )
    sections = await organize_requirements(body, gateway, model, SECRET)
    assert sections[0].ids == [1]
    channel = (gateway, SECRET, model, "auto")
    assert await layer_review.request_json(
        channel, ["private-image"], PROMPT, run_id=row.run_id
    ) == {"changes": []}
    await layer_review.request_json(channel, [], PROMPT)
    assert record.call_count == 3
    for call in record.call_args_list:
        assert call.kwargs["usage"] == UsageStats(10, 0, 3)
        assert call.kwargs["ok"] and call.kwargs["failure_category"] == "none"
    for value in (SECRET, PROMPT, "private-image", gateway):
        assert value not in str(record.mock_calls)
    for url, headers, data in requests:
        assert url == gateway + ("/chat/completions" if chat else "/messages")
        assert headers["Authorization"] == f"Bearer {SECRET}"
    for _, _, data in requests[:2]:
        assert ("system" in data) != chat
        assert data["messages"][0]["role"] == ("system" if chat else "user")
    assert requests[2][2]["messages"][0]["content"][0]["type"] == (
        "image_url" if chat else "image"
    )


@pytest.mark.asyncio
async def test_direct_failure(monkeypatch):
    record = Mock()
    monkeypatch.setattr(telemetry, "record_generation", record)
    response = httpx.Response(
        429, request=httpx.Request("POST", "https://test"), text=SECRET
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", AsyncMock(return_value=response))
    with pytest.raises(httpx.HTTPStatusError):
        await layer_review.request_json(
            ("https://test", SECRET, "gpt-test", "auto"), [], PROMPT, run_id="run"
        )
    assert record.call_args.kwargs["failure_category"] == "rate_limit"
    assert SECRET not in str(record.mock_calls)
    assert (
        llm_gateway.extract_usage(
            {"usage": {"input_tokens": True, "output_tokens": -1}}
        )
        == UsageStats()
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("protocol", ["auto", "anthropic", "openai", "responses"])
async def test_probe(monkeypatch, protocol):
    payload = {
        "output_text": "ok",
        "content": [{"text": "ok"}],
        "choices": [{"message": {"content": "ok"}}],
    }
    post = AsyncMock(return_value=httpx.Response(200, json=payload))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    ok, _, used, reply = await llm_probe.ping_model(
        "https://test/v1", SECRET, "uih-oa-6.3", protocol
    )
    assert (
        ok and reply == "ok" and used == ("openai" if protocol == "auto" else protocol)
    )
    assert ("input" in post.await_args.kwargs["json"]) == (protocol == "responses")


@pytest.mark.asyncio
async def test_probe_auto_fallback_and_redaction(monkeypatch):
    post = AsyncMock(
        side_effect=[
            httpx.Response(404, text=SECRET),
            httpx.Response(401, text=SECRET),
        ]
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    ok, _, used, reply = await llm_probe.ping_model(
        "https://test", SECRET, "gpt-example"
    )
    assert not ok and used == "anthropic" and SECRET not in reply
    assert [call.args[0] for call in post.await_args_list] == [
        "https://test/v1/chat/completions",
        "https://test/v1/messages",
    ]


@pytest.mark.asyncio
async def test_profile_thinking_and_invalid_response(monkeypatch):
    record = Mock()
    monkeypatch.setattr(telemetry, "record_generation", record)
    post = AsyncMock(
        return_value=httpx.Response(
            200,
            request=httpx.Request("POST", "https://test"),
            json={
                "choices": [{"message": {"content": None}}],
                "usage": {"completion_tokens": 0},
            },
        )
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(ValueError, match="对话内容"):
        await layer_review.request_json(
            ("https://test", SECRET, "deepseek-flash", "auto"), [], PROMPT, run_id="run"
        )
    assert post.await_args.kwargs["json"]["thinking"] == {"type": "disabled"}
    assert record.call_args.kwargs["failure_category"] == "invalid_response"
    assert record.call_args.kwargs["usage"].output_tokens == 0
