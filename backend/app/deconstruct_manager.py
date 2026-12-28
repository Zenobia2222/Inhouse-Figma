"""Coordinate durable deconstruction jobs and resumable progress streams."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import HTTPException
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.crypto import decrypt_api_key
from app.database import async_session_factory
from app.deconstruct_codex import extract_components_via_codex
from app.harness import parse_harness, resolve_deconstruct, telemetry
from app.harness.codex_adapter import StreamEvent
from app.models import (
    DeconstructJob,
    DeconstructJobEvent,
    Project,
    SharedElement,
    UserSetting,
    new_id,
    utcnow,
)
from app.sanitizer import sanitize_text
from app.schemas import DeconstructExtractOut, DeconstructJobOut
from app.services.version_write_service import project_rw_lock, require_live_project
from app.storage import resolve_reference_design_path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Extraction:
    path: Path
    model: str
    key: str = field(repr=False)
    gateway: str
    prompt: str

    def read(self) -> tuple[bytes, int, int]:
        data = self.path.read_bytes()
        with Image.open(io.BytesIO(data)) as image:
            return data, *image.size


async def prepare_extraction(db: AsyncSession, owner: str, project_id: str, source_hash: str) -> Extraction:
    """Resolve the source and credentials without passing ORM state to inference."""
    try:
        path = resolve_reference_design_path(owner, project_id, source_hash)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not path.is_file():
        raise HTTPException(404, "设计稿原图不存在，请重新上传")
    row = await db.get(UserSetting, owner)
    key = settings.llm_api_key
    if row:
        try:
            key = decrypt_api_key(row.api_key_encrypted)
        except ValueError as exc:
            raise HTTPException(400, f"API_KEY_REQUIRED: {exc}") from exc
    elif settings.require_byok:
        raise HTTPException(400, "API_KEY_REQUIRED: 请先在右上角配置您的个人 API Key 后再调用图元拆解")
    harness = parse_harness(row.harness_json if row else None)
    model, key, gateway = resolve_deconstruct(row, harness, key)
    return Extraction(path, model, key, gateway, harness.dc_extra_prompt)


async def active_catalog(db: AsyncSession) -> list[dict]:
    """Load the same bounded set of candidates for both extraction APIs."""
    rows = await db.scalars(
        select(SharedElement)
        .where(SharedElement.is_deleted.is_(False))
        .order_by(SharedElement.is_preset.desc(), SharedElement.updated_at.desc())
        .limit(240)
    )
    return [
        dict(
            id=el.id,
            name=el.name,
            category=el.category,
            image_hash=el.image_hash,
            element_kind=el.element_kind,
            appearance_desc=el.appearance_desc or el.purpose or el.description or "",
        )
        for el in rows
    ]


def serialize_job(job: DeconstructJob) -> DeconstructJobOut:
    out = DeconstructJobOut.model_validate(job, from_attributes=True)
    if job.result_json:
        out.result = DeconstructExtractOut.model_validate_json(job.result_json)
    return out


async def get_job(owner: str, project_id: str, job_id: str) -> DeconstructJobOut:
    """Authorize against both job and project with a short-lived session."""
    async with async_session_factory() as db:
        job = await db.scalar(
            select(DeconstructJob)
            .join(Project)
            .where(
                DeconstructJob.id == job_id,
                DeconstructJob.project_id == project_id,
                DeconstructJob.owner_ldap == owner,
                Project.owner_ldap == owner,
            )
        )
        if not job:
            raise HTTPException(404, "任务不存在或无访问权限")
        return serialize_job(job)


def _event(job: DeconstructJob, card_type: str, **payload) -> DeconstructJobEvent:
    job.last_seq += 1
    return DeconstructJobEvent(
        job_id=job.id,
        seq=job.last_seq,
        card_type=card_type,
        payload_json=json.dumps(
            dict(job_id=job.id, seq=job.last_seq, card_type=card_type, **payload), ensure_ascii=False
        ),
    )


async def _validate_matches(db: AsyncSession, result: DeconstructExtractOut) -> None:
    ids = {item.matched_element_id for item in result.items if item.matched_element_id}
    if not ids:
        return
    rows = await db.execute(
        select(SharedElement.id, SharedElement.element_kind).where(
            SharedElement.id.in_(ids), SharedElement.is_deleted.is_(False)
        )
    )
    valid = dict(rows.all())
    for item in result.items:
        if item.matched_element_id in valid:
            item.matched_element_kind = valid[item.matched_element_id]
        else:
            item.matched_element_id = item.matched_element_kind = None
            item.match_reason = item.match_confidence = None


class DeconstructManager:
    """Cancel inference independently so the supervisor can always finalize the job."""

    def __init__(self) -> None:
        self.tasks: dict[str, asyncio.Task] = {}
        self._starting: set[str] = set()
        self._workers: dict[str, asyncio.Task] = {}
        self._cancelled: set[str] = set()
        self._listeners: dict[str, set[asyncio.Event]] = {}

    async def start_job(self, owner: str, project_id: str, source_hash: str) -> DeconstructJobOut:
        """Reserve capacity and publish the running row before releasing the project lock."""
        async with project_rw_lock(project_id).shared(), async_session_factory() as db:
            await require_live_project(db, project_id)
            project = await db.get(Project, project_id, populate_existing=True)
            if not project or project.owner_ldap != owner:
                raise HTTPException(404, "项目不存在或无访问权限")
            spec = await prepare_extraction(db, owner, project_id, source_hash)
            if not spec.key:
                raise HTTPException(400, "API_KEY_REQUIRED: 请先配置 API Key")
            if len(self.tasks) + len(self._starting) >= settings.max_concurrent_runs:
                raise HTTPException(429, "拆解任务并发已满，请稍后重试")
            job_id = new_id("dcj")
            self._starting.add(job_id)
            job = DeconstructJob(
                id=job_id, project_id=project_id, owner_ldap=owner, source_hash=source_hash, model=spec.model
            )
            try:
                db.add(job)
                await db.commit()
                out = serialize_job(job)
                coro = self._run(out, spec)
                try:
                    task = asyncio.create_task(coro)
                except BaseException:
                    coro.close()
                    raise
                self.tasks[job_id] = task
                task.add_done_callback(lambda done: self._completed(job_id, done))
                return out
            except (Exception, asyncio.CancelledError):
                await db.close()
                await self._finish(job_id, "failed", "START_FAILED")
                raise
            finally:
                self._starting.discard(job_id)

    def _completed(self, job_id: str, task: asyncio.Task) -> None:
        self.tasks.pop(job_id, None)
        self._cancelled.discard(job_id)
        if task.cancelled() or task.exception() is not None:
            logger.error("Deconstruction finalization interrupted job=%s", job_id)
            self._notify(job_id)

    def _notify(self, job_id: str) -> None:
        for listener in self._listeners.get(job_id, ()):
            listener.set()

    async def _progress(self, job_id: str, event: StreamEvent) -> None:
        # CLI detail can contain tool output, environment or the final message.
        async with async_session_factory() as db:
            job = await db.get(DeconstructJob, job_id)
            if job and job.status == "running":
                card = (
                    event.card_type if event.card_type in {"thread", "turn", "item", "error"} else "progress"
                )
                status = event.status if event.status in {"started", "completed", "failed"} else "running"
                db.add(_event(job, card, status=status, duration_ms=event.duration_ms))
                await db.commit()
                self._notify(job_id)

    async def _extract(
        self, job: DeconstructJobOut, spec: Extraction
    ) -> tuple[DeconstructExtractOut | None, str | None]:
        async with async_session_factory() as db:
            catalog = await active_catalog(db)
        data, width, height = await asyncio.to_thread(spec.read)
        turn = await extract_components_via_codex(
            png_bytes=data,
            width=width,
            height=height,
            api_key=spec.key,
            gateway_base_url=spec.gateway,
            model_id=spec.model,
            catalog_elements=catalog,
            extra_prompt=spec.prompt,
            run_id=job.id,
            on_event=lambda event: self._progress(job.id, event),
        )
        if turn.error_message:
            return None, turn.failure_category.upper()
        result = DeconstructExtractOut(
            source_hash=job.source_hash,
            width=width,
            height=height,
            items=turn.items,
            model=spec.model,
            latency_ms=turn.duration_ms,
        )
        for item in result.items:
            for name in (
                "name",
                "category",
                "appearance_desc",
                "effect_desc",
                "interaction_desc",
                "match_reason",
                "temp_id",
            ):
                value = getattr(item, name)
                if value:
                    value = re.sub(r"(?i)data:image/\S+|[A-Za-z0-9+/]{100,}={0,2}", "[redacted]", value)
                    setattr(item, name, sanitize_text(value.replace(spec.key, "[redacted]")))
        return result, None

    async def _run(self, job: DeconstructJobOut, spec: Extraction) -> None:
        result = code = None
        try:
            if job.id in self._cancelled:
                raise asyncio.CancelledError
            worker = asyncio.create_task(self._extract(job, spec))
            self._workers[job.id] = worker
            if job.id in self._cancelled and not worker.cancelling():
                worker.cancel()
            result, code = await worker
            state = "failed" if code else "success"
        except asyncio.CancelledError:
            state = "cancelled"
        except Exception:
            logger.warning("Deconstruction failed job=%s", job.id)
            state, code = "failed", "EXTRACT_FAILED"
        finally:
            self._workers.pop(job.id, None)
            self._cancelled.discard(job.id)
        await self._finish(job.id, state, code, result)

    async def _finish(
        self, job_id: str, state: str, code: str | None = None, result: DeconstructExtractOut | None = None
    ) -> None:
        delays = (0, 0.05, 0.2)
        finalized_meta: tuple[str, str, str] | None = None
        for attempt, delay in enumerate(delays, start=1):
            if delay:
                await asyncio.sleep(delay)
            try:
                async with async_session_factory() as db:
                    job = await db.get(DeconstructJob, job_id)
                    if not job:
                        return
                    if job.status == "running":
                        await require_live_project(db, job.project_id)
                        if result is not None:
                            await _validate_matches(db, result)
                            job.result_json = result.model_dump_json()
                        job.status, job.error_code, job.finished_at = state, code, utcnow()
                        if code:
                            job.error_message = (
                                "服务重启，任务已中断" if code == "SERVER_RESTART" else "拆解失败，请重试"
                            )
                        db.add(
                            _event(
                                job, "done", status=state, error_code=code, error_message=job.error_message
                            )
                        )
                        finalized_meta = (job.project_id, job.owner_ldap, job.status)
                        await db.commit()
                break
            except Exception:
                if attempt == len(delays):
                    raise
        self._notify(job_id)
        if finalized_meta is not None:
            project_id, owner_ldap, final_status = finalized_meta
            try:
                telemetry.record_trace(
                    job_id,
                    name="deconstruct.job",
                    task_kind="deconstruct",
                    project_id=project_id,
                    user_ldap=owner_ldap,
                    ok=final_status == "success",
                )
                telemetry.record_score(job_id, name="deconstruct.success", value=final_status == "success")
            except Exception:
                logger.warning("Deconstruction telemetry unavailable")

    async def cancel_job(self, owner: str, project_id: str, job_id: str) -> DeconstructJobOut:
        """Wait for process cleanup and durable completion even on repeated cancellation."""
        job = await get_job(owner, project_id, job_id)
        task = self.tasks.get(job_id)
        if job.status != "running":
            return job
        if task:
            self._cancelled.add(job_id)
            worker = self._workers.get(job_id)
            if worker and not worker.cancelling():
                worker.cancel()
            await asyncio.shield(task)
        elif job_id not in self._starting:
            # Recheck in case completion raced the authorization read.
            current = await get_job(owner, project_id, job_id)
            if current.status == "running":
                await self._finish(job_id, "cancelled")
        return await get_job(owner, project_id, job_id)

    async def recover_orphaned_jobs(self) -> None:
        """Close interrupted jobs on server startup."""
        async with async_session_factory() as db:
            ids = list(await db.scalars(select(DeconstructJob.id).where(DeconstructJob.status == "running")))
        for job_id in ids:
            if job_id not in self.tasks:
                await self._finish(job_id, "failed", "SERVER_RESTART")

    async def stream(self, job_id: str, after_seq: int = 0) -> AsyncIterator[dict]:
        """Subscribe before replay. Coalesce wakeups and never hold a connection across yields."""
        wake = asyncio.Event()
        listeners = self._listeners.setdefault(job_id, set())
        listeners.add(wake)
        try:
            while True:
                wake.clear()
                async with async_session_factory() as db:
                    job = await db.get(DeconstructJob, job_id)
                    if not job:
                        return
                    events = (
                        await db.scalars(
                            select(DeconstructJobEvent)
                            .where(DeconstructJobEvent.job_id == job_id, DeconstructJobEvent.seq > after_seq)
                            .order_by(DeconstructJobEvent.seq)
                        )
                    ).all()
                for event in events:
                    after_seq = event.seq
                    done = event.card_type == "done"
                    yield {
                        "id": str(after_seq),
                        "event": "done" if done else "trace",
                        "data": event.payload_json,
                    }
                    if done:
                        return
                if job.status != "running":
                    return
                if job_id not in self.tasks and job_id not in self._starting and not wake.is_set():
                    # A failed terminal write must not leave subscribers waiting forever.
                    yield {
                        "event": "error",
                        "data": json.dumps({"job_id": job_id, "error_code": "JOB_INTERRUPTED"}),
                    }
                    return
                try:
                    await asyncio.wait_for(wake.wait(), timeout=10.0)
                except asyncio.TimeoutError:
                    yield {"event": "ping", "data": "{}"}
        finally:
            listeners.discard(wake)
            if not listeners:
                self._listeners.pop(job_id, None)


deconstruct_manager = DeconstructManager()
