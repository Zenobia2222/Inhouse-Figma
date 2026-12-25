import pytest
import pytest_asyncio

from test_mvp_suite import _login_client, async_session_factory, setup_test_env
from app.models import ProjectPage, Run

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
