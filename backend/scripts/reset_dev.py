#!/usr/bin/env python3
"""Reset this dev environment to a fresh-install state:

- Drops & recreates all Postgres tables (schema is rebuilt + preset elements reseeded on next
  app startup, since `app.main.lifespan` always calls `init_db()` + `seed_preset_elements()`).
- Wipes local scratch dirs: STORAGE_WORK_DIR (per-run workdirs) and CC_HOME_ROOT (per-user
  Claude Code session homes).
- Wipes the shared NAS storage dir's known subfolders: `assets/` (uploaded/cropped images) and
  `workspaces/` (project version snapshots) under STORAGE_NAS_DIR.

This is destructive and NOT scoped to just your own data — it resets the whole dev environment
for every user who points at the same DATABASE_URL / STORAGE_NAS_DIR. Requires `--yes` to run
unattended; otherwise prompts for interactive confirmation.

Usage:
    cd backend && ENV_FILE=.env.dev .venv/bin/python scripts/reset_dev.py [--yes]
"""
from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402
from app.database import Base, create_engine_from_url  # noqa: E402

NAS_SUBDIRS = ("assets", "workspaces")


def _rmtree_contents(dir_path: Path) -> int:
    """Remove all entries inside `dir_path` (not the dir itself). Returns count removed."""
    if not dir_path.is_dir():
        return 0
    n = 0
    for child in dir_path.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
        n += 1
    return n


async def _drop_and_recreate_schema() -> None:
    if settings.database_url.startswith("sqlite"):
        db_file = settings.database_url.replace("sqlite+aiosqlite:///", "", 1)
        for suffix in ("", "-wal", "-shm"):
            Path(db_file + suffix).unlink(missing_ok=True)
        print(f"[db] removed sqlite file(s) at {db_file}")
        return

    from app import models  # noqa: F401  (ensure all tables are registered on Base.metadata)

    engine = create_engine_from_url(settings.database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()
    print(f"[db] dropped & recreated all tables on {settings.database_url.split('@')[-1]}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yes", action="store_true", help="skip interactive confirmation")
    args = parser.parse_args()

    work_dir = Path(settings.storage_work_dir)
    cc_home_dir = Path(settings.cc_home_root)
    nas_dir = Path(settings.storage_nas_dir)

    print("即将执行破坏性 RESET，将清空：")
    print(f"  - 数据库: {settings.database_url.split('@')[-1] if '@' in settings.database_url else settings.database_url}")
    print(f"  - 本地工作区: {work_dir}")
    print(f"  - 本地 CC Home: {cc_home_dir}")
    for sub in NAS_SUBDIRS:
        print(f"  - NAS 共享目录: {nas_dir / sub}")
    print("此操作对所有连接同一数据库/NAS 的用户生效，不可撤销。")

    if not args.yes:
        reply = input("确认继续吗？输入 'reset' 以确认: ").strip()
        if reply != "reset":
            print("已取消。")
            return

    asyncio.run(_drop_and_recreate_schema())

    for d in (work_dir, cc_home_dir):
        n = _rmtree_contents(d)
        print(f"[local] cleared {n} item(s) under {d}")

    for sub in NAS_SUBDIRS:
        d = nas_dir / sub
        n = _rmtree_contents(d)
        print(f"[nas] cleared {n} item(s) under {d}")

    print("完成。重启后端进程即可自动重建表结构并重新播种预置素材。")


if __name__ == "__main__":
    main()
