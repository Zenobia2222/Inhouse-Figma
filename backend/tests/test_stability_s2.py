import asyncio
import io
import zipfile

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.config import settings
from app.database import async_session_factory, init_db
from app.main import app
from app.models import Project, ProjectPage, ProjectVersion, Run, SfsRun
from app.run_manager import ConcurrentRunManager, run_manager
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


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setattr(settings, "require_byok", False)
    return ConcurrentRunManager()


async def assert_released(manager, pid, first, expected):
    async with async_session_factory() as db:
        run = (await db.scalars(select(Run).where(Run.project_id == pid))).one()
        assert run.status == expected
        assert run.finished_at is not None
        page = await db.get(ProjectPage, first)
        project = await db.get(Project, pid)
        for owner in (page, project):
            assert owner.is_running is False
            assert owner.active_run_id is None
        assert manager.active_slot_count == 0
        assert manager._tasks == manager._seq_counters == manager._seq_locks == {}
        return run, page


async def test_run_active_id(screens, manager, monkeypatch):
    _, pid, first, _ = screens
    started = asyncio.Event()

    class WaitingRunner:
        async def run(self, ctx, emit):
            started.set()
            await asyncio.Event().wait()

    monkeypatch.setattr("app.run_manager.get_agent_runner", lambda engine: WaitingRunner())
    async with async_session_factory() as db:
        run = await manager.start_run(db, USER, pid, "生成首页", [], page_id=first)
        task = manager._tasks[run.id]
        try:
            await asyncio.wait_for(started.wait(), 3)
            async with async_session_factory() as reader:
                assert run.id
                assert (await reader.get(ProjectPage, first)).active_run_id == run.id
                assert (await reader.get(Project, pid)).active_run_id == run.id
        finally:
            await manager.cancel_run(db, USER, run.id)
            await task
    await assert_released(manager, pid, first, "cancelled")


async def test_run_earlycancel(screens, manager):
    _, pid, first, _ = screens
    async with async_session_factory() as db:
        run = await manager.start_run(db, USER, pid, "生成首页", [], page_id=first)
        task = manager._tasks[run.id]
        queue = manager.bus.subscribe(run.id)
        assert await manager.cancel_run(db, USER, run.id)
        assert not manager._seq_locks  # background coroutine has not entered
        await asyncio.gather(task, return_exceptions=True)
        done = await asyncio.wait_for(queue.get(), 3)
    await assert_released(manager, pid, first, "cancelled")
    assert done["event"] == "done" and done["data"]["status"] == "cancelled"
    assert queue.get_nowait() is None


async def test_run_refresh_failure(screens, manager, monkeypatch):
    _, pid, first, _ = screens

    async def fail_refresh(run):
        raise RuntimeError("refresh secret")

    async with async_session_factory() as db:
        monkeypatch.setattr(db, "refresh", fail_refresh)
        with pytest.raises(RuntimeError, match="refresh secret"):
            await manager.start_run(db, USER, pid, "生成首页", [], page_id=first)
    run, _ = await assert_released(manager, pid, first, "failed")
    assert run.error_message_safe and "secret" not in run.error_message_safe


@pytest.mark.parametrize("fault", ["announce", "commit", "exit"])
async def test_run_announce_failure(screens, manager, monkeypatch, fault):
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.run_manager import _RunExecution

    _, pid, first, _ = screens
    append = manager._append_event
    failures = []

    class HtmlRunner:
        async def run(self, ctx, emit):
            (ctx.project_dir / "index.html").write_text(html_body("keep-version")["html"])
            return "session"

    async def fail_announcement(run_id, kind, status, title, *args, **kwargs):
        if kind == "validate" and status == "success" and "已原子落盘" in title:
            failures.append(title)
            raise OSError("trace unavailable")
        return await append(run_id, kind, status, title, *args, **kwargs)

    monkeypatch.setattr("app.run_manager.get_agent_runner", lambda engine: HtmlRunner())
    if fault == "announce":
        monkeypatch.setattr(manager, "_append_event", fail_announcement)
    elif fault == "commit":
        commit = AsyncSession.commit

        async def late_commit(db):
            published = any(isinstance(obj, ProjectVersion) for obj in db.identity_map.values())
            await commit(db)
            if published:
                failures.append(fault)
                raise OSError("lost commit acknowledgement")

        monkeypatch.setattr(AsyncSession, "commit", late_commit)
    else:
        publish = _RunExecution.commit_version

        async def late_exit(execution):
            await publish(execution)
            failures.append(fault)
            raise asyncio.CancelledError

        monkeypatch.setattr(_RunExecution, "commit_version", late_exit)
    async with async_session_factory() as db:
        run = await manager.start_run(db, USER, pid, "生成首页", [], page_id=first)
        await manager._tasks[run.id]
    assert failures
    run, page = await assert_released(manager, pid, first, "success")
    assert run.result_version == page.current_version == 1
    assert "keep-version" in (get_project_workdir(USER, pid, page_id=first) / "index.html").read_text()


async def test_dispatch_failure_after_registration(screens, manager, monkeypatch):
    from app.run_manager import _RunRequest

    _, pid, first, _ = screens
    dispatch = _RunRequest.dispatch
    queues = []

    def fail_dispatch(request, owner, run, *args):
        dispatch(request, owner, run, *args)
        queues.append(owner.bus.subscribe(run.id))
        raise RuntimeError("dispatch failed")

    monkeypatch.setattr(_RunRequest, "dispatch", fail_dispatch)
    async with async_session_factory() as db:
        with pytest.raises(RuntimeError, match="dispatch failed"):
            await manager.start_run(db, USER, pid, "生成首页", [], page_id=first)
    await assert_released(manager, pid, first, "failed")
    assert queues[0].get_nowait()["data"]["status"] == "failed"
    assert queues[0].get_nowait() is None
    assert queues[0].empty()


async def test_finish_db_error_releases_only_own_slot(screens, manager, monkeypatch):
    from app.run_manager import _RunExecution

    _, pid, first, second = screens
    executions = {}
    both_started = asyncio.Event()
    release = asyncio.Event()

    async def hold(execution):
        executions[execution.page_id] = execution
        if len(executions) == 2:
            both_started.set()
        await release.wait()

    async def skip_trace(*args):
        pass

    def unavailable():
        raise RuntimeError("terminal DB unavailable")

    monkeypatch.setattr(_RunExecution, "run_and_validate", hold)
    async with async_session_factory() as db:
        runs = [await manager.start_run(db, USER, pid, "生成", [], page_id=p) for p in (first, second)]
        tasks = [manager._tasks[run.id] for run in runs]
        try:
            await asyncio.wait_for(both_started.wait(), 3)
            with monkeypatch.context() as patch:
                patch.setattr("app.run_manager.async_session_factory", unavailable)
                patch.setattr(executions[first], "emit", skip_trace)
                tasks[0].cancel()
                with pytest.raises(RuntimeError, match="terminal DB unavailable"):
                    await tasks[0]
                await executions[first].finish()
            assert manager.active_slot_count == 1
            for mapping in (manager._tasks, manager._seq_counters, manager._seq_locks):
                assert set(mapping) == {runs[1].id}
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


async def test_start_commit_ack_lost(screens, manager, monkeypatch):
    _, pid, first, _ = screens
    async with async_session_factory() as db:
        commit = db.commit

        async def late_failure():
            await commit()
            raise OSError("lost acknowledgement")

        monkeypatch.setattr(db, "commit", late_failure)
        with pytest.raises(OSError, match="lost acknowledgement"):
            await manager.start_run(db, USER, pid, "生成首页", [], page_id=first)
    run, _ = await assert_released(manager, pid, first, "failed")
    assert run.error_code == "START_FAILED"


@pytest.mark.parametrize("operation", ["delete", "import"])
async def test_claim_excludes_writers(screens, manager, monkeypatch, operation):
    from app.run_manager import _RunRequest
    from app.services.version_write_service import page_version_write_lock, project_lifecycle_lock

    client, pid, first, _ = screens
    entered, resume = asyncio.Event(), asyncio.Event()
    claim = _RunRequest.claim_page

    async def paused_claim(*args):
        entered.set()
        await resume.wait()
        await claim(*args)

    async def wait_for_cancel(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(_RunRequest, "claim_page", paused_claim)
    monkeypatch.setattr(manager, "_execute_run_background", wait_for_cancel)
    async with async_session_factory() as db:
        start = asyncio.create_task(manager.start_run(db, USER, pid, "生成首页", [], page_id=first))
        await asyncio.wait_for(entered.wait(), 3)
        lock = project_lifecycle_lock(pid) if operation == "delete" else page_version_write_lock(first)
        acquire = lock.acquire
        waiting = asyncio.Event()

        async def observe_waiter():
            waiting.set()
            return await acquire()

        monkeypatch.setattr(lock, "acquire", observe_waiter)
        request = asyncio.create_task(
            client.delete(f"/api/projects/{pid}") if operation == "delete"
            else client.post(f"/api/pages/{first}/import-html", json=html_body("conflict"))
        )
        try:
            await asyncio.wait_for(waiting.wait(), 3)
            assert lock.locked() and not request.done()
        finally:
            resume.set()
        run = await asyncio.wait_for(start, 3)
        try:
            response = await asyncio.wait_for(request, 3)
            assert response.status_code == 409
        finally:
            task = manager._tasks[run.id]
            queue = manager.bus.subscribe(run.id)
            await manager.cancel_run(db, USER, run.id)
            await asyncio.gather(task, return_exceptions=True)
            await asyncio.wait_for(queue.get(), 3)
    await assert_released(manager, pid, first, "cancelled")


async def test_primary_screen_versions(screens):
    client, pid, first, second = screens
    for page in (first, first, second):
        response = await client.post(f"/api/pages/{page}/import-html", json=html_body("version"))
        assert response.status_code == 201
    async with async_session_factory() as db:
        project = await db.get(Project, pid)
        assert project.current_version == project.baseline_version == 2
    response = await client.post(f"/api/pages/{first}/baseline", json={"version_num": 1})
    assert response.status_code == 200
    async with async_session_factory() as db:
        project = await db.get(Project, pid)
        assert (project.current_version, project.baseline_version) == (2, 1)


async def test_sfs_skills_layout(tmp_path, monkeypatch):
    from app import sfs_manager

    backend = tmp_path / "app"
    monkeypatch.setattr(sfs_manager, "__file__", str(backend / "app" / "sfs_manager.py"))
    for root in (tmp_path, backend):
        skills = root / ".claude" / "skills"
        skills.mkdir(parents=True)
        assert sfs_manager.resolve_skills_root() == skills


async def test_deleted_project_rejects_stale_sfs_start(screens, monkeypatch):
    from fastapi import HTTPException

    from app.sfs_manager import SfsManager

    client, pid, first, _ = screens
    monkeypatch.setattr(settings, "require_byok", False)
    manager = SfsManager()
    async with async_session_factory() as db:
        page = await db.get(ProjectPage, first)
        assert (await client.delete(f"/api/projects/{pid}")).status_code == 200
        with pytest.raises(HTTPException) as error:
            await manager.start_run(db, USER, page, "upload", None, False, "", [("index.html", b"test")])
        assert error.value.status_code == 404
        assert not manager.tasks
        assert await db.scalar(select(SfsRun.id).where(SfsRun.project_id == pid)) is None


async def test_delete_primary_mirrors_next_screen(screens):
    client, pid, first, second = screens
    assert (await client.post(f"/api/pages/{first}/import-html", json=html_body("V1"))).status_code == 201
    async with async_session_factory() as db:
        page = await db.get(ProjectPage, second)
        page.session_id, page.pending_revert_note = "second", "note"
        await db.commit()
    assert (await client.delete(f"/api/pages/{first}")).status_code == 200
    async with async_session_factory() as db:
        project = await db.get(Project, pid)
        assert project.current_version == project.baseline_version == 0
        assert (project.session_id, project.pending_revert_note) == ("second", "note")


@pytest.mark.parametrize("signal", ["page", "run", "sfs"])
async def test_delete_page_rechecks_running_under_lock(screens, monkeypatch, signal):
    from app.services.version_write_service import page_version_write_lock

    client, pid, first, _ = screens
    lock = page_version_write_lock(first)
    waiting = asyncio.Event()
    acquire = lock.acquire

    async def observe():
        waiting.set()
        return await acquire()

    async with lock:
        monkeypatch.setattr(lock, "acquire", observe)
        request = asyncio.create_task(client.delete(f"/api/pages/{first}"))
        request.add_done_callback(lambda _: waiting.set())
        await asyncio.wait_for(waiting.wait(), 3)
        assert not request.done()
        async with async_session_factory() as db:
            if signal == "page":
                (await db.get(ProjectPage, first)).is_running = True
            elif signal == "run":
                db.add(Run(project_id=pid, page_id=first, user_ldap=USER, prompt="x", status="running"))
            else:
                db.add(SfsRun(project_id=pid, page_id=first, user_ldap=USER, source="html", status="running"))
            await db.commit()
    assert (await request).status_code == 409


@pytest.mark.parametrize("persistent", [False, True])
async def test_terminal_retry_and_restart(screens, manager, monkeypatch, persistent):
    from app.run_manager import _RunSlot

    _, pid, first, _ = screens
    async with async_session_factory() as db:
        run = Run(project_id=pid, page_id=first, user_ldap=USER, prompt="x", status="running")
        db.add(run)
        await db.flush()
        rid = run.id
        db.add(ProjectVersion(project_id=pid, page_id=first, version_num=1, nas_path="v1", run_id=rid))
        for owner in (await db.get(Project, pid), await db.get(ProjectPage, first)):
            owner.is_running, owner.active_run_id = True, rid
        await db.commit()
    queue = manager.bus.subscribe(rid)
    manager._active_slots[rid] = _RunSlot(pid, first, True, None)
    attempts = 0

    def flaky():
        nonlocal attempts
        attempts += 1
        if persistent or attempts == 1:
            raise RuntimeError("offline")
        return async_session_factory()

    with monkeypatch.context() as patch:
        patch.setattr("app.run_manager.async_session_factory", flaky)
        task = manager._schedule_finish(rid, "success", None, None, new_version_num=1)
        if persistent:
            with pytest.raises(RuntimeError, match="offline"):
                await task
            assert queue.get_nowait() is None
            assert manager.active_slot_count == 0
            assert attempts == 3
        else:
            await task
            assert attempts == 2
            assert queue.get_nowait()["event"] == "done"
            assert queue.get_nowait() is None
    if persistent:
        await manager.recover_orphaned_runs()
    run, _ = await assert_released(manager, pid, first, "success")
    assert run.result_version == 1 and run.error_code is run.error_message_safe is None


async def test_restart_distinguishes_committed_run(screens, manager):
    _, pid, first, second = screens
    async with async_session_factory() as db:
        runs = [Run(project_id=pid, page_id=p, user_ldap=USER, prompt="x", status="running")
                for p in (first, second)]
        db.add_all(runs)
        await db.flush()
        db.add(ProjectVersion(project_id=pid, page_id=first, version_num=1, nas_path="v1", run_id=runs[0].id))
        await db.commit()
    await manager.recover_orphaned_runs()
    async with async_session_factory() as db:
        saved, interrupted = [await db.get(Run, r.id) for r in runs]
        assert (saved.status, saved.result_version) == ("success", 1)
        assert saved.error_code is saved.error_message_safe is None
        assert interrupted.status == "failed" and interrupted.error_code == "SERVER_RESTART"


@pytest.mark.parametrize("fault", ["get", "dispatch", "cancel"])
async def test_sfs_start_compensation(screens, monkeypatch, fault):
    from app.sfs_manager import SfsManager

    client, pid, first, _ = screens
    manager = SfsManager()
    monkeypatch.setattr(settings, "require_byok", False)

    async def fail_get(*args):
        raise RuntimeError("secret")

    def dispatch(coro, **kwargs):
        if kwargs.get("name", "").startswith("sfs-run-"):
            raise RuntimeError("secret")
        return asyncio.get_running_loop().create_task(coro, **kwargs)

    async with async_session_factory() as db:
        page = await db.get(ProjectPage, first)
        start = manager.start_run(db, USER, page, "upload", None, False, "", [("index.html", b"test")])
        if fault == "cancel":
            run = await start
            task = manager.tasks[run.id]
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            async with asyncio.timeout(2):
                while manager.tasks:
                    await asyncio.sleep(0.01)
        else:
            with monkeypatch.context() as patch:
                if fault == "get":
                    patch.setattr(manager, "get_run", fail_get)
                else:
                    patch.setattr(asyncio, "create_task", dispatch)
                with pytest.raises(RuntimeError, match="secret"):
                    await start
    async with async_session_factory() as db:
        run = (await db.scalars(select(SfsRun).where(SfsRun.project_id == pid))).one()
        assert run.status == "failed" and run.finished_at
        assert run.error_message_safe and "secret" not in run.error_message_safe
    assert not manager.tasks
    assert (await client.delete(f"/api/projects/{pid}")).status_code == 200


@pytest.mark.parametrize("persistent", [False, True])
async def test_sfs_terminal_retry(screens, monkeypatch, persistent):
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.sfs_manager import SfsManager

    _, pid, first, _ = screens
    manager = SfsManager()
    async with async_session_factory() as db:
        run = SfsRun(project_id=pid, page_id=first, user_ldap=USER, source="upload", status="running")
        db.add(run)
        await db.commit()
    queue = manager.bus.subscribe(run.id)
    commit = AsyncSession.commit
    attempts = 0

    async def flaky(db):
        nonlocal attempts
        attempts += 1
        if persistent or attempts == 1:
            raise RuntimeError("offline")
        await commit(db)

    monkeypatch.setattr(AsyncSession, "commit", flaky)
    await manager._finish(run.id, "success", None, "upload", "document", [])
    async with async_session_factory() as db:
        saved = await db.get(SfsRun, run.id)
        if persistent:
            assert attempts == 3 and saved.status == "running"
        else:
            assert attempts == 2 and saved.status == "success" and saved.markdown == "document"
            assert queue.get_nowait()["event"] == "done"
        assert queue.get_nowait() is None
