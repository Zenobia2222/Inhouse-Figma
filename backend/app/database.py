from __future__ import annotations

from pathlib import Path
from typing import AsyncGenerator

from sqlalchemy import event, select, text, update
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import settings


class Base(DeclarativeBase):
    pass


def _ensure_sqlite_parent_dir(url: str) -> None:
    if url.startswith("sqlite+aiosqlite:///"):
        db_file = url.replace("sqlite+aiosqlite:///", "", 1)
        Path(db_file).parent.mkdir(parents=True, exist_ok=True)


def create_engine_from_url(url: str) -> AsyncEngine:
    _ensure_sqlite_parent_dir(url)
    is_sqlite = url.startswith("sqlite")
    kwargs: dict = {
        "echo": False,
        "future": True,
    }
    if is_sqlite:
        kwargs["connect_args"] = {"timeout": 30}
    else:
        kwargs["pool_size"] = 20
        kwargs["max_overflow"] = 20
        kwargs["pool_pre_ping"] = True

    eng = create_async_engine(url, **kwargs)

    if is_sqlite:
        @event.listens_for(eng.sync_engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA busy_timeout=15000;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

    return eng


engine: AsyncEngine = create_engine_from_url(settings.database_url)
async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_factory() as session:
        yield session


async def _migrate_legacy_projects_to_pages() -> None:
    """Idempotently ensure every Project has >=1 screen page and 1 unique flow page, backfilling page_id."""
    from app.models import Project, ProjectDesign, ProjectPage, ProjectVersion, Run, SfsRun

    async with async_session_factory() as db:
        proj_res = await db.execute(select(Project))
        projects = list(proj_res.scalars().all())
        if not projects:
            return

        changed = False
        for proj in projects:
            pages_res = await db.execute(
                select(ProjectPage)
                .where(ProjectPage.project_id == proj.id)
                .order_by(ProjectPage.sort_order.asc(), ProjectPage.created_at.asc())
            )
            pages = list(pages_res.scalars().all())
            screen_pages = [p for p in pages if p.page_type == "screen"]
            flow_pages = [p for p in pages if p.page_type == "flow"]

            if not screen_pages:
                default_screen = ProjectPage(
                    project_id=proj.id,
                    name="页面 1",
                    slug="page_1",
                    page_type="screen",
                    sort_order=0,
                    session_id=proj.session_id,
                    current_version=proj.current_version,
                    baseline_version=proj.baseline_version,
                    pending_revert_note=proj.pending_revert_note,
                    is_running=False,
                    active_run_id=None,
                )
                db.add(default_screen)
                await db.flush()
                screen_pages.append(default_screen)
                changed = True
            else:
                default_screen = screen_pages[0]

            if not flow_pages:
                flow_page = ProjectPage(
                    project_id=proj.id,
                    name="联调原型",
                    slug="flow",
                    page_type="flow",
                    sort_order=9999,
                    current_version=0,
                    baseline_version=0,
                    is_running=False,
                    active_run_id=None,
                )
                db.add(flow_page)
                await db.flush()
                changed = True

            # Backfill legacy NULL page_id rows to default_screen.id
            for tbl in (ProjectVersion, Run, ProjectDesign, SfsRun):
                res = await db.execute(
                    update(tbl)
                    .where(tbl.project_id == proj.id, tbl.page_id.is_(None))
                    .values(page_id=default_screen.id)
                )
                if res.rowcount and res.rowcount > 0:
                    changed = True

        if changed:
            await db.commit()


async def init_db() -> None:
    from app import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if settings.database_url.startswith("sqlite"):
            await conn.execute(text("PRAGMA journal_mode=WAL;"))
            # Non-destructive lightweight column migrations for existing local dev DBs
            sqlite_migrations = {
                "project_pages": [("origin_kind", "VARCHAR(16) NOT NULL DEFAULT 'manual'")],
                "project_versions": [
                    ("is_deleted", "BOOLEAN NOT NULL DEFAULT 0"),
                    ("parent_version", "INTEGER NOT NULL DEFAULT 0"),
                    ("page_id", "VARCHAR(40)"),
                    ("commit_message", "VARCHAR(240) NOT NULL DEFAULT ''"),
                    ("suggested_commit_message", "VARCHAR(240) NOT NULL DEFAULT ''"),
                ],
                "elements": [
                    ("purpose", "TEXT NOT NULL DEFAULT ''"),
                    ("behavior", "TEXT NOT NULL DEFAULT ''"),
                    ("appearance_desc", "TEXT"),
                    ("effect_desc", "TEXT"),
                    ("interaction_desc", "TEXT"),
                    ("base_width", "INTEGER"),
                    ("base_height", "INTEGER"),
                    ("element_kind", "VARCHAR(16)"),
                ],
                "runs": [
                    ("run_kind", "VARCHAR(16) NOT NULL DEFAULT 'prototype'"),
                    ("assembly_plan_id", "VARCHAR(40)"),
                    ("mode", "VARCHAR(24) NOT NULL DEFAULT 'auto'"),
                    ("error_code", "VARCHAR(64)"),
                    ("page_id", "VARCHAR(40)"),
                    ("source_page_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
                    ("mastergo_bundle_id", "VARCHAR(48)"),
                    ("viewport_width", "INTEGER"),
                    ("viewport_height", "INTEGER"),
                ],
                "project_designs": [
                    ("page_id", "VARCHAR(40)"),
                ],
                "sfs_runs": [
                    ("page_id", "VARCHAR(40)"),
                ],
                "user_settings": [
                    ("preferred_model", "VARCHAR(120)"),
                    ("deconstruct_model", "VARCHAR(120)"),
                    ("gateway_base_url", "VARCHAR(256)"),
                    ("deconstruct_api_key_encrypted", "TEXT"),
                    ("deconstruct_api_key_masked", "VARCHAR(32)"),
                    ("mastergo_token_encrypted", "TEXT"),
                    ("mastergo_token_masked", "VARCHAR(32)"),
                    ("harness_json", "TEXT"),
                ],
            }
            for tbl, cols in sqlite_migrations.items():
                cols_res = await conn.execute(text(f"PRAGMA table_info({tbl});"))
                existing_cols = {row[1] for row in cols_res.fetchall()}
                for col_name, col_ddl in cols:
                    if col_name not in existing_cols:
                        await conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col_name} {col_ddl};"))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_runs_assembly_plan_id ON runs (assembly_plan_id)"))
            # Rebuild project_versions if legacy uq_project_version_num constraint exists
            ddl_res = await conn.execute(
                text("SELECT sql FROM sqlite_master WHERE type='table' AND name='project_versions';")
            )
            ddl_row = ddl_res.fetchone()
            if ddl_row and ddl_row[0] and "uq_project_version_num" in ddl_row[0]:
                await conn.execute(text("PRAGMA foreign_keys=OFF;"))
                await conn.execute(
                    text(
                        """
                        CREATE TABLE project_versions_v2 (
                            id VARCHAR(40) NOT NULL PRIMARY KEY,
                            project_id VARCHAR(40) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                            page_id VARCHAR(40) REFERENCES project_pages(id) ON DELETE CASCADE,
                            version_num INTEGER NOT NULL,
                            is_deleted BOOLEAN NOT NULL DEFAULT 0,
                            parent_version INTEGER NOT NULL DEFAULT 0,
                            nas_path VARCHAR(512) NOT NULL,
                            referenced_hashes TEXT NOT NULL DEFAULT '[]',
                            run_id VARCHAR(40),
                            prompt_summary VARCHAR(240) NOT NULL DEFAULT '',
                            commit_message VARCHAR(240) NOT NULL DEFAULT '',
                            suggested_commit_message VARCHAR(240) NOT NULL DEFAULT '',
                            created_at DATETIME NOT NULL,
                            CONSTRAINT uq_page_version_num UNIQUE (page_id, version_num)
                        );
                        """
                    )
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO project_versions_v2
                            (id, project_id, page_id, version_num, is_deleted, parent_version, nas_path, referenced_hashes, run_id, prompt_summary, commit_message, suggested_commit_message, created_at)
                        SELECT id, project_id, page_id, version_num, is_deleted, parent_version, nas_path, referenced_hashes, run_id, prompt_summary, commit_message, suggested_commit_message, created_at
                        FROM project_versions;
                        """
                    )
                )
                await conn.execute(text("DROP TABLE project_versions;"))
                await conn.execute(text("ALTER TABLE project_versions_v2 RENAME TO project_versions;"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_project_versions_project_id ON project_versions (project_id);"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_project_versions_page_id ON project_versions (page_id);"))
                await conn.execute(text("PRAGMA foreign_keys=ON;"))
        else:
            # PostgreSQL non-destructive column migrations (IF NOT EXISTS)
            pg_ddls = [
                "ALTER TABLE project_pages ADD COLUMN IF NOT EXISTS origin_kind VARCHAR(16) NOT NULL DEFAULT 'manual'",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS run_kind VARCHAR(16) NOT NULL DEFAULT 'prototype'",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS assembly_plan_id VARCHAR(40)",
                "CREATE INDEX IF NOT EXISTS ix_runs_assembly_plan_id ON runs (assembly_plan_id)",
                "ALTER TABLE project_versions ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT FALSE;",
                "ALTER TABLE project_versions ADD COLUMN IF NOT EXISTS parent_version INTEGER NOT NULL DEFAULT 0;",
                "ALTER TABLE project_versions ADD COLUMN IF NOT EXISTS page_id VARCHAR(40);",
                "ALTER TABLE project_versions ADD COLUMN IF NOT EXISTS commit_message VARCHAR(240) NOT NULL DEFAULT '';",
                "ALTER TABLE project_versions ADD COLUMN IF NOT EXISTS suggested_commit_message VARCHAR(240) NOT NULL DEFAULT '';",
                "ALTER TABLE project_versions DROP CONSTRAINT IF EXISTS uq_project_version_num;",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_page_version_num ON project_versions (page_id, version_num);",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS purpose TEXT NOT NULL DEFAULT '';",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS behavior TEXT NOT NULL DEFAULT '';",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS appearance_desc TEXT;",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS effect_desc TEXT;",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS interaction_desc TEXT;",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS base_width INTEGER;",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS base_height INTEGER;",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS element_kind VARCHAR(16);",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS error_code VARCHAR(64);",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS mode VARCHAR(24) NOT NULL DEFAULT 'auto';",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS page_id VARCHAR(40);",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS source_page_ids_json TEXT NOT NULL DEFAULT '[]';",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS mastergo_bundle_id VARCHAR(48);",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS viewport_width INTEGER;",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS viewport_height INTEGER;",
                "CREATE INDEX IF NOT EXISTS ix_runs_mastergo_bundle_id ON runs (mastergo_bundle_id);",
                "ALTER TABLE project_designs ADD COLUMN IF NOT EXISTS page_id VARCHAR(40);",
                "ALTER TABLE sfs_runs ADD COLUMN IF NOT EXISTS page_id VARCHAR(40);",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS preferred_model VARCHAR(120);",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS deconstruct_model VARCHAR(120);",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS gateway_base_url VARCHAR(256);",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS deconstruct_api_key_encrypted TEXT;",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS deconstruct_api_key_masked VARCHAR(32);",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS mastergo_token_encrypted TEXT;",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS mastergo_token_masked VARCHAR(32);",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS harness_json TEXT;",
            ]
            for ddl in pg_ddls:
                await conn.execute(text(ddl))

    await _migrate_legacy_projects_to_pages()
