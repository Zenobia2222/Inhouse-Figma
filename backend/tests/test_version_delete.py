import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select

from test_mvp_suite import _login_client, async_session_factory
from test_mvp_suite import setup_test_env as setup_test_env  # Register autouse fixture.
from app.models import ProjectPage, Run, SfsRun
from app.run_manager import _RunExecution, _RunRequest
from app.services.version_write_service import page_version_write_lock
from app.sfs_manager import sfs_manager

pytestmark = pytest.mark.asyncio
HTML = "<!doctype html><html><head><title>Demo</title></head><body><main><h1>Version history example</h1><button>Open previous revision</button></main></body></html>"


async def import_version(client, page):
    response = await client.post(f"{page}/import-html", json={"html": HTML})
    assert response.status_code == 201, response.text
    return response.json()["version"]["version_num"]


@pytest_asyncio.fixture
async def history():
    client = await _login_client("zhangsan")
    try:
        project = (await client.post("/api/projects", json={"name": "Version deletion"})).json()
        screen = next(pg for pg in project["pages"] if pg["page_type"] == "screen")
        page = f"/api/pages/{screen['id']}"
        for number in range(1, 4):
            assert await import_version(client, page) == number
        yield client, page, f"/api/projects/{project['id']}"
    finally:
        await client.aclose()


async def test_delete_middle(history):
    client, page, project = history
    result = await client.delete(f"{page}/versions/2")
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["deleted_version_num"] == 2
    assert data["page"]["current_version"] == data["page"]["baseline_version"] == 3
    assert [v["version_num"] for v in data["versions"]] == [3, 1]
    assert (await client.delete(f"{page}/versions/2")).status_code == 404
    for scope in (page, project):
        versions = (await client.get(f"{scope}/versions")).json()
        assert [v["version_num"] for v in versions] == [3, 1]
        url = f"{scope}/versions/2"
        patch = {"patches": [{"pf_id": "title", "text": "updated"}]}
        assert (await client.post(f"{url}/visual-patch", json=patch)).status_code == 404
        for action in ("preview", "export"):
            assert (await client.get(f"{url}/{action}")).status_code == 404
        assert (await client.post(f"{scope}/baseline", json={"version_num": 2})).status_code == 404
        assert (await client.patch(f"{url}/commit-message", json={"commit_message": "gone"})).status_code == 404


async def test_delete_latest(history):
    client, page, project = history
    state = (await client.delete(f"{page}/versions/3")).json()["page"]
    assert state["current_version"] == state["baseline_version"] == 2
    synced = (await client.get(project)).json()
    assert synced["current_version"] == synced["baseline_version"] == 2
    assert await import_version(client, page) == 4


async def test_delete_all(history):
    client, page, _ = history
    for number in (3, 2, 1):
        result = await client.delete(f"{page}/versions/{number}")
        assert result.status_code == 200
    state = result.json()["page"]
    assert state["current_version"] == state["baseline_version"] == 0
    assert state["pending_revert_note"] is None
    assert result.json()["versions"] == []
    assert await import_version(client, page) == 4
    assert [v["version_num"] for v in (await client.get(f"{page}/versions")).json()] == [4]


@pytest.mark.parametrize("flag", [True, False])
async def test_running(history, flag):
    client, page, _ = history
    async with async_session_factory() as db:
        pg = await db.get(ProjectPage, page.split("/")[-1])
        if flag:
            pg.is_running = True
        else:
            db.add(Run(project_id=pg.project_id, page_id=pg.id, user_ldap="zhangsan",
                       prompt="running", status="running"))
        await db.commit()
    assert (await client.delete(f"{page}/versions/2")).status_code == 409


async def test_deleted_baseline(history):
    client, page, _ = history
    assert (await client.delete(f"{page}/versions/2")).status_code == 200
    result = await client.post(f"{page}/runs", json={"prompt": "update page", "base_version": 2})
    assert result.status_code in (400, 404), result.text
    assert "V2" in result.json()["detail"]


async def test_other_owner(history):
    _, page, _ = history
    other = await _login_client("lisi")
    try:
        assert (await other.delete(f"{page}/versions/2")).status_code in (403, 404)
    finally:
        await other.aclose()


async def delete_before_start(client, page, endpoint, payload, monkeypatch):
    """Queue deletion ahead of startup while both await the same page lock."""
    lock = page_version_write_lock(page.split("/")[-1])
    queued = asyncio.Queue()
    acquire = lock.acquire

    async def observed_acquire():
        queued.put_nowait(None)
        return await acquire()

    async with lock:
        monkeypatch.setattr(lock, "acquire", observed_acquire)
        deletion = asyncio.create_task(client.delete(f"{page}/versions/2"))
        await asyncio.wait_for(queued.get(), 5)
        start = asyncio.create_task(client.post(f"{page}/{endpoint}", json=payload))
        await asyncio.wait_for(queued.get(), 5)
    deleted, response = await asyncio.gather(deletion, start)
    assert deleted.status_code == 200, deleted.text
    return response


@pytest.mark.parametrize("source", ["version", "selection"])
@pytest.mark.parametrize("waiting", [False, True])
async def test_deleted_sfs_version(history, monkeypatch, source, waiting):
    client, page, _ = history
    monkeypatch.setattr(sfs_manager, "_execute", AsyncMock())
    payload = {"source": source, "version_num": 2}
    if source == "selection":
        payload["targets"] = [{"pf_id": "title"}]
    if waiting:
        response = await delete_before_start(client, page, "sfs-runs", payload, monkeypatch)
    else:
        assert (await client.delete(f"{page}/versions/2")).status_code == 200
        response = await client.post(f"{page}/sfs-runs", json=payload)
    assert response.status_code == 404, response.text
    async with async_session_factory() as db:
        assert await db.scalar(select(SfsRun.id).where(SfsRun.page_id == page.split("/")[-1])) is None


async def test_baseline_deleted_while_waiting(history, monkeypatch):
    client, page, _ = history
    claim = AsyncMock(side_effect=AssertionError("deleted baseline reached claim_page"))
    monkeypatch.setattr(_RunRequest, "claim_page", claim)
    response = await delete_before_start(
        client, page, "runs", {"prompt": "update page", "base_version": 2}, monkeypatch
    )
    assert response.status_code in (400, 404), response.text
    assert "V2" in response.json()["detail"]
    claim.assert_not_called()
    async with async_session_factory() as db:
        pg = await db.get(ProjectPage, page.split("/")[-1])
        assert not pg.is_running
        assert await db.scalar(select(Run.id).where(Run.page_id == pg.id)) is None


async def test_redesign_after_deleted_v2(monkeypatch):
    client = await _login_client("zhangsan")
    try:
        project = (await client.post("/api/projects", json={"name": "Redesign"})).json()
        screen = next(pg for pg in project["pages"] if pg["page_type"] == "screen")
        page = f"/api/pages/{screen['id']}"
        for number in (1, 2):
            assert await import_version(client, page) == number
        assert (await client.delete(f"{page}/versions/2")).status_code == 200
        claim = AsyncMock(side_effect=AssertionError("invalid redesign reached claim_page"))
        monkeypatch.setattr(_RunRequest, "claim_page", claim)
        response = await client.post(f"{page}/runs", json={"prompt": "redesign", "mode": "redesign"})
        assert response.status_code == 409, response.text
        claim.assert_not_called()
    finally:
        await client.aclose()


async def test_delete_reverted_baseline(history):
    client, page, project = history
    reverted = await client.post(f"{page}/baseline", json={"version_num": 2})
    assert reverted.json()["pending_revert_note"]
    deleted = await client.delete(f"{page}/versions/2")
    for state in (deleted.json()["page"], (await client.get(project)).json()):
        assert state["baseline_version"] == 3
        assert state["pending_revert_note"] is None


async def test_deleted_snapshot_never_falls_back(history):
    client, page, project = history
    assert (await client.delete(f"{page}/versions/2")).status_code == 200
    execution = SimpleNamespace(project_id=project.split("/")[-1])
    for number in (2, 99):
        with pytest.raises(FileNotFoundError):
            await _RunExecution.snapshot_path(execution, page.split("/")[-1], number)
