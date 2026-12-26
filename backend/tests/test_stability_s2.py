import asyncio
import io
import zipfile

import httpx
import pytest
import pytest_asyncio

from app.config import settings
from app.database import async_session_factory, init_db
from app.main import app
from app.models import Project, ProjectPage, Run, SfsRun
from app.run_manager import run_manager
from app.storage import get_project_workdir

pytestmark = pytest.mark.asyncio
USER = "zhangsan"


@pytest_asyncio.fixture
async def screens():
    await init_db()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        login = await client.post("/api/auth/login", json={"username": USER, "password": "123456"})
        assert login.status_code == 200
        project = (await client.post("/api/projects", json={"name": "S2"})).json()
        pid = project["id"]
        first = next(p["id"] for p in project["pages"] if p["page_type"] == "screen")
        second = (await client.post(f"/api/projects/{pid}/pages", json={"name": "页面 2"})).json()["id"]
        yield client, pid, first, second


async def test_running_second_screen_blocks_delete(screens, monkeypatch):
    client, pid, first, second = screens
    release = asyncio.Event()

    async def hold_run(**kwargs):
        await release.wait()

    monkeypatch.setattr(settings, "require_byok", False)
    monkeypatch.setattr(run_manager, "_execute_run_background", hold_run)
    response = await client.post(f"/api/pages/{second}/runs", json={"prompt": "生成第二页"})
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    try:
        async with async_session_factory() as db:
            assert not (await db.get(Project, pid)).is_running
            assert (await db.get(ProjectPage, second)).is_running
            assert (await db.get(Run, run_id)).status == "running"
        assert (await client.delete(f"/api/projects/{pid}")).status_code == 409
        async with async_session_factory() as db:
            assert await db.get(Project, pid)
            for page_id in (first, second):
                assert (await db.get(ProjectPage, page_id)).project_id == pid
    finally:
        release.set()
        await run_manager._tasks.pop(run_id)


@pytest.mark.parametrize("signal", ["page", "run", "sfs"])
async def test_each_running_signal_blocks_delete(screens, signal):
    client, pid, _, second = screens
    async with async_session_factory() as db:
        if signal == "page":
            (await db.get(ProjectPage, second)).is_running = True
        elif signal == "run":
            db.add(Run(project_id=pid, page_id=second, user_ldap=USER, prompt="test", status="running"))
        else:
            db.add(SfsRun(project_id=pid, page_id=second, user_ldap=USER, source="html", status="running"))
        await db.commit()
    assert (await client.delete(f"/api/projects/{pid}")).status_code == 409


def html_body(label):
    return {
        "filename": f"{label}.html",
        "html": '<!DOCTYPE html><html><head><title>Demo</title></head><body><h1>Screen regression example</h1>'
        f'<button data-pf-id="btn_go">{label}</button></body></html>',
    }


@pytest_asyncio.fixture
async def versions(screens):
    client, _, first, second = screens
    for page_id, label in [(first, "primary-screen"), (second, "other-screen")]:
        response = await client.post(f"/api/pages/{page_id}/import-html", json=html_body(label))
        assert response.status_code == 201, response.text
        assert response.json()["version"]["version_num"] == 1
    return screens


@pytest.mark.parametrize("action", ["preview", "export", "list", "baseline", "commit-message"])
async def test_project_v1_targets_first_screen(versions, action):
    client, pid, first, second = versions
    root = f"/api/projects/{pid}"
    url = f"{root}/versions/1"
    if action in ("preview", "export"):
        response = await client.get(f"{url}/{action}")
        assert response.status_code == 200
        if action == "export":
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                html = archive.read("index.html").decode()
        else:
            html = response.text
        assert "primary-screen" in html and "other-screen" not in html
    elif action == "list":
        response = await client.get(f"{root}/versions")
        assert response.status_code == 200
        assert [(v["page_id"], v["version_num"]) for v in response.json()] == [(first, 1)]
    elif action == "baseline":
        for page_id in (first, second):
            newer = await client.post(f"/api/pages/{page_id}/import-html", json=html_body("newer"))
            assert newer.status_code == 201
        response = await client.post(f"{root}/baseline", json={"version_num": 1})
        assert response.status_code == 200
        assert response.json()["baseline_version"] == 1
        async with async_session_factory() as db:
            assert (await db.get(ProjectPage, first)).baseline_version == 1
            assert (await db.get(ProjectPage, second)).baseline_version == 2
        assert "primary-screen" in (get_project_workdir(USER, pid, page_id=first) / "index.html").read_text()
    else:
        response = await client.patch(f"{url}/commit-message", json={"commit_message": "first only"})
        assert response.status_code == 200
        assert response.json()["page_id"] == first
        assert response.json()["commit_message"] == "first only"
        other = await client.get(f"/api/pages/{second}/versions")
        assert other.json()[0]["commit_message"] != "first only"


@pytest.mark.parametrize("action", ["import-html", "visual-patch"])
async def test_project_write_numbers_versions_per_screen(versions, action):
    client, pid, first, second = versions
    other = await client.post(f"/api/pages/{second}/import-html", json=html_body("other-v2"))
    assert other.status_code == 201
    root = f"/api/projects/{pid}"
    if action == "import-html":
        response = await client.post(f"{root}/import-html", json=html_body("primary-v2"))
    else:
        response = await client.post(
            f"{root}/versions/1/visual-patch", json={"patches": [{"pf_id": "btn_go", "text": "primary-v2"}]}
        )
    assert response.status_code == 200, response.text
    version = response.json()["version"]
    assert (version["page_id"], version["version_num"], version["parent_version"]) == (first, 2, 1)
    for page_id, label in [(first, "primary-v2"), (second, "other-v2")]:
        preview = await client.get(f"/api/pages/{page_id}/versions/2/preview")
        assert label in preview.text
        assert label in (get_project_workdir(USER, pid, page_id=page_id) / "index.html").read_text()
