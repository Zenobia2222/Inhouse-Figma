import json
import shutil
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import async_sessionmaker


@pytest.fixture
def storage(tmp_path, monkeypatch):
    from app import storage

    monkeypatch.setattr(storage.settings, "storage_nas_dir", str(tmp_path / "nas"))
    monkeypatch.setattr(storage.settings, "storage_work_dir", str(tmp_path / "work"))
    return storage


@pytest.fixture
def database(tmp_path, monkeypatch):
    from app import database

    url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    engine = database.create_engine_from_url(url)
    monkeypatch.setattr(database.settings, "database_url", url)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "async_session_factory", async_sessionmaker(engine, expire_on_commit=False))
    return database


@pytest.mark.asyncio
async def test_upgrade_twice(database):
    await database.init_db()
    async with database.engine.begin() as conn:
        for sql in (
            "DROP TABLE assembly_messages", "DROP TABLE assembly_plans", "DROP TABLE assembly_sessions",
            "DROP INDEX ix_runs_assembly_plan_id", "ALTER TABLE runs DROP COLUMN assembly_plan_id",
            "ALTER TABLE runs DROP COLUMN run_kind", "ALTER TABLE project_pages DROP COLUMN origin_kind",
        ):
            await conn.execute(text(sql))
    await database.init_db()
    await database.init_db()

    def verify(conn):
        schema = inspect(conn)
        assert {"assembly_messages", "assembly_sessions", "assembly_plans"} <= set(schema.get_table_names())
        for table, column, default in (
            ("runs", "run_kind", "'prototype'"), ("project_pages", "origin_kind", "'manual'"),
            ("runs", "assembly_plan_id", None),
        ):
            assert next(c for c in schema.get_columns(table) if c["name"] == column)["default"] == default
        assert any(i["column_names"] == ["assembly_plan_id"] for i in schema.get_indexes("runs"))

    async with database.engine.connect() as conn:
        await conn.run_sync(verify)
    await database.engine.dispose()


@pytest.mark.parametrize("modular", [False, True])
def test_freeze_drift_and_mount_after_delete(storage, modular):
    from app.schemas import AssemblySourceSnapshot

    src = storage.get_nas_version_src_dir("u", "p", 1, "page")
    directory = src if modular else src.parent
    directory.mkdir(parents=True)
    a, b = "a" * 64, "b" * 64
    for h in (a, b):
        storage.get_nas_element_image_path(h).write_bytes(b"png")
    html = f'<img src="./assets/{a}.png">'
    (directory / "index.html").write_text(html)
    if modular:
        (src.parent / "index.html").write_text("compiled")
        (src / "views").mkdir()
        (src / "views/home.js").write_text("home")
    (src.parent / "visual_overrides.js").write_text("styles")
    source = dict(page_id="page", version_num=1, version_id="v", source_instance_id="one",
                  slug="home", referenced_hashes=json.dumps([b]))
    snapshots, fingerprint = storage.freeze_assembly_source_snapshots("u", "p", "session", [source])
    sp = AssemblySourceSnapshot.model_validate(snapshots[0]).model_dump()
    frozen = Path(sp["snapshot_dir"])
    (frozen / ".tmp").write_text("ignored")
    assert len(fingerprint) == 64 and storage.compute_dir_content_digest(frozen) == sp["content_digest"]
    assert not storage.check_source_snapshot_drift("u", "p", sp, 1, "v")
    assert storage.check_source_snapshot_drift("u", "p", sp, 2, "v2")
    assert storage.check_source_snapshot_drift("u", "p", sp, 1, "replacement")
    (directory / "index.html").write_text("redesign")
    assert storage.check_source_snapshot_drift("u", "p", sp, 1, "v")
    with pytest.raises(FileExistsError):
        storage.freeze_assembly_source_snapshots("u", "p", "session", [source])
    shutil.rmtree(src.parent)
    assert storage.check_source_snapshot_drift("u", "p", sp, 1, None)
    mounted, hashes = storage.mount_frozen_snapshots_to_workdir("u", "p", "out", snapshots)
    dest = storage.get_project_workdir("u", "p", "out") / mounted[0]["root_path"]
    assert hashes == [a, b]
    assert (dest / "index.html").read_text() == html
    assert (dest / "visual_overrides.js").read_text() == "styles"
    if modular:
        assert (dest / "views/home.js").read_text() == "home"
    (frozen / "index.html").write_text("tampered")
    with pytest.raises(ValueError, match="指纹"):
        storage.mount_frozen_snapshots_to_workdir("u", "p", "out", snapshots)


def test_shared_prompt(tmp_path):
    from app.assembly_contract import build_assembly_prompt_section
    from app.runners.base import AgentRunContext
    from app.runners.cc_cli import _build_cc_prompt
    from app.runners.codex_cli import _build_minimal_codex_prompt
    from app.schemas import AssemblyPlanPayload

    plan = AssemblyPlanPayload(
        title="记录工作台", entry_source="one", shell_strategy="共用顶栏", assumptions=["离线操作"],
        connections=[dict(trigger=dict(source_instance_id="one", pf_id="open", label="查看"),
                          target=dict(source_instance_id="two"), action="navigate", payload={"id": 42})],
        shared_state=[{"key": "recordId"}],
    ).model_dump()
    pages = [dict(name="列表", slug="list", source_instance_id="one", files=["list.js"])]
    assets = [{"export_asset_path": "./assets/example.svg"}]
    ctx = AgentRunContext("r", "p", "u", tmp_path, "组合", None, 0, None,
                          run_kind="assembly", assembly_plan=plan,
                          elements_manifest=dict(source_pages=pages, inherited_assets=assets))
    section = build_assembly_prompt_section(pages, assets, plan)
    for token in ("记录工作台", "one", "open", "查看", "two", "navigate", "42", "recordId",
                  "共用顶栏", "离线操作", ".pf-page-list", "list.js", "example.svg"):
        assert token in section
    assert section in _build_cc_prompt(ctx)
    assert section in _build_minimal_codex_prompt(ctx)


@pytest.mark.asyncio
async def test_screen_source_ids_require_assembly_and_freeze_before_launch(database, storage, monkeypatch):
    from app.models import Project, ProjectPage, ProjectVersion
    from app.run_manager import ConcurrentRunManager

    await database.init_db()
    monkeypatch.setattr(database.settings, "require_byok", False)
    manager = ConcurrentRunManager()
    execute = AsyncMock()
    monkeypatch.setattr(manager, "_execute_run_background", execute)
    html = storage.get_nas_version_html_path("u", "p", 1, "src")
    html.parent.mkdir(parents=True)
    html.write_text("original")
    async with database.async_session_factory() as db:
        db.add(Project(id="p", owner_ldap="u", name="test"))
        await db.flush()
        db.add(ProjectPage(id="src", project_id="p", name="source", current_version=1))
        db.add(ProjectPage(id="out", project_id="p", name="result", origin_kind="assembly", slug="result"))
        await db.flush()
        db.add(ProjectVersion(id="v", project_id="p", page_id="src", version_num=1, nas_path=str(html)))
        await db.commit()
        with pytest.raises(HTTPException) as exc:
            await manager.start_run(db, "u", "p", "test", [], page_id="out", source_page_ids=["src"])
        assert exc.value.status_code == 400
        run = await manager.start_run(db, "u", "p", "test", [], page_id="out",
                                      run_kind="assembly", source_page_ids=["src"])
        html.write_text("changed")
        await manager._tasks[run.id]
        snapshot = execute.await_args.kwargs["frozen_snapshots"][0]
        assert snapshot["version_id"] == "v"
        assert (Path(snapshot["snapshot_dir"]) / "index.html").read_text() == "original"
    await database.engine.dispose()


@pytest.mark.asyncio
async def test_prepare_assembly_atomic_launch(database, monkeypatch):
    from app.models import Project, ProjectPage, Run
    from app.run_manager import ConcurrentRunManager, determine_generation_mode

    assert determine_generation_mode("screen", False, "assembly") == "multi_screen"
    assert determine_generation_mode("screen", False) == "single_page"
    await database.init_db()
    monkeypatch.setattr(database.settings, "require_byok", False)
    manager = ConcurrentRunManager()
    execute = AsyncMock()
    monkeypatch.setattr(manager, "_execute_run_background", execute)
    async with database.async_session_factory() as db:
        db.add(Project(id="p", owner_ldap="u", name="test"))
        await db.commit()
        for commit in (False, True):
            page = ProjectPage(project_id="p", name="result", origin_kind="assembly")
            db.add(page)
            await db.flush()
            with pytest.raises(HTTPException) as exc:
                await manager.start_run(db, "u", "p", "test", [], page_id=page.id, mode="redesign")
            assert exc.value.status_code == 409
            run = await manager.prepare_assembly_run_in_tx(
                db, "u", "p", page.id, "apl", [{"page_id": "deleted"}], {"title": "test"}
            )
            assert run.mode == "create" and run.run_kind == "assembly" and run.assembly_plan_id == "apl"
            assert page.active_run_id == run.id and not manager._tasks
            run_id = run.id
            if not commit:
                await db.rollback()
                assert manager._active_slots == 0 and await db.get(Run, run_id) is None
                execute.assert_not_called()
                continue
            await db.commit()
            await manager._tasks[run_id]
            execute.assert_awaited_once()
            assert execute.await_args.kwargs["frozen_snapshots"] == [{"page_id": "deleted"}]
            assert execute.await_args.kwargs["assembly_plan_payload"] == {"title": "test"}
            assert execute.await_args.kwargs["run_kind"] == "assembly"
    await database.engine.dispose()
