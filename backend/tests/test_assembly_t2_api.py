import asyncio
import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app import assembly_routes, database, storage
from app.assembly_discussion import discussion, svg_image
from app.auth import get_current_user
from app.config import settings
from app.crypto import encrypt_api_key
from app.main import app
from app.models import AssemblyPlan, Project, ProjectPage, ProjectVersion, Run, UserSetting
from app.run_manager import ConcurrentRunManager
from app.schemas import UserInfo

pytestmark = pytest.mark.asyncio
ACTIVE = "/api/projects/p/assembly-sessions/active"
HASH = "a" * 64


@pytest_asyncio.fixture
async def env(tmp_path, monkeypatch):
    url = f"sqlite+aiosqlite:///{tmp_path / 'assembly.db'}"
    engine = database.create_engine_from_url(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "async_session_factory", factory)
    monkeypatch.setattr(settings, "database_url", url)
    monkeypatch.setattr(settings, "storage_nas_dir", str(tmp_path / "nas"))
    monkeypatch.setattr(settings, "storage_work_dir", str(tmp_path / "work"))
    monkeypatch.setattr(settings, "protoforge_runner_engine", "cc_cli")
    monkeypatch.setattr(settings, "require_byok", False)
    monkeypatch.setattr(settings, "llm_api_key", "mock")
    monkeypatch.setattr(settings, "llm_gateway_base_url", "https://gateway.test/v1")
    manager = ConcurrentRunManager()
    monkeypatch.setattr(assembly_routes, "run_manager", manager)
    monkeypatch.setattr(manager, "_execute_run_background", AsyncMock())
    user = UserInfo(ldap_username="u", display_name="User", auth_mode="mock")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    await database.init_db()
    html = storage.get_nas_version_html_path("u", "p", 1, "src")
    html.parent.mkdir(parents=True)
    html.write_text(f'<button>open</button><img src="./assets/{HASH}.png">')
    Image.new("RGB", (1600, 10)).save(storage.get_nas_element_image_path(HASH))
    async with factory() as db:
        db.add(Project(id="p", owner_ldap="u", name="project"))
        await db.flush()
        db.add(ProjectPage(id="src", project_id="p", name="Home", slug="home", current_version=1,
                           origin_kind="assembly", sort_order=3))
        await db.flush()
        db.add(ProjectVersion(id="v", project_id="p", page_id="src", version_num=1, nas_path=str(html)))
        await db.commit()

    replies, requests, headers = [], [], []

    async def gateway(self, request):
        headers.append(request.headers)
        requests.append((str(request.url), json.loads(request.content)))
        reply = replies.pop(0)
        if isinstance(reply, asyncio.Event):
            await reply.wait()
            reply = replies.pop(0)
        return httpx.Response(200, json=reply)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", gateway)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        initial = (await client.get(ACTIVE)).raise_for_status().json()
        sid = initial["session"]["id"]
        yield SimpleNamespace(client=client, db=factory, html=html, manager=manager, user=user,
                              requests=requests, headers=headers, replies=replies, initial=initial, sid=sid,
                              path=f"/api/assembly-sessions/{sid}")
    await engine.dispose()


async def freeze(env):
    result = await env.client.put(env.path + "/sources", json={"source_page_ids": ["src"]})
    session = result.raise_for_status().json()["session"]
    return session["source_snapshots"][0]["source_instance_id"]


def tool(name, **args):
    return dict(type="tool_use", id=name, name=name, input=args)


def answer(text):
    return {"content": [dict(type="text", text=text)]}


async def turn(env, text="assemble", refs=None):
    response = await env.client.post(env.path + "/messages", json=dict(content=text, references=refs or []))
    turn_id = response.raise_for_status().json()["turn_id"]
    if task := discussion.tasks.get(turn_id):
        await asyncio.wait_for(task, 10)
    state = (await env.client.get(ACTIVE)).raise_for_status().json()
    assert state["messages"][-1]["status"] == "completed", state["messages"][-1]
    assert state["session"]["active_turn_id"] is None
    return state


async def propose(env, instance=None):
    instance = instance or await freeze(env)
    env.replies.extend([{"content": [tool("propose_assembly_plan", title="Home", entry_source=instance)]},
                        answer("确认并生成新页面")])
    return (await turn(env, "出方案"))["latest_plan"]


async def test_active_refresh_archive_and_ownership(env):
    assert env.initial["session"]["status"] == "draft"
    assert env.initial["available_sources"][0]["origin_kind"] == "assembly"
    assert (await env.client.post(env.path + "/messages", json={"content": "test"})).status_code == 409
    old = await freeze(env)
    state = (await env.client.get(ACTIVE)).json()["session"]
    assert not state["source_snapshots"][0]["upstream_changed"]
    env.html.write_text("same version redesign")
    state = (await env.client.get(ACTIVE)).json()["session"]
    assert state["source_snapshots"][0]["upstream_changed"]
    assert old != await freeze(env)
    stale = await env.client.put(env.path + "/sources", json=dict(source_page_ids=[], expected_revision=1))
    assert stale.status_code == 409
    new = (await env.client.post(ACTIVE.removesuffix("/active"))).json()["session"]
    assert new["id"] != env.sid and not new["source_snapshots"]
    assert (await env.client.put(env.path + "/sources", json=dict(source_page_ids=[]))).status_code == 409
    env.user.ldap_username = "other"
    assert (await env.client.get(ACTIVE)).status_code == 404
    assert (await env.client.get(env.path + "/stream")).status_code == 404


async def test_read_only_dialog_and_replay(env):
    instance = await freeze(env)
    original = env.html.read_bytes()
    question = "请问弹窗还是跳转？" * 60
    env.replies.extend([{"content": [
        tool("list_source_files"),
        tool("read_source_file", source_instance_id=instance, file_path="index.html"),
        tool("view_source_image", source_instance_id=instance, asset_hash_or_path=f"./assets/{HASH}.png"),
    ]}, answer(question)])
    ref = dict(sourceInstanceId=instance, pageId="src", pageName="Home", versionNum=1,
               pfId="open", componentName="Button", textHint="open")
    state = await turn(env, refs=[ref])
    assert state["latest_plan"] is None and state["messages"][-1]["content"] == question
    assert len(state["messages"][-1]["tool_trace"]) == 3
    assert json.dumps(ref, sort_keys=True, separators=(",", ":")) in env.requests[0][1]["messages"][0]["content"]
    assert {t["name"] for t in env.requests[0][1]["tools"]} == {
        "list_source_files", "read_source_file", "grep_source_files", "view_source_image", "propose_assembly_plan"}
    results = env.requests[1][1]["messages"][-1]["content"]
    assert "index.html" in results[0]["content"] and "1: <button>" in results[1]["content"]
    assert results[2]["content"][1]["type"] == "image"
    plan = await propose(env, instance)
    assert plan["status"] == "ready" and question == env.requests[2][1]["messages"][1]["content"]
    assert env.html.read_bytes() == original
    async with env.db() as db:
        assert len(list(await db.scalars(select(ProjectPage)))) == 2
        assert await db.scalar(select(Run)) is None
    stream = discussion.bus.subscribe(env.sid, after_seq=1)
    events = []
    async with asyncio.timeout(2):
        async for event in stream:
            events.append(event)
            if event["type"] == "plan.proposed":
                break
    await stream.aclose()
    assert events[0]["seq"] == 2 and events[-1]["plan"] == plan


async def test_tool_errors_and_responses_loop(env, monkeypatch):
    monkeypatch.setattr(settings, "protoforge_runner_engine", "codex_cli")
    monkeypatch.setattr(settings, "require_byok", True)
    async with env.db() as db:
        db.add(UserSetting(user_ldap="u", api_key_encrypted=encrypt_api_key("test-key"),
                           api_key_masked="****", preferred_model="my-model",
                           gateway_base_url="https://custom.test/v1"))
        await db.commit()
    instance = await freeze(env)
    calls = [
        tool("read_source_file", source_instance_id=instance, file_path="../../secret.txt"),
        tool("read_source_file", source_instance_id="bad", file_path="index.html"),
        tool("propose_assembly_plan", title="bad", entry_source=instance, connections=[
            dict(trigger=dict(source_instance_id=instance), target=dict(source_instance_id="bad"), action="go")]),
        tool("grep_source_files", pattern="op.n"),
        tool("view_source_image", source_instance_id=instance, asset_hash_or_path=HASH),
    ]
    env.replies.extend([dict(output=[dict(type="function_call", name=c["name"], call_id=str(i),
                                         arguments=json.dumps(c["input"])) for i, c in enumerate(calls)]),
                        dict(output=[dict(type="message", content=[dict(type="output_text", text="ok")])])])
    assert (await turn(env))["latest_plan"] is None
    url, body = env.requests[-1]
    assert url == "https://custom.test/v1/responses"
    assert body["model"] == "my-model" and env.headers[-1]["authorization"] == "Bearer test-key"
    results = [r["output"] for r in body["input"] if r.get("type") == "function_call_output"]
    assert all(r.startswith("错误") for r in results[:3])
    assert "source_instance_id" in results[2] and "open" in results[3]
    assert results[4][-1]["type"] == "input_image"


async def test_rename_and_invalidate(env):
    plan = await propose(env)
    path = "/api/assembly-plans/" + plan["id"]
    body = dict(title="New", expected_revision=plan["revision"])
    updated = (await env.client.patch(path, json=body)).raise_for_status().json()
    assert updated["plan"]["title"] == "New" and updated["plan_hash"] != plan["plan_hash"]
    assert (await env.client.patch(path, json=body)).status_code == 409
    await freeze(env)
    assert (await env.client.get(ACTIVE)).json()["latest_plan"]["status"] == "superseded"
    assert (await env.client.post(path + "/confirm", json=dict(
        expected_revision=updated["revision"], idempotency_key="old"))).status_code == 409


async def test_sse_cursor_and_live_delivery(env):
    bus = discussion.bus
    for i in range(3):
        bus.publish(env.sid, "assistant.delta", delta=str(i))
    async with env.db() as db:
        response = await assembly_routes.stream(env.sid, db, env.user, after_seq=1, last_event_id=2)
        events = response.body_iterator
        async with asyncio.timeout(2):
            replay = await anext(events)
            assert replay["id"] == "3" and json.loads(replay["data"])["delta"] == "2"
            live = asyncio.create_task(anext(events))
            await asyncio.sleep(0)
            bus.publish("another-session", "turn.failed")
            bus.publish(env.sid, "turn.completed")
            event = await live
            assert event["event"] == "turn.completed" and event["id"] == "4"
        await events.aclose()


@pytest.mark.parametrize("deleted", [True, False])
async def test_atomic_confirm_double_click(env, deleted):
    plan = await propose(env)
    if deleted:
        env.html.unlink()
        async with env.db() as db:
            await db.execute(delete(ProjectPage).where(ProjectPage.id == "src"))
            await db.commit()
    path = "/api/assembly-plans/" + plan["id"] + "/confirm"
    body = dict(expected_revision=plan["revision"], idempotency_key="click")
    responses = await asyncio.gather(*(env.client.post(path, json=body) for _ in range(2)))
    first, replay = sorted([r.raise_for_status().json() for r in responses], key=lambda r: r["already_confirmed"])
    assert not first["already_confirmed"] and replay["already_confirmed"]
    assert first["page_id"] == replay["page_id"] and first["run_id"] == replay["run_id"]
    assert first["page"]["origin_kind"] == "assembly" and first["page"]["page_type"] == "screen"
    if not deleted:
        assert first["page"]["sort_order"] == 4 and first["page"]["slug"] != "home"
    await env.manager._tasks[first["run_id"]]
    snapshot = env.manager._execute_run_background.await_args.kwargs["frozen_snapshots"][0]
    assert "button" in (Path(snapshot["snapshot_dir"]) / "index.html").read_text()
    async with env.db() as db:
        run = (await db.scalars(select(Run))).one()
        assert run.run_kind == "assembly" and run.assembly_plan_id == plan["id"]
        assert len(list(await db.scalars(select(ProjectPage)))) == (2 if deleted else 3)
    body["idempotency_key"] = "other"
    assert (await env.client.post(path, json=body)).status_code == 409


async def test_busy_rollback_and_tamper(env, monkeypatch):
    plan = await propose(env)
    path = "/api/assembly-plans/" + plan["id"] + "/confirm"
    body = dict(expected_revision=plan["revision"], idempotency_key="retry")
    busy = AsyncMock(side_effect=HTTPException(429, "busy"))
    monkeypatch.setattr(env.manager, "prepare_assembly_run_in_tx", busy)
    assert (await env.client.post(path, json=body)).status_code == 429
    async with env.db() as db:
        assert len(list(await db.scalars(select(ProjectPage)))) == 2
        assert await db.scalar(select(Run)) is None
        saved = await db.get(AssemblyPlan, plan["id"])
        assert saved.status == "ready" and saved.idempotency_key is None
        (Path(json.loads(saved.source_snapshots_json)[0]["snapshot_dir"]) / "index.html").write_text("oops")
    assert (await env.client.post(path, json=body)).status_code == 409
    busy.assert_awaited_once()


async def test_one_active_turn(env):
    await freeze(env)
    gate = asyncio.Event()
    env.replies.extend([gate, answer("ok")])
    task = asyncio.create_task(turn(env))
    try:
        async with asyncio.timeout(5):
            while not env.requests:
                await asyncio.sleep(0.01)
        assert (await env.client.post(env.path + "/messages", json=dict(content="second"))).status_code == 409
        assert (await env.client.put(env.path + "/sources", json=dict(source_page_ids=[]))).status_code == 409
    finally:
        gate.set()
        await task


async def test_limit_releases_turn_and_allows_retry(env):
    await freeze(env)
    env.replies.append({"content": [dict(tool("list_source_files"), id=str(i)) for i in range(13)]})
    response = await env.client.post(env.path + "/messages", json={"content": "inspect"})
    turn_id = response.raise_for_status().json()["turn_id"]
    if task := discussion.tasks.get(turn_id):
        await asyncio.wait_for(task, 10)
    state = (await env.client.get(ACTIVE)).json()
    assert state["session"]["active_turn_id"] is None
    assert state["messages"][-1]["status"] == "failed"
    assert len(state["messages"][-1]["tool_trace"]) == 12
    assert discussion.bus.history[env.sid][-1]["type"] == "turn.failed"
    env.replies.append(answer("ok"))
    await turn(env)


async def test_svg_image(tmp_path):
    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        if not Path(playwright.chromium.executable_path).exists() and not Path(
            "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
        ).exists():
            pytest.skip("SVG preview requires Chromium or Edge")
    path = tmp_path / "image.svg"
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="3136" height="20">'
                    '<rect width="100%" height="100%" fill="red"/></svg>')
    blocks = await asyncio.to_thread(svg_image, path)
    with Image.open(io.BytesIO(base64.b64decode(blocks[0]["source"]["data"]))) as image:
        assert image.size == (1568, 10)
        assert image.getpixel((0, 0))[:3] == (255, 0, 0)

