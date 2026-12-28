"""Offline lifecycle, isolation, streaming, and process cleanup checks for deconstruction."""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import sys
from contextlib import aclosing, contextmanager
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.crypto import encrypt_api_key
from app.database import async_session_factory, engine, init_db
from app.deconstruct_manager import deconstruct_manager as manager
from app.main import app
from app.models import DeconstructJob, DeconstructJobEvent, SharedElement, UserSetting
from app.routers import deconstruct
from app.schemas import DeconstructExtractOut

STUB = """
import json, os, sys, time
from pathlib import Path
base = Path(__file__).parent
sys.stdin.read()
def emit(kind, **kwargs):
    print(json.dumps(dict(type=kind, **kwargs)), flush=True)
emit("thread.started", thread_id="stub")
emit("item.started", item=dict(type="command_execution", command=os.environ["OPENAI_API_KEY"]))
(base/"capture").write_text(json.dumps([os.getpid(), str(Path.cwd()), os.environ["CODEX_HOME"]]))
for _ in range(1500):
    if (base/"release").exists():
        break
    time.sleep(.01)
emit("item.completed", item=dict(type="command_execution"))
items = json.loads((base/"items").read_text())
result = dict(coordinate_space="source_pixels", width=200, height=100, items=items)
Path("result.json").write_text(json.dumps(result))
emit("turn.completed", usage=dict(input_tokens=1, output_tokens=1))
"""


async def login(client, username):
    response = await client.post("/api/auth/login", json={"username": username, "password": "123456"})
    assert response.status_code == 200


@pytest_asyncio.fixture
async def api(tmp_path, monkeypatch):
    binary = tmp_path / "codex"
    binary.write_text("#!" + sys.executable + "\n" + STUB)
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "items").write_text("[]")
    await init_db()
    async with async_session_factory() as db:
        original = await db.get(UserSetting, "zhangsan")
        if not original:
            db.add(
                UserSetting(
                    user_ldap="zhangsan",
                    api_key_encrypted=encrypt_api_key("stub-secret"),
                    api_key_masked="***",
                )
            )
            await db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await login(client, "zhangsan")
        pid = (await client.post("/api/projects", json={"name": "C32"})).json()["id"]
        project = f"/api/projects/{pid}"
        buf = io.BytesIO()
        Image.new("RGB", (200, 100), "navy").save(buf, "PNG")
        image = await client.post(
            project + "/deconstruct/image", files={"file": ("stub.png", buf.getvalue())}
        )
        try:
            yield client, project, {"source_hash": image.json()["source_hash"]}
        finally:
            (tmp_path / "release").touch()
            for job_id in list(manager.tasks):
                await manager.cancel_job("zhangsan", pid, job_id)
            await client.delete(project)
            async with async_session_factory() as db:
                if not original:
                    await db.delete(await db.get(UserSetting, "zhangsan"))
                    await db.commit()
            await engine.dispose()


async def start(api, tmp_path):
    client, project, body = api
    jobs = project + "/deconstruct/jobs"
    response = await client.post(jobs, json=body)
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["status"] == "running" and job["result"] is None
    url = jobs + "/" + job["id"]
    async with asyncio.timeout(10):
        while not (tmp_path / "capture").exists() or (await client.get(url)).json()["last_seq"] < 2:
            await asyncio.sleep(0.01)
    return url


@contextmanager
def pool_probe():
    counts = [0, 0]

    def checkout(*args):
        counts[0] += 1

    def checkin(*args):
        counts[1] += 1

    event.listen(engine.sync_engine, "checkout", checkout)
    event.listen(engine.sync_engine, "checkin", checkin)
    try:
        yield counts
    finally:
        event.remove(engine.sync_engine, "checkout", checkout)
        event.remove(engine.sync_engine, "checkin", checkin)


def events(response):
    assert response.status_code == 200
    assert "stub-secret" not in response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


@pytest.mark.asyncio
async def test_idle_streams_live_progress_disconnect_and_replay(api, tmp_path):
    client, _, _ = api
    url = await start(api, tmp_path)
    job_id = url.split("/")[-1]
    async with aclosing(manager.stream(job_id)) as stream:
        assert (await anext(stream))["event"] == "trace"
    assert (await client.get(url)).json()["status"] == "running"
    with pool_probe() as counts:
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            streams = [group.create_task(client.get(url + "/stream?afterSeq=0")) for _ in range(4)]
            while len(manager._listeners.get(job_id, ())) < 4 or counts[0] < 8 or counts[0] != counts[1]:
                await asyncio.sleep(0.01)
            assert all(not task.done() for task in streams)
            assert counts[0] - counts[1] == 0
            print(f"deconstruct: subscribers=4, checkout={counts[0]}, checkin={counts[1]}, active=0")
            (tmp_path / "release").touch()
    for task in streams:
        rows = events(task.result())
        assert [r["seq"] for r in rows] == [1, 2, 3, 4, 5]
        assert rows[-1]["status"] == "success"
        assert task.result().text.count("event: done") == 1
    for alias in ("after_seq", "afterSeq"):
        assert events(await client.get(url + f"/stream?{alias}=2")) == rows[2:]
    assert events(await client.get(url + "/stream?afterSeq=5")) == []
    job = (await client.get(url)).json()
    assert job["status"] == "success" and job["last_seq"] == 5
    assert DeconstructExtractOut.model_validate(job["result"]).items == []


@pytest.mark.asyncio
async def test_revalidate_bindings_at_commit(api, tmp_path):
    client, _, _ = api
    async with async_session_factory() as db:
        elements = [
            SharedElement(
                name=name,
                description="",
                creator_ldap="zhangsan",
                element_kind="control",
                image_hash=("b" if name == "live" else "c") * 64,
                nas_image_path="stub",
            )
            for name in ("live", "old")
        ]
        db.add_all(elements)
        await db.commit()
        live, old = elements
        try:
            items = [
                dict(name=key, matched_element_id=key, bbox=[60 * x, 0, 60 * x + 45, 60])
                for x, key in enumerate([live.id, old.id, "invalid"])
            ]
            (tmp_path / "items").write_text(json.dumps(items))
            url = await start(api, tmp_path)
            old.is_deleted = True
            await db.commit()
            (tmp_path / "release").touch()
            assert events(await client.get(url + "/stream"))[-1]["status"] == "success"
            result = DeconstructExtractOut.model_validate((await client.get(url)).json()["result"])
            assert [item.matched_element_id for item in result.items] == [live.id, None, None]
            assert result.items[0].matched_element_kind == "control"
        finally:
            for el in elements:
                await db.delete(el)
            await db.commit()


@pytest.mark.asyncio
async def test_authorization_capacity_cancel_and_delete(api, tmp_path, monkeypatch):
    client, project, body = api
    monkeypatch.setattr(settings, "max_concurrent_runs", 1)
    url = await start(api, tmp_path)
    pid, root, home = json.loads((tmp_path / "capture").read_text())
    assert (await client.delete(project)).status_code == 409
    assert (await client.post(project + "/deconstruct/jobs", json=body)).status_code == 429
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as other:
        await login(other, "lisi")
        for method, suffix in [("GET", ""), ("GET", "/stream"), ("POST", "/cancel")]:
            assert (await other.request(method, url + suffix)).status_code in (403, 404)
        assert (await other.post(project + "/deconstruct/jobs", json=body)).status_code == 404
    for response in await asyncio.gather(client.post(url + "/cancel"), client.post(url + "/cancel")):
        assert response.json()["status"] == "cancelled"
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert not Path(root).exists() and not Path(home).exists()
    assert events(await client.get(url + "/stream"))[-1]["status"] == "cancelled"
    assert (await client.delete(project)).status_code == 200
    async with async_session_factory() as db:
        assert not await db.get(DeconstructJob, url.split("/")[-1])
        assert not await db.scalar(
            select(DeconstructJobEvent).where(DeconstructJobEvent.job_id == url.split("/")[-1])
        )


@pytest.mark.asyncio
async def test_uncertain_start_and_restart(api, monkeypatch):
    client, project, body = api
    original = AsyncSession.commit

    async def commit(self):
        starting = any(isinstance(row, DeconstructJob) for row in self.new)
        await original(self)
        if starting:
            raise RuntimeError("after commit")

    monkeypatch.setattr(AsyncSession, "commit", commit)
    with pytest.raises(RuntimeError, match="after commit"):
        await client.post(project + "/deconstruct/jobs", json=body)
    monkeypatch.setattr(AsyncSession, "commit", original)
    async with async_session_factory() as db:
        pid = project.split("/")[-1]
        job = (await db.scalars(select(DeconstructJob).where(DeconstructJob.project_id == pid))).one()
        assert job.status == "failed" and job.error_code == "START_FAILED"
        orphan = DeconstructJob(project_id=pid, owner_ldap="zhangsan", model="stub", **body)
        db.add(orphan)
        await db.commit()
    await manager.recover_orphaned_jobs()
    url = project + "/deconstruct/jobs/" + orphan.id
    job = (await client.get(url)).json()
    assert job["status"] == "failed" and job["error_code"] == "SERVER_RESTART"
    assert events(await client.get(url + "/stream"))[-1]["error_code"] == "SERVER_RESTART"


@pytest.mark.asyncio
async def test_sync_releases_session(api, monkeypatch):
    client, project, body = api
    with pool_probe() as counts:

        async def vision(**kwargs):
            assert counts[0] == counts[1] > 0
            return [], 12, True, ["compat"]

        monkeypatch.setattr(deconstruct, "extract_components_via_vision", vision)
        response = await client.post(project + "/deconstruct/extract", json=body)
    result = DeconstructExtractOut.model_validate(response.json())
    assert result.repaired and result.latency_ms == 12 and result.warnings == ["compat"]


def test_nginx_streams():
    config = (Path(__file__).resolve().parents[2] / "deploy/nginx.conf").read_text()
    pattern, block = re.search(r"location ~ (\S+) \{([^}]+)\}", config).groups()
    for path in ("runs/r", "sfs-runs/s", "projects/p/deconstruct/jobs/j"):
        assert re.fullmatch(pattern, f"/api/{path}/stream")
    for directive in (
        "proxy_buffering off",
        "proxy_cache off",
        "chunked_transfer_encoding off",
        "proxy_read_timeout 3600s",
        "add_header X-Accel-Buffering no",
    ):
        assert directive + ";" in block


@pytest.mark.asyncio
async def test_terminal_retry_and_telemetry_failure(api, tmp_path, monkeypatch):
    from app.harness import telemetry

    client, _, _ = api
    url = await start(api, tmp_path)
    original = AsyncSession.commit
    attempts = 0
    traces = []

    async def commit(self):
        nonlocal attempts
        if any(isinstance(row, DeconstructJobEvent) and row.card_type == "done" for row in self.new):
            attempts += 1
            if attempts == 1:
                raise RuntimeError("transient write failure")
        await original(self)

    def unavailable(job_id, **kwargs):
        traces.append((job_id, kwargs["name"]))
        raise RuntimeError("offline")

    monkeypatch.setattr(AsyncSession, "commit", commit)
    monkeypatch.setattr(telemetry, "record_trace", unavailable)
    (tmp_path / "release").touch()
    async with asyncio.timeout(10):
        rows = events(await client.get(url + "/stream"))
    assert rows[-1]["status"] == "success" and attempts == 2
    assert traces == [(url.split("/")[-1], "deconstruct.job")]
    assert (await client.get(url)).json()["status"] == "success"


@pytest.mark.asyncio
async def test_task_creation_failure(api, monkeypatch):
    client, project, body = api
    create = asyncio.create_task

    def reject_job(coro, **kwargs):
        if coro.cr_code.co_qualname == "DeconstructManager._run":
            raise RuntimeError("launch failed")
        return create(coro, **kwargs)

    monkeypatch.setattr(asyncio, "create_task", reject_job)
    with pytest.raises(RuntimeError, match="launch failed"):
        await client.post(project + "/deconstruct/jobs", json=body)
    async with async_session_factory() as db:
        job = (
            await db.scalars(
                select(DeconstructJob).where(DeconstructJob.project_id == project.split("/")[-1])
            )
        ).one()
        assert job.status == "failed" and job.error_code == "START_FAILED"


@pytest.mark.asyncio
async def test_cancel_during_finish(api, tmp_path, monkeypatch):
    client, _, _ = api
    url = await start(api, tmp_path)
    job_id = url.split("/")[-1]
    committing = asyncio.Event()
    original = AsyncSession.commit

    async def commit(self):
        if any(isinstance(row, DeconstructJobEvent) and row.card_type == "done" for row in self.new):
            committing.set()
            async with asyncio.timeout(5):
                while job_id not in manager._cancelled:
                    await asyncio.sleep(0.01)
        await original(self)

    monkeypatch.setattr(AsyncSession, "commit", commit)
    (tmp_path / "release").touch()
    async with asyncio.timeout(10):
        await committing.wait()
        response = await client.post(url + "/cancel")
    assert response.json()["status"] == "success"
    assert job_id not in manager._cancelled
