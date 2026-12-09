from __future__ import annotations

from pathlib import Path
from typing import AsyncGenerator

from sqlalchemy import event, text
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


async def init_db() -> None:
    from app import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if settings.database_url.startswith("sqlite"):
            await conn.execute(text("PRAGMA journal_mode=WAL;"))
            # Non-destructive lightweight column migrations for existing local dev DBs
            sqlite_migrations = {
                "project_versions": [
                    ("parent_version", "INTEGER NOT NULL DEFAULT 0"),
                ],
                "elements": [
                    ("purpose", "TEXT NOT NULL DEFAULT ''"),
                    ("behavior", "TEXT NOT NULL DEFAULT ''"),
                    ("appearance_desc", "TEXT"),
                    ("effect_desc", "TEXT"),
                    ("interaction_desc", "TEXT"),
                    ("base_width", "INTEGER"),
                    ("base_height", "INTEGER"),
                ],
                "runs": [
                    ("error_code", "VARCHAR(64)"),
                ],
                "user_settings": [
                    ("preferred_model", "VARCHAR(120)"),
                    ("deconstruct_model", "VARCHAR(120)"),
                    ("gateway_base_url", "VARCHAR(256)"),
                    ("deconstruct_api_key_encrypted", "TEXT"),
                    ("deconstruct_api_key_masked", "VARCHAR(32)"),
                    ("harness_json", "TEXT"),
                ],
            }
            for tbl, cols in sqlite_migrations.items():
                cols_res = await conn.execute(text(f"PRAGMA table_info({tbl});"))
                existing_cols = {row[1] for row in cols_res.fetchall()}
                for col_name, col_ddl in cols:
                    if col_name not in existing_cols:
                        await conn.execute(text(f"ALTER TABLE {tbl} ADD COLUMN {col_name} {col_ddl};"))
        else:
            # PostgreSQL non-destructive column migrations (IF NOT EXISTS)
            pg_ddls = [
                "ALTER TABLE project_versions ADD COLUMN IF NOT EXISTS parent_version INTEGER NOT NULL DEFAULT 0;",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS purpose TEXT NOT NULL DEFAULT '';",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS behavior TEXT NOT NULL DEFAULT '';",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS appearance_desc TEXT;",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS effect_desc TEXT;",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS interaction_desc TEXT;",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS base_width INTEGER;",
                "ALTER TABLE elements ADD COLUMN IF NOT EXISTS base_height INTEGER;",
                "ALTER TABLE runs ADD COLUMN IF NOT EXISTS error_code VARCHAR(64);",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS preferred_model VARCHAR(120);",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS deconstruct_model VARCHAR(120);",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS gateway_base_url VARCHAR(256);",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS deconstruct_api_key_encrypted TEXT;",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS deconstruct_api_key_masked VARCHAR(32);",
                "ALTER TABLE user_settings ADD COLUMN IF NOT EXISTS harness_json TEXT;",
            ]
            for ddl in pg_ddls:
                await conn.execute(text(ddl))
