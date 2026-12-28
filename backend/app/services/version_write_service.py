"""Serialize page writers and reserve a DB version before accessing NAS."""

import asyncio
import logging
import shutil
from collections.abc import AsyncIterator, Callable
from contextlib import ExitStack, asynccontextmanager
from uuid import uuid4
from weakref import WeakValueDictionary

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session_factory
from app.models import Project, ProjectPage, ProjectVersion
from app.storage import get_nas_project_versions_dir

logger = logging.getLogger(__name__)

_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


class ProjectRWLock:
    """Writer-preferring lock. State changes never yield on the event loop."""

    def __init__(self):
        self._changed = asyncio.Event()
        self._readers = self._waiting = 0
        self._writing = False

    def locked(self) -> bool:
        return self._writing or self._readers > 0

    def _notify(self):
        self._changed.set()
        self._changed.clear()

    @asynccontextmanager
    async def shared(self):
        while self._writing or self._waiting:
            await self._changed.wait()
        self._readers += 1
        try:
            yield
        finally:
            self._readers -= 1
            if not self._readers:
                self._notify()

    def exclusive(self):
        return self

    async def acquire(self):
        self._waiting += 1
        try:
            while self.locked():
                await self._changed.wait()
            self._writing = True
            return True
        finally:
            self._waiting -= 1
            if not self._writing:  # cancelled writer may have blocked readers
                self._notify()

    def release(self):
        if not self._writing:
            raise RuntimeError("Project write lock is not acquired")
        self._writing = False
        self._notify()

    async def __aenter__(self):
        await self.acquire()
        return self

    async def __aexit__(self, *exc):
        self.release()


_project_locks: WeakValueDictionary[str, ProjectRWLock] = WeakValueDictionary()


def project_rw_lock(project_id: str) -> ProjectRWLock:
    return _project_locks.setdefault(project_id, ProjectRWLock())


def project_lifecycle_lock(project_id: str) -> ProjectRWLock:
    return project_rw_lock(project_id).exclusive()


async def require_live_project(db: AsyncSession, project_id: str) -> None:
    # Query the database even if ownership checks cached the ORM object.
    if await db.scalar(select(Project.id).where(Project.id == project_id)) is None:
        raise HTTPException(status_code=404, detail="项目不存在或无访问权限")


async def is_primary_screen(db: AsyncSession, page: ProjectPage) -> bool:
    if page.page_type != "screen":
        return False
    first = await db.scalar(
        select(ProjectPage.id)
        .where(ProjectPage.project_id == page.project_id, ProjectPage.page_type == "screen")
        .order_by(ProjectPage.sort_order, ProjectPage.created_at)
        .limit(1)
    )
    return first == page.id


def page_version_write_lock(page_id: str) -> asyncio.Lock:
    # Waiters and the current holder keep the lock alive. Retire idle locks.
    return _locks.setdefault(page_id, asyncio.Lock())


async def _latest_version_number(db: AsyncSession, project_id: str, page_id: str | None) -> int:
    """Include deleted versions so their numbers remain reserved."""
    scope = (
        ProjectVersion.page_id == page_id
        if page_id
        else ProjectVersion.project_id == project_id
    )
    result = await db.execute(select(func.max(ProjectVersion.version_num)).where(scope))
    return result.scalar_one() or 0


async def require_redesign_v1(db: AsyncSession, project_id: str, page_id: str | None) -> ProjectVersion:
    """Lock the live V1 only if no later version has ever been created."""
    if await _latest_version_number(db, project_id, page_id) == 1:
        result = await db.execute(
            select(ProjectVersion)
            .where(
                ProjectVersion.page_id == page_id,
                ProjectVersion.project_id == project_id,
                ProjectVersion.version_num == 1,
                ProjectVersion.is_deleted.is_(False),
            )
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        row = result.scalar_one_or_none()
        if row is not None:
            return row
    raise HTTPException(
        status_code=409,
        detail="从零重构仅在页面只有有效 V1 时可用；生成 V2 或更高版本后将无法再次启动。",
    )


async def _reserve_version(
    db: AsyncSession, project_id: str, page_id: str | None, redesign: bool
) -> tuple[ProjectVersion, ProjectPage | None]:
    await require_live_project(db, project_id)
    page = None
    if page_id:
        # Refresh ORM state loaded by ownership checks before waiting.
        result = await db.execute(
            select(ProjectPage)
            .where(ProjectPage.id == page_id, ProjectPage.project_id == project_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        page = result.scalar_one_or_none()
        if page is None:
            raise HTTPException(status_code=404, detail="页面不存在")
    if redesign:
        row = await require_redesign_v1(db, project_id, page_id)
    else:
        latest = await _latest_version_number(db, project_id, page_id)
        row = ProjectVersion(
            project_id=project_id, page_id=page_id, version_num=latest + 1, nas_path=""
        )
        db.add(row)
    await db.flush()
    return row, page


async def _commit_snapshot(
    db: AsyncSession,
    row: ProjectVersion,
    old_path: str,
    archive_existing: Callable[[str], None] | None,
    undo: ExitStack,
    on_commit: Callable[[], None] | None,
) -> None:
    # Capture before commit can expire the ORM instance. HTML Studio may have
    # replaced the default index.html with a nested entry during publication.
    row_id, expected = row.id, row.nas_path

    async def commit_and_verify():
        published = False
        try:
            await db.commit()
            undo.pop_all()
            published = True
        except BaseException:
            uncommitted = False
            try:
                async with async_session_factory() as check:
                    actual = await check.scalar(
                        select(ProjectVersion.nas_path).where(ProjectVersion.id == row_id)
                    )
                published = actual == expected
                uncommitted = actual == old_path if archive_existing is not None else actual is None
            except (Exception, asyncio.CancelledError):
                logger.exception("Snapshot commit status unknown for %s", row_id)
            finally:
                if not uncommitted:
                    undo.pop_all()
            raise
        finally:
            if published and on_commit is not None:
                on_commit()
            if published and archive_existing is not None:
                try:
                    archive_existing(old_path)
                except Exception:
                    logger.exception("Could not archive previous snapshot for %s", row_id)

    # Shield verification too. Repeated cancellation must never let ExitStack
    # race a running commit or its independent status query.
    task = asyncio.create_task(commit_and_verify())
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except (Exception, asyncio.CancelledError):
                continue
        if not task.cancelled():
            task.exception()
        raise


@asynccontextmanager
async def version_write(
    db: AsyncSession,
    user: str,
    project_id: str,
    page_id: str | None,
    *,
    archive_existing: Callable[[str], None] | None = None,
    on_commit: Callable[[], None] | None = None,
) -> AsyncIterator[tuple[ProjectVersion, ProjectPage | None, ExitStack]]:
    """Reserve a new number or update the sole V1 in place for redesign.

    Callers publish via atomic temporary files/trees inside the exclusively
    created directory. Rollback callbacks run before releasing the page lock.
    """
    async with project_rw_lock(project_id).shared(), page_version_write_lock(page_id or project_id):
        try:
            row, page = await _reserve_version(
                db, project_id, page_id, archive_existing is not None
            )
            root = get_nas_project_versions_dir(user, project_id, page_id)
            old_path = row.nas_path
            suffix = f"_r{uuid4().hex}" if archive_existing is not None else f"_{uuid4().hex}"
            target = root / f"v{row.version_num}{suffix}"
            row.nas_path = str(target / "index.html")
            with ExitStack() as undo:
                target.mkdir(exist_ok=False)
                undo.callback(shutil.rmtree, target)
                yield row, page, undo
                await _commit_snapshot(db, row, old_path, archive_existing, undo, on_commit)
        except BaseException:
            await db.rollback()
            raise
