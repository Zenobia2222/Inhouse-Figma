"""Assembly workbench HTTP, replay, and admission regressions."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import func, select
from test_mvp_suite import _login_client
from test_mvp_suite import setup_test_env as setup_test_env

from app import llm_gateway
from app.config import settings
from app.database import async_session_factory
from app.models import AssemblySession, ProjectPage, Run
from app.routers.assembly import stream
from app.run_manager import run_manager
from app.services import assembly_discussion as discussion

pytestmark = pytest.mark.asyncio
HTML = '<!doctype html><html><head><title>Assembly</title></head><body><main style="background:linear-gradient(red,blue)"><h1>Original screen {}</h1><button>Continue</button></main></body></html>'


@pytest_asyncio.fixture
async def bench(monkeypatch):
    monkeypatch.setattr(
        "app.run_manager.schedule_ai_commit_suggestion", lambda **kwargs: None
    )
    client = await _login_client("zhangsan")
    try:
        project = (await client.post("/api/projects", json={"name": "Assembly"})).json()
        root = f"/api/projects/{project['id']}"
        first = next(p for p in project["pages"] if p["page_type"] == "screen")
        second = (await client.post(root + "/pages", json={"name": "Second"})).json()
        pages = [first["id"], second["id"]]
        for i, page in enumerate(pages):
            result = await client.post(
                f"/api/pages/{page}/import-html", json={"html": HTML.format(i)}
            )
            assert result.status_code == 201, result.text
        active = root + "/assembly-sessions/active"
        sid = (await client.get(active)).json()["session"]["id"]
        url = f"/api/assembly-sessions/{sid}"
        response = await client.put(url + "/sources", json={"source_page_ids": pages})
        assert response.status_code == 200, response.text
        assert "nas_path" not in response.text and "snapshot_dir" not in response.text
        snaps = response.json()["session"]["source_snapshots"]
        assert not any(s["upstream_changed"] for s in snaps)
        yield SimpleNamespace(
            client=client,
            active=active,
            url=url,
            sid=sid,
            pages=pages,
            root=root,
            pid=project["id"],
            ids=[s["source_instance_id"] for s in snaps],
        )
    finally:
        await asyncio.gather(
            *discussion.tasks, *run_manager._tasks.values(), return_exceptions=True
        )
        await client.aclose()


def reply(text="", calls=()):
    msg = dict(
        role="assistant",
        content=text,
        tool_calls=[
            dict(
                id=str(i),
                type="function",
                function=dict(name=n, arguments=json.dumps(a)),
            )
            for i, (n, a) in enumerate(calls)
        ],
    )
    return httpx.Response(
        200,
        json={"choices": [{"message": msg}]},
        request=httpx.Request("POST", "https://example.test"),
    )


async def send(b, content):
    response = await b.client.post(b.url + "/messages", json={"content": content})
    assert response.status_code == 202, response.text
    await asyncio.gather(*discussion.tasks)
    return (await b.client.get(b.active)).json()


async def ready(b, monkeypatch):
    replies = iter(
        [
            reply(
                calls=[("propose_assembly_plan", dict(title="Demo", entry=b.ids[0]))]
            ),
            reply("请确认"),
        ]
    )

    async def fake(endpoint, headers, body):
        assert endpoint.endswith("/chat/completions")
        return next(replies)

    monkeypatch.setattr(llm_gateway, "post_gateway_messages", fake)
    state = await send(b, "connect")
    assert state["latest_plan"], state
    return state["latest_plan"]


async def test_snapshot_drift_and_preview(bench):
    b = bench
    async with async_session_factory() as db:
        snap = json.loads((await db.get(AssemblySession, b.sid)).source_snapshots_json)[
            0
        ]
        assert "v1_" in snap["nas_path"]
    preview = b.url + f"/sources/{b.ids[0]}/preview"
    original = await b.client.get(preview)
    assert original.status_code == 200 and "data-pf-id" in original.text
    page = f"/api/pages/{b.pages[0]}"
    assert (
        await b.client.post(page + "/import-html", json={"html": HTML.format(2)})
    ).status_code == 201
    assert (await b.client.get(b.active)).json()["session"]["source_snapshots"][0][
        "upstream_changed"
    ]
    for version in (2, 1):
        assert (await b.client.delete(page + f"/versions/{version}")).status_code == 200
    state = (await b.client.get(b.active)).json()
    assert state["session"]["source_snapshots"][0]["upstream_changed"]
    assert len(state["available_sources"]) == 1
    frozen = await b.client.get(preview)
    assert frozen.status_code == 200 and frozen.text == original.text
    assert (await b.client.post(b.root + "/assembly-sessions")).json()["session"][
        "id"
    ] != b.sid


async def test_tools_and_revision(bench, monkeypatch):
    b = bench
    iid = b.ids[0]
    async with async_session_factory() as db:
        directory = Path(
            json.loads((await db.get(AssemblySession, b.sid)).source_snapshots_json)[0][
                "snapshot_dir"
            ]
        )
    (directory / "src").mkdir(exist_ok=True)
    Image.new("RGB", (1800, 20)).save(directory / "src" / "asset.png")
    before = {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}
    replies = iter(
        [
            reply(
                calls=[
                    ("list_source_files", {}),
                    (
                        "read_source_file",
                        dict(source_instance_id=iid, file_path="published.html"),
                    ),
                    ("grep_source_files", dict(pattern="Contin.*")),
                    (
                        "view_source_image",
                        dict(
                            source_instance_id=iid, asset_hash_or_path="src/asset.png"
                        ),
                    ),
                    (
                        "read_source_file",
                        dict(source_instance_id=iid, file_path="../published.html"),
                    ),
                ]
            ),
            reply("去哪个页面？"),
        ]
    )
    seen = []

    async def fake(endpoint, headers, body):
        assert headers["Authorization"].startswith("Bearer sk-test-")
        assert {t["function"]["name"] for t in body["tools"]} == set(discussion.TOOLS)
        seen.append(json.dumps(body))
        return next(replies)

    monkeypatch.setattr(llm_gateway, "post_gateway_messages", fake)
    state = await send(b, "开始")
    assert (
        state["messages"][-1]["content"] == "去哪个页面？" and not state["latest_plan"]
    )
    assert all(
        x in seen[-1]
        for x in ("Invalid arguments", "data:image/png", "1: ", "Continue")
    )
    assert before == {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}
    plan = await ready(b, monkeypatch)
    url = "/api/assembly-plans/" + plan["id"]
    patch = dict(expected_revision=plan["revision"], title="Updated")
    new = (await b.client.patch(url, json=patch)).json()
    assert (
        new["revision"] == plan["revision"] + 1
        and new["plan_hash"] != plan["plan_hash"]
    )
    assert (await b.client.patch(url, json=patch)).status_code == 409
    state = (
        await b.client.put(b.url + "/sources", json={"source_page_ids": b.pages})
    ).json()
    assert state["latest_plan"]["status"] == "superseded"


async def test_replay_releases_db(bench):
    b = bench
    for i in range(260):
        discussion.bus.publish(b.sid, "assistant.delta", delta=i)
    assert len(discussion.bus.history[b.sid]) == 256
    async with async_session_factory() as db:
        response = await stream(
            b.sid, db, SimpleNamespace(ldap_username="zhangsan"), 255, 258
        )
        assert not db.in_transaction()
        assert (await anext(response.body_iterator))["id"] == "259"
        await response.body_iterator.aclose()
        response = await stream(
            b.sid, db, SimpleNamespace(ldap_username="zhangsan"), 259, None
        )
        assert (await anext(response.body_iterator))["id"] == "260"
        await response.body_iterator.aclose()


async def test_turn_exclusion_and_failure(bench, monkeypatch):
    b = bench
    gate = asyncio.Event()

    async def fake(*args):
        await gate.wait()
        return reply(calls=[("list_source_files", {})] * 13)

    monkeypatch.setattr(llm_gateway, "post_gateway_messages", fake)
    try:
        for status in (202, 409):
            assert (
                await b.client.post(b.url + "/messages", json={"content": "test"})
            ).status_code == status
    finally:
        gate.set()
    await asyncio.gather(*discussion.tasks)
    state = (await b.client.get(b.active)).json()
    assert (
        state["messages"][-1]["status"] == "failed"
        and not state["session"]["active_turn_id"]
    )


async def test_atomic_confirm(bench, monkeypatch):
    b = bench
    plan = await ready(b, monkeypatch)
    url = f"/api/assembly-plans/{plan['id']}/confirm"
    data = dict(expected_revision=plan["revision"], idempotency_key="double")

    async def counts():
        async with async_session_factory() as db:
            return (
                await db.scalar(
                    select(func.count())
                    .select_from(ProjectPage)
                    .where(
                        ProjectPage.origin_kind == "assembly",
                        ProjectPage.project_id == b.pid,
                    )
                ),
                await db.scalar(
                    select(func.count()).select_from(Run).where(Run.project_id == b.pid)
                ),
            )

    with monkeypatch.context() as ctx:
        ctx.setattr(settings, "max_concurrent_runs", 0)
        assert (await b.client.post(url, json=data)).status_code == 429
    assert await counts() == (0, 0) and not run_manager.active_slot_count

    async def fake(**kwargs):
        await run_manager._schedule_finish(kwargs["run_id"], "failed", "TEST", "mock")

    monkeypatch.setattr(run_manager, "_execute_run_background", fake)
    results = await asyncio.gather(*(b.client.post(url, json=data) for _ in range(2)))
    assert all(r.status_code == 200 for r in results), [r.text for r in results]
    assert {r.json()["already_confirmed"] for r in results} == {True, False}
    assert len({r.json()["run_id"] for r in results}) == 1
    assert await counts() == (1, 1)


async def test_responses_protocol(bench, monkeypatch):
    b = bench
    monkeypatch.setattr(
        settings, "llm_gateway_base_url", "https://example.test/v1/responses"
    )
    outputs = iter(
        [
            [
                dict(
                    type="function_call",
                    call_id="c1",
                    name="list_source_files",
                    arguments="{}",
                )
            ],
            [
                dict(
                    type="message",
                    role="assistant",
                    content=[dict(type="output_text", text="确认入口？")],
                )
            ],
        ]
    )

    async def fake(endpoint, headers, body):
        assert endpoint.endswith("/v1/responses")
        assert (
            "messages" not in body and body["tools"][0]["name"] == "list_source_files"
        )
        if len(body["input"]) > 2:
            assert (
                body["input"][-1]["call_id"] == "c1"
                and "published.html" in body["input"][-1]["output"]
            )
        return httpx.Response(
            200, json={"output": next(outputs)}, request=httpx.Request("POST", endpoint)
        )

    monkeypatch.setattr(llm_gateway, "post_gateway_messages", fake)
    state = await send(b, "test")
    assert state["messages"][-1]["content"] == "确认入口？"


async def test_dispatch_failure_rolls_back(bench, monkeypatch):
    b = bench
    plan = await ready(b, monkeypatch)

    def fail(*args, **kwargs):
        raise RuntimeError("dispatch failed")

    monkeypatch.setattr("app.run_manager._RunRequest.dispatch", fail)
    with pytest.raises(RuntimeError, match="dispatch failed"):
        await b.client.post(
            f"/api/assembly-plans/{plan['id']}/confirm",
            json={"expected_revision": plan["revision"], "idempotency_key": "failure"},
        )
    state = (await b.client.get(b.active)).json()
    assert (
        state["latest_plan"]["status"] == "ready" and not run_manager.active_slot_count
    )
    async with async_session_factory() as db:
        assert not await db.scalar(
            select(ProjectPage).where(
                ProjectPage.origin_kind == "assembly",
                ProjectPage.project_id == state["session"]["project_id"],
            )
        )
        assert not await db.scalar(
            select(Run).where(Run.project_id == state["session"]["project_id"])
        )


async def test_foreign_owner_and_corrupt_snapshot(bench, monkeypatch):
    b = bench
    plan = await ready(b, monkeypatch)
    url = f"/api/assembly-plans/{plan['id']}"
    confirm = dict(expected_revision=plan["revision"], idempotency_key="corrupt")
    other = await _login_client("lisi")
    try:
        for method, path, body in [
            ("GET", b.active, None),
            ("POST", b.root + "/assembly-sessions", None),
            ("PUT", b.url + "/sources", {"source_page_ids": b.pages}),
            ("GET", b.url + "/sources/" + b.ids[0] + "/preview", None),
            ("POST", b.url + "/messages", {"content": "other"}),
            ("GET", b.url + "/stream", None),
            ("PATCH", url, {"expected_revision": plan["revision"], "title": "other"}),
            ("POST", url + "/confirm", confirm),
        ]:
            assert (await other.request(method, path, json=body)).status_code == 404
    finally:
        await other.aclose()
    async with async_session_factory() as db:
        snapshot = json.loads(
            (await db.get(AssemblySession, b.sid)).source_snapshots_json
        )[0]
    (Path(snapshot["snapshot_dir"]) / "published.html").write_bytes(b"changed")
    assert (await b.client.post(url + "/confirm", json=confirm)).status_code == 409
    assert not run_manager.active_slot_count


async def test_legacy_v1_session_auto_archived_on_active(bench):
    b = bench
    # Simulate an existing v1 draft session missing nas_path and published.html
    async with async_session_factory() as db:
        session = await db.get(AssemblySession, b.sid)
        session.source_snapshots_json = json.dumps(
            [
                {
                    "source_instance_id": "src_01",
                    "page_id": b.pages[0],
                    "name": "legacy",
                    "slug": "legacy",
                    "version_num": 1,
                    "version_id": None,
                    "source_kind": "single_html",
                    "snapshot_dir": "/nonexistent/v1_dir",
                    "content_digest": "a" * 64,
                    "asset_hashes": [],
                }
            ]
        )
        await db.commit()

    res = await b.client.get(b.active)
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["session"]["id"] != b.sid
    assert payload["session"]["source_snapshots"] == []
    assert {s["page_id"] for s in payload["available_sources"]} == set(b.pages)
    async with async_session_factory() as db:
        old = await db.get(AssemblySession, b.sid)
        assert old.status == "archived"
