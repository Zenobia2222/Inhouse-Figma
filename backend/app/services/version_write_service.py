"""Serialize page writers and reserve a DB version before accessing NAS."""

import asyncio
import shutil
from collections.abc import AsyncIterator, Callable
from contextlib import ExitStack, asynccontextmanager
from uuid import uuid4
from weakref import WeakValueDictionary

from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ProjectPage, ProjectVersion
from app.storage import get_nas_project_versions_dir

_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def page_version_write_lock(page_id: str) -> asyncio.Lock:
    # Waiters and the current holder keep the lock alive. Retire idle locks.
    return _locks.setdefault(page_id, asyncio.Lock())


async def _reserve_version(
    db: AsyncSession, project_id: str, page_id: str | None, redesign: bool
) -> tuple[ProjectVersion, ProjectPage | None]:
    page = None
    if page_id:
        # Refresh ORM state loaded by ownership checks before waiting.
        result = await db.execute(
            select(ProjectPage)
            .where(ProjectPage.id == page_id, ProjectPage.project_id == project_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        page = result.scalar_one()
    scope = (
        ProjectVersion.page_id == page_id
        if page_id
        else ProjectVersion.project_id == project_id
    )
    result = await db.execute(select(func.max(ProjectVersion.version_num)).where(scope))
    latest = result.scalar_one() or 0
    if redesign:
        if latest != 1:
            raise ValueError("redesign requires a single V1")
        result = await db.execute(
            select(ProjectVersion)
            .where(
                ProjectVersion.page_id == page_id,
                ProjectVersion.project_id == project_id,
                ProjectVersion.version_num == 1,
            )
            .with_for_update()
        )
        row = result.scalar_one()
    else:
        row = ProjectVersion(
            project_id=project_id, page_id=page_id, version_num=latest + 1, nas_path=""
        )
        db.add(row)
    await db.flush()
    return row, page


@asynccontextmanager
async def version_write(
    db: AsyncSession,
    user: str,
    project_id: str,
    page_id: str | None,
    *,
    archive_existing: Callable[[], None] | None = None,
) -> AsyncIterator[tuple[ProjectVersion, ProjectPage | None, ExitStack]]:
    """Reserve a new number or update the sole V1 in place for redesign.

    Callers publish via atomic temporary files/trees inside the exclusively
    created directory. Rollback callbacks run before releasing the page lock.
    """
    async with page_version_write_lock(page_id or project_id):
        try:
            row, page = await _reserve_version(
                db, project_id, page_id, archive_existing is not None
            )
            root = get_nas_project_versions_dir(user, project_id, page_id)
            target = root / f"v{row.version_num}"
            row.nas_path = str(target / "index.html")
            backup = None
            with ExitStack() as undo:
                if archive_existing is not None and target.exists():
                    archive_existing()
                    # Retain the original if even the restore rename fails.
                    backup = root / f".redesign-{uuid4().hex}"
                    target.rename(backup)
                    undo.callback(backup.rename, target)
                target.mkdir(exist_ok=False)
                undo.callback(shutil.rmtree, target)
                yield row, page, undo

                # A wrapper may raise after SQLAlchemy has already committed.
                # Disarm cleanup as soon as the transaction is durable.
                def committed(session):
                    undo.pop_all()

                event.listen(db.sync_session, "after_commit", committed)
                try:
                    await db.commit()
                finally:
                    event.remove(db.sync_session, "after_commit", committed)
            if backup is not None:
                shutil.rmtree(backup, ignore_errors=True)
        except BaseException:
            await db.rollback()
            raise
