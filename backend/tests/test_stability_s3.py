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
            path = get_nas_version_html_path(USER, pid, row.version_num, page, nas_path=row.nas_path)
            assert Path(row.nas_path) == path
            assert path.read_bytes() == expected[row.id].encode()
        if not patch:
            assert rows[1].parent_version == 1


@pytest.mark.parametrize("fault", ["duplicate", "commit", "existing"])
async def test_failed_write_preserves_snapshot(screen, monkeypatch, fault):
    client, pid, page = screen
    url = f"/api/pages/{page}/import-html"
    assert (await client.post(url, json=body("A"))).status_code == 201
    v1 = await snapshot(page, 1)
    from uuid import uuid4

    token = uuid4()
    monkeypatch.setattr("app.services.version_write_service.uuid4", lambda: token)
    v2 = v1.parent.parent / f"v2_{token.hex}" / "index.html"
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
    v1 = await snapshot(page, 1)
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
                else next(v1.parent.parent.glob("v2_*/index.html"))
            )
            assert target.read_bytes() == normalized("B").encode()
            raise OSError("commit failed")

        monkeypatch.setattr(AsyncSession, "commit", fail_commit)
    with pytest.raises(OSError, match=f"{fault} failed"):
        await _RunExecution.commit_version(run)
    assert v1.read_bytes() == normalized("A").encode()
    assert (src / "index.html").read_bytes() == b"old source"
    assert not list(v1.parent.parent.glob("v2*"))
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
    orphan, = get_nas_version_html_path(USER, pid, 1, page).parent.parent.glob("v1*/index.html")
    assert orphan.read_text() == normalized("B")
    monkeypatch.undo()
    response = await screen[0].post(f"/api/pages/{page}/import-html", json=body("retry"))
    assert response.status_code == 201
    assert response.json()["version"]["version_num"] == 1
    published = await snapshot(page, 1)
    assert published != orphan
    assert published.read_text() == normalized("retry")
    assert orphan.read_text() == normalized("B")


async def test_redesign_archive_failure_keeps_published_snapshot(screen, monkeypatch):
    client, pid, page = screen
    assert (
        await client.post(f"/api/pages/{page}/import-html", json=body("A"))
    ).is_success
    old = await snapshot(page, 1)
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


async def snapshot(page, num):
    async with async_session_factory() as db:
        return Path(await db.scalar(select(ProjectVersion.nas_path).where(
            ProjectVersion.page_id == page, ProjectVersion.version_num == num
        )))


@pytest.mark.parametrize("project_scope", [False, True])
async def test_baseline_vs_run(screen, monkeypatch, project_scope):
    from app.config import settings
    from app.run_manager import ConcurrentRunManager
    from app.services.version_write_service import page_version_write_lock, project_rw_lock

    client, pid, page = screen
    url = f"/api/pages/{page}"
    for label in ("old", "base"):
        assert (await client.post(f"{url}/import-html", json=body(label))).status_code == 201
    base = f"/api/projects/{pid}" if project_scope else url
    paused, resume, attempted, written, finish = (asyncio.Event() for _ in range(5))
    execute = AsyncSession.execute

    async def pause_lookup(db, stmt, *args, **kwargs):
        if not paused.is_set() and "FROM project_versions" in str(stmt):
            paused.set()
            await resume.wait()
        return await execute(db, stmt, *args, **kwargs)

    blocked = []

    def claim(project_id):
        blocked.append((project_rw_lock(project_id).locked(), page_version_write_lock(page).locked()))
        attempted.set()
        return project_rw_lock(project_id)

    class Runner:
        async def run(self, ctx, emit):
            index = ctx.project_dir / "index.html"
            assert ">base</button>" in index.read_text()
            index.write_text(body("generated")["html"])
            written.set()
            await finish.wait()
            return "session"

    monkeypatch.setattr(settings, "require_byok", False)
    monkeypatch.setattr(AsyncSession, "execute", pause_lookup)
    monkeypatch.setattr("app.run_manager.project_rw_lock", claim)
    monkeypatch.setattr("app.run_manager.get_agent_runner", lambda engine: Runner())
    manager = ConcurrentRunManager()
    async with asyncio.timeout(10), async_session_factory() as db:
        switch = asyncio.create_task(client.post(f"{base}/baseline", json={"version_num": 1}))
        await paused.wait()
        start = asyncio.create_task(manager.start_run(db, USER, pid, "生成", [], base_version=2, page_id=page))
        try:
            await attempted.wait()
            if not any(blocked[0]):
                await written.wait()
            resume.set()
            response = await switch
            run = await start
            await written.wait()
            conflict = await client.post(f"{base}/baseline", json={"version_num": 1})
        finally:
            resume.set()
            finish.set()
            await asyncio.gather(*list(manager._tasks.values()))
    assert "generated" in (await snapshot(page, 3)).read_text()
    assert blocked == [(True, True)]
    assert response.status_code in (200, 409)
    assert conflict.status_code == 409
    assert run.baseline_version == 2


async def upload_studio(client, page):
    response = await client.post(f"/api/pages/{page}/html-versions/upload",
        data={"entry": "index.html", "label": "Studio"},
        files=[("files", (name, body(label)["html"], "text/html"))
               for name, label in [("index.html", "ENTRY"), ("src/index.html", "NESTED")]])
    assert response.status_code == 201, response.text


async def test_studio_baseline_entry(screen):
    client, pid, page = screen
    await upload_studio(client, page)
    response = await client.post(f"/api/pages/{page}/baseline", json={"version_num": 1})
    assert response.status_code == 200
    assert (get_project_workdir(USER, pid, page) / "index.html").read_text() == body("ENTRY")["html"]


async def test_studio_unique_snapshot(screen):
    import io
    import zipfile

    client, _, page = screen
    await upload_studio(client, page)
    root = (await snapshot(page, 1)).parent.parent
    assert root.name.startswith("v1_")
    base = f"/api/pages/{page}/html-versions/1"
    assert (await client.get(f"{base}/manifest")).status_code == 200
    assert "NESTED" in (await client.get(f"{base}/files/src/index.html")).text
    assert (await client.post(f"{base}/states", json={"state_id": "s", "name": "初始"})).status_code == 201
    graph = (await client.get(f"{base}/states")).json()
    assert graph["states"][0]["state_id"] == "s"
    assert graph["version_id"] == "v1"
    draft = {"doc_id": "doc1", "title": "title", "body_md": "draft"}
    assert (await client.put(f"{base}/sfs/draft", json=draft)).status_code == 200
    assert (await client.get(f"{base}/sfs/doc1/draft")).json()["body_md"] == "draft"
    version = f"/api/pages/{page}/versions/1"
    assert "ENTRY" in (await client.get(f"{version}/preview")).text
    export = await client.get(f"{version}/export")
    assert export.status_code == 200
    with zipfile.ZipFile(io.BytesIO(export.content)) as archive:
        assert b"ENTRY" in archive.read("index.html")


@pytest.mark.parametrize("project_scope", [False, True])
async def test_baseline_failed_commit_restores_previous(screen, monkeypatch, project_scope):
    client, pid, page = screen
    for label in ("old", "current"):
        assert (await client.post(f"/api/pages/{page}/import-html", json=body(label))).status_code == 201

    async def fail(db):
        raise RuntimeError("baseline commit failed")

    monkeypatch.setattr(AsyncSession, "commit", fail)
    base = f"/api/projects/{pid}" if project_scope else f"/api/pages/{page}"
    with pytest.raises(RuntimeError, match="baseline commit failed"):
        await client.post(f"{base}/baseline", json={"version_num": 1})
    assert (get_project_workdir(USER, pid, page) / "index.html").read_text() == normalized("current")
    async with async_session_factory() as db:
        assert (await db.get(Project, pid)).baseline_version == 2


async def test_legacy_studio_nested_entry_and_archive(screen):
    from app.storage import archive_nas_version_snapshot, get_nas_project_versions_dir

    client, pid, page = screen
    await upload_studio(client, page)
    root = (await snapshot(page, 1)).parent.parent
    legacy = get_nas_project_versions_dir(USER, pid) / "v1"
    root.rename(legacy)
    nested = legacy / "html_src" / "folder"
    nested.mkdir()
    entry = (legacy / "html_src" / "index.html").rename(nested / "entry.html")
    async with async_session_factory() as db:
        row = await db.scalar(select(ProjectVersion).where(ProjectVersion.page_id == page))
        row.nas_path = str(entry)
        await db.commit()
    base = f"/api/pages/{page}"
    assert (await client.get(f"{base}/html-versions/1/manifest")).status_code == 200
    assert (await client.post(f"{base}/baseline", json={"version_num": 1})).status_code == 200
    assert (get_project_workdir(USER, pid, page) / "index.html").read_bytes() == entry.read_bytes()
    archive = archive_nas_version_snapshot(USER, pid, 1, "legacy", page, nas_path=str(entry))
    assert (archive / "index.html").is_file()
    assert (archive / "html_src" / "folder" / "entry.html").read_bytes() == entry.read_bytes()


async def test_deleted_project_during_import(screen, monkeypatch):
    from app.services.version_write_service import project_rw_lock

    client, pid, page = screen
    deleting, waiting = asyncio.Event(), asyncio.Event()
    delete = AsyncSession.delete
    lock = project_rw_lock(pid)
    shared = lock.shared

    async def pause_delete(db, row):
        if isinstance(row, Project) and row.id == pid:
            deleting.set()
            await waiting.wait()
        await delete(db, row)

    def observe_reader():
        waiting.set()
        return shared()

    monkeypatch.setattr(AsyncSession, "delete", pause_delete)
    monkeypatch.setattr(lock, "shared", observe_reader)
    async with asyncio.timeout(5):
        removal = asyncio.create_task(client.delete(f"/api/projects/{pid}"))
        await deleting.wait()
        request = asyncio.create_task(client.post(f"/api/pages/{page}/import-html", json=body("race")))
        await waiting.wait()
        assert lock.locked() and not request.done()
        assert (await removal).status_code == 200
        assert (await request).status_code == 404


async def test_parallel_version_writes_in_one_project(screen, monkeypatch):
    from app.services import version_write_service as service

    client, pid, first = screen
    second = (await client.post(f"/api/projects/{pid}/pages", json={"name": "B"})).json()["id"]
    reserve = service._reserve_version
    barrier = asyncio.Barrier(2)

    async def overlap(*args):
        # Meet inside both locks before SQLite serializes the INSERTs.
        await barrier.wait()
        return await reserve(*args)

    monkeypatch.setattr(service, "_reserve_version", overlap)
    async with asyncio.timeout(5):
        responses = await asyncio.gather(*(
            client.post(f"/api/pages/{page}/import-html", json=body(page)) for page in (first, second)
        ))
    assert [r.status_code for r in responses] == [201, 201]


async def test_writer_priority_and_cancelled_writer():
    from app.services.version_write_service import project_rw_lock

    lock = project_rw_lock("priority")
    order = []

    async def enter(context, label):
        async with context:
            order.append(label)

    async with asyncio.timeout(3):
        async with lock.shared():
            writer = asyncio.create_task(enter(lock.exclusive(), "writer"))
            reader = asyncio.create_task(enter(lock.shared(), "reader"))
            await asyncio.sleep(0)
            assert not order
        await asyncio.gather(writer, reader)
        assert order == ["writer", "reader"]
        async with lock.shared():
            writer = asyncio.create_task(enter(lock.exclusive(), "cancel"))
            reader = asyncio.create_task(enter(lock.shared(), "next"))
            await asyncio.sleep(0)
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)
            await reader
        assert order[-1] == "next"


@pytest.mark.parametrize("kind", ["file", "directory", "root"])
@pytest.mark.parametrize("publish", [False, True])
async def test_source_symlink_rejected(tmp_path, monkeypatch, kind, publish):
    from app import storage

    private = tmp_path / "private"
    private.mkdir()
    secret = private / "secret"
    secret.write_text("private contents")
    src = tmp_path / "src"
    dst = tmp_path / "published"
    if kind == "root":
        src.symlink_to(private)
    else:
        src.mkdir()
        (src / "link").symlink_to(secret if kind == "file" else private)
    monkeypatch.setattr(storage, "get_nas_version_src_dir", lambda *args, **kwargs: dst)
    with pytest.raises(ValueError, match="Refusing to copy symlink"):
        if publish:
            storage.commit_workspace_src_to_nas_version(USER, "project", 1, src)
        else:
            storage.copy_tree_filtered(src, dst)
    assert not dst.exists() or not list(dst.iterdir())
    assert secret.read_text() == "private contents"


@pytest.mark.asyncio
async def test_commit_workspace_src_cleans_staging_on_replace_failure(tmp_path, monkeypatch):
    from app import storage

    src = tmp_path / "src"
    src.mkdir()
    (src / "index.html").write_text("<html>ok</html>")
    dst = tmp_path / "nas" / "v1" / "src"
    monkeypatch.setattr(storage, "get_nas_version_src_dir", lambda *args, **kwargs: dst)

    def fail_replace(a, b):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(storage.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        storage.commit_workspace_src_to_nas_version(USER, "project", 1, src)
    assert not list(dst.parent.glob(".tmp_src_*"))
