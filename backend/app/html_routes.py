from __future__ import annotations

import json
import mimetypes
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import UserInfo, get_current_user
from app.analysis_job import AnalysisJob, JobError
from app.analysis_runner import run_static_analysis
from app.commit_suggester import suggest_for_html_import
from app.database import get_db
from app.html_package import analyze_package, package_to_dict
from app.html_states import ElementObject, StateGraph, StateGraphError, StateSnapshot, Step
from app.html_version_store import import_package_to_version, resolve_version_file, write_uploaded_package
from app.models import Project, ProjectPage, ProjectVersion, utcnow
from app.services.version_write_service import is_primary_screen, version_write
from app.sfs_draft_store import SfsDraft, SfsDraftStore, atomic_write_text
from app.sfs_skeleton import build_sfs_skeleton
from app.storage import atomic_write_bytes, get_nas_version_root

router = APIRouter(prefix="/html-versions", tags=["html-versions"])

_ANALYSIS_JOBS: dict[str, tuple[str, AnalysisJob]] = {}


class ImportFolderRequest(BaseModel):
    source_dir: str = Field(min_length=1, max_length=1024)
    entry: str = Field(default="index.html", min_length=1, max_length=512)
    label: str = Field(default="HTML 导入版本", max_length=160)


async def _owned_page(
    request: Request, user: UserInfo = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> ProjectPage:
    query = select(ProjectPage).join(Project).where(Project.owner_ldap == user.ldap_username)
    if "page_id" in request.path_params:
        query = query.where(ProjectPage.id == request.path_params["page_id"])
    else:
        query = query.where(
            Project.id == request.path_params["project_id"], ProjectPage.page_type == "screen",
        ).order_by(ProjectPage.sort_order, ProjectPage.created_at)
    page = await db.scalar(query.limit(1))
    if not page:
        raise HTTPException(status_code=404, detail="页面不存在或无访问权限")
    return page


OwnedPage = Annotated[ProjectPage, Depends(_owned_page)]


@dataclass(frozen=True)
class HtmlVersion:
    id: str
    logical_id: str
    root: Path
    entry: str

    @property
    def source(self) -> Path:
        return self.root / "html_src"

    @property
    def drafts(self) -> SfsDraftStore:
        return SfsDraftStore(self.root / "html_sfs")


async def _owned_version(
    page: OwnedPage, version_num: int, user: UserInfo = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> HtmlVersion:
    version = await db.scalar(select(ProjectVersion).where(
        ProjectVersion.page_id == page.id, ProjectVersion.version_num == version_num,
        ProjectVersion.is_deleted.is_(False),
    ))
    if version:
        try:
            root = get_nas_version_root(
                user.ldap_username, page.project_id, version_num, page.id, nas_path=version.nas_path
            )
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="HTML 工作台版本不存在")
        entry = Path(version.nas_path).resolve()
        source = root / "html_src"
        if entry.is_relative_to(source) and entry.is_file():
            return HtmlVersion(version.id, f"v{version_num}", root, entry.relative_to(source).as_posix())
    raise HTTPException(status_code=404, detail="HTML 工作台版本不存在")


OwnedVersion = Annotated[HtmlVersion, Depends(_owned_version)]


async def _write_html_version(
    db: AsyncSession,
    page: ProjectPage,
    user: UserInfo,
    entry: str,
    label: str,
    writer,
):
    async with version_write(db, user.ldap_username, page.project_id, page.id) as (ver_row, locked_page, _undo):
        target_page = locked_page or page
        if target_page.is_running:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="AI 任务运行中，不能导入版本")
        dest = Path(ver_row.nas_path).parent / "html_src"
        try:
            manifest = writer(dest)
        except FileExistsError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

        entry_path = resolve_version_file(dest, entry)
        atomic_write_bytes(dest.parent / "index.html", entry_path.read_bytes())
        ver_row.parent_version = target_page.current_version
        ver_row.nas_path = str(entry_path)
        ver_row.referenced_hashes = json.dumps([item["sha256"] for item in manifest["files"]])
        ver_row.prompt_summary = f"{label}：{entry}"[:240]
        ver_row.suggested_commit_message = suggest_for_html_import(entry)
        target_page.current_version = ver_row.version_num
        target_page.updated_at = utcnow()
        if await is_primary_screen(db, target_page):
            project = await db.get(Project, target_page.project_id)
            project.current_version = ver_row.version_num
            project.updated_at = target_page.updated_at
        version_num = ver_row.version_num
    return {"version_num": version_num, "label": label, "manifest": manifest}


@router.post("", status_code=status.HTTP_201_CREATED)
async def import_html_version(
    page: OwnedPage,
    body: ImportFolderRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    src = Path(body.source_dir)
    if not src.is_dir():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="输入目录不存在")

    return await _write_html_version(
        db,
        page,
        user,
        body.entry,
        body.label,
        lambda dest: import_package_to_version(src, body.entry, dest),
    )


@router.get("/{version_num}/manifest")
async def get_manifest(version: OwnedVersion):
    return package_to_dict(analyze_package(version.source, version.entry))


@router.get("/{version_num}/files/{file_path:path}")
async def serve_version_file(version: OwnedVersion, file_path: str):
    try:
        target = resolve_version_file(version.source, file_path)
    except PermissionError:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="路径非法")
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="文件不存在")
    media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(target, media_type=media_type)


def _load_graph(version: HtmlVersion) -> StateGraph:
    path = version.root / "html_states.json"
    if not path.is_file():
        return StateGraph(version.logical_id)
    try:
        return StateGraph.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except StateGraphError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"该版本的状态数据已损坏，已拒绝读取：{exc}",
        )


def _save_graph(version: HtmlVersion, graph: StateGraph) -> None:
    atomic_write_text(version.root / "html_states.json", json.dumps(graph.to_dict(), ensure_ascii=False, indent=2))


class StateIn(BaseModel):
    state_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    parent_state_id: str | None = None
    steps: list[dict] = Field(default_factory=list)
    screen_signature: str | None = Field(default=None, max_length=300)


class ElementIn(BaseModel):
    object_id: str = Field(min_length=1, max_length=64)
    state_id: str = Field(min_length=1, max_length=64)
    state_element_key: str = Field(min_length=1, max_length=200)
    label: str = Field(min_length=1, max_length=200)
    semantic: dict[str, str] = Field(default_factory=dict)
    bbox: list[float] | None = None


class RelationIn(BaseModel):
    from_object_id: str
    to_object_id: str
    kind: str
    note: str = Field(default="", max_length=400)


class DraftIn(BaseModel):
    doc_id: str = Field(min_length=1, max_length=64)
    scope_object_ids: list[str] = Field(default_factory=list)
    title: str = Field(min_length=1, max_length=200)
    body_md: str = Field(default="", max_length=200_000)
    decisions: list[dict] = Field(default_factory=list)


@router.get("/{version_num}/states")
async def get_states(version: OwnedVersion):
    return _load_graph(version).to_dict()


@router.post("/{version_num}/states", status_code=status.HTTP_201_CREATED)
async def add_state(version: OwnedVersion, body: StateIn):
    graph = _load_graph(version)
    try:
        effective = graph.add_state(
            StateSnapshot(
                body.state_id,
                version.logical_id,
                body.name,
                body.parent_state_id,
                [Step(**s) for s in body.steps],
                screen_signature=body.screen_signature,
            )
        )
    except StateGraphError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    _save_graph(version, graph)
    return {"state_id": effective.state_id, "graph": graph.to_dict()}


@router.post("/{version_num}/elements", status_code=status.HTTP_201_CREATED)
async def lock_element(version: OwnedVersion, body: ElementIn):
    graph = _load_graph(version)
    bbox = tuple(body.bbox) if body.bbox and len(body.bbox) == 4 else None
    try:
        obj = graph.lock_element(
            ElementObject(body.object_id, version.logical_id, body.state_id, body.state_element_key, body.label, body.semantic, bbox)
        )
    except StateGraphError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    _save_graph(version, graph)
    return asdict(obj)


@router.post("/{version_num}/relations", status_code=status.HTTP_201_CREATED)
async def relate_elements(version: OwnedVersion, body: RelationIn):
    graph = _load_graph(version)
    try:
        rel = graph.relate(body.from_object_id, body.to_object_id, body.kind, body.note)
    except StateGraphError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    _save_graph(version, graph)
    return asdict(rel)


@router.put("/{version_num}/sfs/draft")
async def save_sfs_draft(version: OwnedVersion, body: DraftIn):
    draft = SfsDraft(
        doc_id=body.doc_id,
        version_id=version.logical_id,
        scope_object_ids=body.scope_object_ids,
        title=body.title,
        body_md=body.body_md,
        decisions=body.decisions,
    )
    try:
        version.drafts.save_draft(draft)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return asdict(draft)


@router.get("/{version_num}/sfs/{doc_id}/draft")
async def get_sfs_draft(version: OwnedVersion, doc_id: str):
    try:
        return asdict(version.drafts.load_draft(doc_id))
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="草稿不存在")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/{version_num}/sfs/{doc_id}/snapshots", status_code=status.HTTP_201_CREATED)
async def create_sfs_snapshot(version: OwnedVersion, doc_id: str):
    try:
        return version.drafts.create_snapshot(doc_id)
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="草稿不存在，无法生成快照")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/{version_num}/sfs/{doc_id}/snapshots")
async def list_sfs_snapshots(version: OwnedVersion, doc_id: str):
    try:
        return version.drafts.list_snapshots(doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/{version_num}/sfs/{doc_id}/snapshots/{number}")
async def get_sfs_snapshot(version: OwnedVersion, doc_id: str, number: int):
    try:
        return version.drafts.load_snapshot(doc_id, number)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


class DecisionAnswerIn(BaseModel):
    answer: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=400)


def _job_for(version: HtmlVersion, job_id: str) -> AnalysisJob:
    entry = _ANALYSIS_JOBS.get(job_id)
    if not entry or entry[0] != version.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分析任务不存在")
    return entry[1]


@router.post("/{version_num}/analysis", status_code=status.HTTP_202_ACCEPTED)
async def start_analysis(version: OwnedVersion):
    job = AnalysisJob(job_id=uuid.uuid4().hex, version_id=version.logical_id)
    _ANALYSIS_JOBS[job.job_id] = (version.id, job)
    run_static_analysis(job, version.source, version.entry)
    return {"job_id": job.job_id, **job.snapshot()}


@router.get("/{version_num}/analysis/{job_id}")
async def poll_analysis(version: OwnedVersion, job_id: str, after_seq: int = 0):
    job = _job_for(version, job_id)
    return job.snapshot(after_seq=after_seq)


@router.post("/{version_num}/analysis/{job_id}/decisions/{decision_id}")
async def answer_analysis_decision(version: OwnedVersion, job_id: str, decision_id: str, body: DecisionAnswerIn):
    job = _job_for(version, job_id)
    try:
        job.answer_decision(decision_id, body.answer, body.note)
    except JobError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return job.snapshot()


class SkeletonIn(BaseModel):
    scope_object_ids: list[str] = Field(default_factory=list, max_length=500)


@router.post("/{version_num}/sfs/skeleton")
async def sfs_skeleton(version: OwnedVersion, body: SkeletonIn):
    graph = _load_graph(version)
    return {"markdown": build_sfs_skeleton(graph, body.scope_object_ids)}


class CandidateIn(BaseModel):
    key: str = Field(min_length=1, max_length=400)
    label: str = Field(min_length=1, max_length=200)
    action: str = Field(default="", max_length=120)


class CandidatesIn(BaseModel):
    candidates: list[CandidateIn] = Field(default_factory=list, max_length=500)


@router.put("/{version_num}/analysis/{job_id}/candidates")
async def report_analysis_candidates(version: OwnedVersion, job_id: str, body: CandidatesIn):
    job = _job_for(version, job_id)
    job.report_candidates([c.model_dump() for c in body.candidates])
    return job.snapshot()


MAX_UPLOAD_FILES = 2000
MAX_UPLOAD_BYTES = 200 * 1024 * 1024


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_html_version(
    page: OwnedPage,
    entry: str = Form(default="index.html"),
    label: str = Form(default="HTML 上传版本", max_length=160),
    files: list[UploadFile] = File(...),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if page.is_running:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="AI 任务运行中，不能导入版本")
    if len(files) > MAX_UPLOAD_FILES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="文件数量超过上限")

    payload: list[tuple[str, bytes]] = []
    total = 0
    for upload in files:
        data = await upload.read()
        total += len(data)
        if total > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="上传内容超过大小上限")
        name = (upload.filename or "").replace("\\", "/")
        payload.append((name, data))

    return await _write_html_version(
        db,
        page,
        user,
        entry,
        label,
        lambda dest: write_uploaded_package(payload, entry, dest),
    )
