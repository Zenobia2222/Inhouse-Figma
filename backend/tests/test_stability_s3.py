import asyncio
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session_factory, init_db
from app.main import app
from app.models import Project, ProjectVersion
from app.storage import get_nas_version_html_path, get_project_workdir
from app.validator import validate_html_artifact
from app.visual_editor import VisualPatchRequest, apply_visual_patches

pytestmark = pytest.mark.asyncio
USER = "zhangsan"


@pytest_asyncio.fixture
async def screen():
    await init_db()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        login = await client.post(
            "/api/auth/login", json={"username": USER, "password": "123456"}
        )
        assert login.status_code == 200
        project = (await client.post("/api/projects", json={"name": "S3"})).json()
        page = next(p for p in project["pages"] if p["page_type"] == "screen")
        yield client, project["id"], page["id"]


def body(label):
    return {
        "filename": f"{label}.html",
        "html": "<!DOCTYPE html><html><head><title>Demo</title></head><body><h1>Screen regression example</h1>"
        f'<button data-pf-id="btn_go">{label}</button></body></html>',
    }


def normalized(label):
    return validate_html_artifact(body(label)["html"]).normalized_html


def intercept_max(monkeypatch, stale=False):
    execute = AsyncSession.execute

    async def interleave(db, statement, *args, **kwargs):
        if "max(project_versions.version_num)" in str(statement):
            result = await execute(
                db, select(0) if stale else statement, *args, **kwargs
            )
            await asyncio.sleep(0.1)
            return result
        return await execute(db, statement, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "execute", interleave)


@pytest.mark.parametrize("patch", [False, True])
async def test_concurrent_writes(screen, monkeypatch, patch):
    client, pid, page = screen
    page_url = f"/api/pages/{page}"
    project_url = f"/api/projects/{pid}"
    expected = {}
    if patch:
        seed = await client.post(f"{page_url}/import-html", json=body("seed"))
        assert seed.status_code == 201
        expected[seed.json()["version"]["id"]] = normalized("seed")
        data = {"patches": [{"pf_id": "btn_go", "text": "A"}]}
        html = apply_visual_patches(
            normalized("seed"), VisualPatchRequest(**data).patches
        )
        first_html = validate_html_artifact(html).normalized_html
        first = client.post(f"{page_url}/versions/1/visual-patch", json=data)
    else:
        first_html = normalized("A")
        first = client.post(f"{page_url}/import-html", json=body("A"))
    intercept_max(monkeypatch)
    responses = await asyncio.gather(
        first,
        client.post(f"{project_url}/import-html", json=body("B")),
        return_exceptions=True,
    )
    for response, html in zip(responses, [first_html, normalized("B")], strict=True):
        assert isinstance(response, httpx.Response) and response.is_success, responses
        expected[response.json()["version"]["id"]] = html
    async with async_session_factory() as db:
        rows = (
            await db.scalars(
                select(ProjectVersion)
                .where(ProjectVersion.page_id == page)
                .order_by(ProjectVersion.version_num)
            )
        ).all()
        assert [r.version_num for r in rows] == list(range(1, 3 + int(patch)))
        for row in rows:
            path = get_nas_version_html_path(USER, pid, row.version_num, page)
            assert Path(row.nas_path) == path
            assert path.read_bytes() == expected[row.id].encode()
        if not patch:
            assert rows[1].parent_version == 1


@pytest.mark.parametrize("fault", ["duplicate", "commit", "existing"])
async def test_failed_write_preserves_snapshot(screen, monkeypatch, fault):
    client, pid, page = screen
    url = f"/api/pages/{page}/import-html"
    assert (await client.post(url, json=body("A"))).status_code == 201
    v1 = get_nas_version_html_path(USER, pid, 1, page)
    v2 = get_nas_version_html_path(USER, pid, 2, page)
    if fault == "duplicate":
        intercept_max(monkeypatch, stale=True)
        monkeypatch.setattr(
            "app.services.version_write_service.get_nas_project_versions_dir",
            lambda *args: pytest.fail("NAS accessed before the unique constraint passed"),
        )
        error = IntegrityError
    elif fault == "existing":
        v2.parent.mkdir()
        v2.write_bytes(b"preserve")
        error = FileExistsError
    else:

        async def fail_commit(db):
            assert v2.read_bytes() == normalized("B").encode()
            raise RuntimeError("commit failed")

        monkeypatch.setattr(AsyncSession, "commit", fail_commit)
        error = RuntimeError
    with pytest.raises(error):
        await client.post(url, json=body("B"))
    assert v1.read_bytes() == normalized("A").encode()
    if fault == "existing":
        assert v2.read_bytes() == b"preserve"
    else:
        assert not v2.parent.exists()
    assert (
        get_project_workdir(USER, pid, page) / "index.html"
    ).read_bytes() == v1.read_bytes()
    async with async_session_factory() as db:
        assert (
            await db.scalars(
                select(ProjectVersion.version_num).where(ProjectVersion.page_id == page)
            )
        ).all() == [1]


async def test_different_pages_do_not_share_lock():
    from app.services.version_write_service import page_version_write_lock

    async with page_version_write_lock("first"):
        async with asyncio.timeout(1):
            async with page_version_write_lock("second"):
                assert page_version_write_lock("first").locked()


@pytest.mark.parametrize("mode", ["revise", "redesign"])
@pytest.mark.parametrize("fault", ["publish", "commit"])
async def test_run_failure_preserves_v1(screen, monkeypatch, mode, fault):
    from types import SimpleNamespace

    from app.run_manager import _RunExecution

    client, pid, page = screen
    response = await client.post(f"/api/pages/{page}/import-html", json=body("A"))
    assert response.status_code == 201
    v1 = get_nas_version_html_path(USER, pid, 1, page)
    src = v1.parent / "src"
    src.mkdir()
    (src / "index.html").write_bytes(b"old source")
    work = get_project_workdir(USER, pid, page)
    run = SimpleNamespace(
        project_id=pid,
        page_id=page,
        user_ldap=USER,
        run_id="run_s3",
        mode=mode,
        baseline_version=1,
        prompt="B",
        validation=validate_html_artifact(body("B")["html"]),
        workdir=work,
        index_file=work / "index.html",
        bundled_files=[],
        mastergo_bundle_id=None,
        new_session_id=None,
        is_primary_screen=True,
    )
    if fault == "publish":

        def fail_publish(*args, **kwargs):
            raise OSError("publish failed")

        monkeypatch.setattr("app.run_manager.commit_html_to_nas_version", fail_publish)
    else:

        async def fail_commit(db):
            target = (
                next(v1.parent.parent.glob("v1_r*/index.html"))
                if mode == "redesign"
                else get_nas_version_html_path(USER, pid, 2, page)
            )
            assert target.read_bytes() == normalized("B").encode()
            raise OSError("commit failed")

        monkeypatch.setattr(AsyncSession, "commit", fail_commit)
    with pytest.raises(OSError, match=f"{fault} failed"):
        await _RunExecution.commit_version(run)
    assert v1.read_bytes() == normalized("A").encode()
    assert (src / "index.html").read_bytes() == b"old source"
    assert not (v1.parent.parent / "v2").exists()
    assert not list(v1.parent.parent.glob("v1_r*"))
    async with async_session_factory() as db:
        row = (
            await db.scalars(
                select(ProjectVersion).where(ProjectVersion.page_id == page)
            )
        ).one()
        assert row.id == response.json()["version"]["id"]
        assert row.run_id is None


async def test_error_after_successful_commit_keeps_snapshot(screen, monkeypatch):
    client, pid, page = screen
    commit = AsyncSession.commit

    async def commit_then_raise(db):
        await commit(db)
        raise RuntimeError("after commit")

    monkeypatch.setattr(AsyncSession, "commit", commit_then_raise)
    with pytest.raises(RuntimeError, match="after commit"):
        await client.post(f"/api/pages/{page}/import-html", json=body("A"))
    async with async_session_factory() as db:
        row = (
            await db.scalars(
                select(ProjectVersion).where(ProjectVersion.page_id == page)
            )
        ).one()
        assert Path(row.nas_path).read_bytes() == normalized("A").encode()



@pytest.mark.parametrize("via_upload", [False, True])
async def test_concurrent_html_studio_and_page_import_preserve_both_versions(screen, tmp_path, via_upload):
    client, pid, page = screen
    studio_html = "<!DOCTYPE html><html><body><h1>Studio-Marker</h1></body></html>"
    if via_upload:
        studio_req = client.post(
            f"/api/pages/{page}/html-versions/upload",
            data={"entry": "index.html", "label": "StudioUpload"},
            files=[("files", ("index.html", studio_html.encode("utf-8"), "text/html"))],
        )
    else:
        src = tmp_path / "studio_src"
        src.mkdir()
        (src / "index.html").write_text(studio_html, encoding="utf-8")
        studio_req = client.post(
            f"/api/pages/{page}/html-versions",
            json={"source_dir": str(src), "entry": "index.html", "label": "StudioFolder"},
        )

    page_req = client.post(f"/api/pages/{page}/import-html", json=body("PlainImport"))
    r1, r2 = await asyncio.gather(studio_req, page_req)
    assert r1.status_code == 201, r1.text
    assert r2.status_code == 201, r2.text

    v_studio = r1.json()["version_num"]
    v_plain = r2.json()["version"]["version_num"]
    assert {v_studio, v_plain} == {1, 2}

    async with async_session_factory() as db:
        project = await db.get(Project, pid)
        assert project.current_version == 2
        assert project.baseline_version == v_plain
        rows = (
            await db.scalars(
                select(ProjectVersion)
                .where(ProjectVersion.page_id == page)
                .order_by(ProjectVersion.version_num.asc())
            )
        ).all()
    assert len(rows) == 2
    by_num = {r.version_num: Path(r.nas_path).read_text(encoding="utf-8") for r in rows}
    assert "Studio-Marker" in by_num[v_studio]
    assert "PlainImport" in by_num[v_plain]


async def publish_v1(screen, redesign):
    from types import SimpleNamespace

    from app.run_manager import _RunExecution

    _, pid, page = screen
    work = get_project_workdir(USER, pid, page)
    await _RunExecution.commit_version(
        SimpleNamespace(
            project_id=pid,
            page_id=page,
            user_ldap=USER,
            run_id="run_s41",
            mode="redesign" if redesign else "create",
            baseline_version=int(redesign),
            prompt="committed-B",
            validation=validate_html_artifact(body("B")["html"]),
            workdir=work,
            index_file=work / "index.html",
            bundled_files=[],
            mastergo_bundle_id=None,
            new_session_id=None,
            is_primary_screen=True,
        )
    )


@pytest.mark.parametrize("redesign", [False, True], ids=["create", "redesign"])
async def test_cancel_during_sqlite_commit(screen, monkeypatch, redesign):
    client, _, page = screen
    if redesign:
        assert (
            await client.post(f"/api/pages/{page}/import-html", json=body("A"))
        ).is_success
    loop = asyncio.get_running_loop()
    commit = AsyncSession.commit

    async def traced_commit(db):
        raw = await (await db.connection()).get_raw_connection()
        driver = raw.driver_connection

        def trace(sql):
            if sql.strip().upper() == "COMMIT":
                loop.call_soon_threadsafe(writer.cancel)

        await driver.set_trace_callback(trace)
        try:
            await commit(db)
        finally:
            try:
                await driver.set_trace_callback(None)
            except ValueError:
                pass  # Cancellation can invalidate the SQLite connection.

    monkeypatch.setattr(AsyncSession, "commit", traced_commit)
    writer = asyncio.create_task(publish_v1(screen, redesign))
    with pytest.raises(asyncio.CancelledError):
        await writer
    async with async_session_factory() as db:
        row = (
            await db.scalars(
                select(ProjectVersion).where(ProjectVersion.page_id == page)
            )
        ).one()
        assert row.prompt_summary == "committed-B"
        path = Path(row.nas_path)
        assert path.is_file()
        assert path.read_text(encoding="utf-8") == normalized("B")


async def test_redesign_preview_isolation(screen, monkeypatch):
    client, _, page = screen
    assert (
        await client.post(f"/api/pages/{page}/import-html", json=body("A"))
    ).is_success
    ready, release = asyncio.Event(), asyncio.Event()
    commit = AsyncSession.commit

    async def blocked(db):
        ready.set()
        await release.wait()
        await commit(db)

    monkeypatch.setattr(AsyncSession, "commit", blocked)
    writer = asyncio.create_task(publish_v1(screen, True))
    url = f"/api/pages/{page}/versions/1/preview"
    try:
        async with asyncio.timeout(5):
            await ready.wait()
            before = await client.get(url)
            assert before.status_code == 200
            assert ">A</button>" in before.text
    finally:
        release.set()
        await writer
    after = await client.get(url)
    assert after.status_code == 200
    assert ">B</button>" in after.text


async def test_unknown_commit_outcome_retains_snapshot(screen, monkeypatch):
    _, pid, page = screen

    async def fail_commit(db):
        raise RuntimeError("commit outcome unknown")

    def fail_verification():
        raise OSError("verification unavailable")

    monkeypatch.setattr(AsyncSession, "commit", fail_commit)
    monkeypatch.setattr(
        "app.services.version_write_service.async_session_factory", fail_verification
    )
    with pytest.raises(RuntimeError, match="commit outcome unknown"):
        await publish_v1(screen, False)
    assert get_nas_version_html_path(USER, pid, 1, page).read_text(
        encoding="utf-8"
    ) == normalized("B")


async def test_redesign_archive_failure_keeps_published_snapshot(screen, monkeypatch):
    client, pid, page = screen
    assert (
        await client.post(f"/api/pages/{page}/import-html", json=body("A"))
    ).is_success
    old = get_nas_version_html_path(USER, pid, 1, page)
    archived = []

    def fail_archive(*args, **kwargs):
        archived.append(kwargs["nas_path"])
        raise OSError("archive unavailable")

    monkeypatch.setattr("app.run_manager.archive_nas_version_snapshot", fail_archive)
    await publish_v1(screen, True)
    assert archived == [str(old)]
    assert old.read_text(encoding="utf-8") == normalized("A")
    async with async_session_factory() as db:
        path = await db.scalar(
            select(ProjectVersion.nas_path).where(ProjectVersion.page_id == page)
        )
        assert Path(path).read_text(encoding="utf-8") == normalized("B")
