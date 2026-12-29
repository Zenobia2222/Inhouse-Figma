"""Manage page versions, baselines, previews, and exports."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi import Path as ApiPath
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.commit_suggester import suggest_for_html_import, suggest_for_visual_patch
from app.database import get_db
from app.models import Project, ProjectPage, ProjectVersion, Run, utcnow
from app.routers.deps import require_owned_page, require_owned_project
from app.routers.projects import ensure_project_pages, get_default_screen_page
from app.routers.serializers import (
    serialize_page,
    serialize_project,
    serialize_version,
)
from app.schemas import (
    CommitMessageUpdate,
    DeletePageVersionOut,
    ImportHtmlOut,
    ImportHtmlRequest,
    PageOut,
    ProjectOut,
    ProjectVersionOut,
    SetBaselineRequest,
    UserInfo,
)
from app.services.version_write_service import (
    is_primary_screen,
    page_version_write_lock,
    project_rw_lock,
    version_write,
)
from app.storage import (
    atomic_write_bytes,
    atomic_write_text,
    commit_html_to_nas_version,
    copy_tree_filtered,
    get_project_workdir,
    read_nas_version_html,
    resolve_project_asset_image_path,
    restore_workdir_from_version,
    sync_baseline_to_workdir,
    version_source_dir,
)
from app.validator import (
    build_offline_export_package,
    build_preview_html,
    bundle_local_workspace_html,
    validate_html_artifact,
)
from app.visual_editor import (
    VisualPatchRequest,
    apply_visual_patches,
    build_visual_overrides_script,
    ensure_visual_overrides_script_tag,
    inject_pf_ids,
)

project_import_router = APIRouter()
project_router = APIRouter()
page_router = APIRouter()


async def _require_version(db: AsyncSession, page: ProjectPage, version_num: int) -> ProjectVersion:
    res = await db.execute(
        select(ProjectVersion).execution_options(populate_existing=True).where(
            ProjectVersion.project_id == page.project_id,
            ProjectVersion.page_id == page.id,
            ProjectVersion.is_deleted.is_(False),
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")
    return ver


async def _list_alive_versions(db: AsyncSession, page_id: str) -> list[ProjectVersionOut]:
    res = await db.execute(
        select(ProjectVersion)
        .where(ProjectVersion.page_id == page_id, ProjectVersion.is_deleted.is_(False))
        .order_by(ProjectVersion.version_num.desc())
    )
    return [serialize_version(v) for v in res.scalars().all()]


def _sync_project_version(proj: Project, default_page: ProjectPage) -> None:
    proj.current_version = default_page.current_version
    proj.baseline_version = default_page.baseline_version
    proj.pending_revert_note = default_page.pending_revert_note
    proj.updated_at = default_page.updated_at = utcnow()


def _guard_assembly(page):
    if page.origin_kind == "assembly":
        raise HTTPException(409, "组合页专注跨页交互与演示，请回源单页修改样式后刷新快照")


def _prepare_visual_patch(user, project_id, page_id, version_num, body, staging, nas_path):
    source = version_source_dir(user, project_id, version_num, page_id, nas_path=nas_path)
    if (source / "index.html").is_file():
        next_src_dir = staging / "src"
        copy_tree_filtered(source, next_src_dir)
        overrides_path = next_src_dir / "visual_overrides.js"
        existing_js = overrides_path.read_text(encoding="utf-8", errors="replace") if overrides_path.exists() else ""
        atomic_write_text(overrides_path, build_visual_overrides_script(body.patches, existing_js))
        src_index_path = next_src_dir / "index.html"
        src_index_html = ensure_visual_overrides_script_tag(src_index_path.read_text(encoding="utf-8", errors="replace"))
        atomic_write_text(src_index_path, src_index_html)
        bundled_html, _ = bundle_local_workspace_html(src_index_html, next_src_dir)
    else:
        try:
            raw = read_nas_version_html(user, project_id, version_num, page_id=page_id, nas_path=nas_path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="版本快照文件缺失") from exc
        bundled_html = apply_visual_patches(raw, body.patches)
    validation = validate_html_artifact(
        bundled_html, asset_resolver=lambda h: resolve_project_asset_image_path(user, project_id, h),
    )
    if not validation.ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="可视化微调回写校验未通过：" + "；".join(validation.errors),
        )
    return validation


async def _save_version(db, user, proj, pg, body, *, project_scope, validation=None, version_num=None):
    async with version_write(db, user, proj.id, pg.id) as (row, page, undo):
        if page.is_running:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="当前页面 AI 任务运行中")
        next_ver = row.version_num
        target = Path(row.nas_path).parent
        if version_num is not None:
            with TemporaryDirectory(dir=target.parent) as tmp:
                staging = Path(tmp)
                source = await _require_version(db, pg, version_num)
                validation = _prepare_visual_patch(user, proj.id, pg.id, version_num, body, staging, source.nas_path)
                if (staging / "src").is_dir():
                    (staging / "src").rename(target / "src")
            summary_txt = body.summary.strip() or f"可视化拖拽微调（基于 V{version_num}，修改 {len(body.patches)} 处控件）"
            row.parent_version = version_num
            row.prompt_summary = summary_txt[:240]
            row.suggested_commit_message = suggest_for_visual_patch(body.patches)
            pg.pending_revert_note = (
                f"用户在画布中对 V{version_num} 进行了可视化微调（{summary_txt}），"
                f"已保存为最新基准 V{next_ver}（见 <style id=\"pf-visual-overrides\"> 与 DOM 更新），"
                f"请保留这些位置/尺寸/文案调整并继续后续迭代。"
            )
        else:
            fname = body.filename if project_scope else Path(body.filename or "imported.html").name[:80]
            row.parent_version = pg.current_version if project_scope else pg.baseline_version
            row.prompt_summary = f"导入已有 HTML：{fname}" if project_scope else f"手动导入 HTML：{fname}"
            row.suggested_commit_message = suggest_for_html_import(fname)
            pg.pending_revert_note = None
        row.referenced_hashes = json.dumps(validation.referenced_hashes)
        commit_html_to_nas_version(user, proj.id, next_ver, validation.normalized_html, page_id=pg.id, nas_path=row.nas_path)
        if (target / "src").is_dir():
            baseline = await _require_version(db, pg, pg.baseline_version) if pg.baseline_version else None
            undo.callback(sync_baseline_to_workdir, user, proj.id, pg.baseline_version,
                          page_id=pg.id, nas_path=baseline.nas_path if baseline else None)
            sync_baseline_to_workdir(user, proj.id, next_ver, page_id=pg.id, nas_path=row.nas_path)
        else:
            index = get_project_workdir(user, proj.id, page_id=pg.id) / "index.html"
            if index.exists():
                undo.callback(atomic_write_bytes, index, index.read_bytes())
            else:
                undo.callback(index.unlink, missing_ok=True)
            atomic_write_text(index, validation.normalized_html)
        pg.current_version = pg.baseline_version = next_ver
        if project_scope or await is_primary_screen(db, pg):
            _sync_project_version(proj, pg)
        else:
            pg.updated_at = proj.updated_at = utcnow()
    return row, validation


@project_import_router.post("/api/projects/{project_id}/import-html", response_model=ImportHtmlOut)
async def import_existing_html(
    project_id: str,
    body: ImportHtmlRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Import an existing standalone HTML file into the current project as the next immutable version V{N}."""
    proj = await require_owned_project(db, project_id, user)
    default_page = await get_default_screen_page(db, proj)
    _guard_assembly(default_page)
    if proj.is_running or default_page.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中禁止导入覆盖当前工作区，请等待任务完成或先停止任务",
        )

    validation = validate_html_artifact(body.html)
    if not validation.ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="导入校验未通过：" + "；".join(validation.errors),
        )

    ver_row, validation = await _save_version(
        db, user.ldap_username, proj, default_page, body, project_scope=True, validation=validation
    )
    await db.refresh(proj)
    await db.refresh(ver_row)

    return ImportHtmlOut(
        project=serialize_project(proj),
        version=serialize_version(ver_row, validation.referenced_hashes),
        warnings=validation.warnings,
    )


# ---------------------------------------------------------------------------
# US-06 / US-08: Versions, Safe Preview (Base64 inline), Set Baseline, Offline Export
# ---------------------------------------------------------------------------
@project_router.get("/api/projects/{project_id}/versions", response_model=list[ProjectVersionOut])
async def list_versions(
    project_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await require_owned_project(db, project_id, user)
    default_page = await get_default_screen_page(db, proj)
    return await _list_alive_versions(db, default_page.id)


@project_router.patch("/api/projects/{project_id}/versions/{version_num}/commit-message", response_model=ProjectVersionOut)
async def update_project_version_commit_message(
    project_id: str,
    body: CommitMessageUpdate,
    version_num: int = ApiPath(..., ge=1),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await require_owned_project(db, project_id, user)
    default_page = await get_default_screen_page(db, proj)
    ver = await _require_version(db, default_page, version_num)
    ver.commit_message = body.commit_message
    await db.commit()
    await db.refresh(ver)
    return serialize_version(ver)


@project_router.get("/api/projects/{project_id}/versions/{version_num}/preview", response_class=HTMLResponse)
async def preview_version(
    project_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await require_owned_project(db, project_id, user)
    default_page = await get_default_screen_page(db, proj)

    ver = await _require_version(db, default_page, version_num)

    try:
        html = read_nas_version_html(user.ldap_username, project_id, version_num, page_id=default_page.id, nas_path=ver.nas_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="版本快照文件缺失") from exc

    hashes = json.loads(ver.referenced_hashes or "[]")
    inlined_html = build_preview_html(
        html,
        hashes,
        asset_resolver=lambda h: resolve_project_asset_image_path(
            user.ldap_username, project_id, h, variant="original"
        ),
    )
    inlined_html = inject_pf_ids(inlined_html)
    return HTMLResponse(content=inlined_html)


@project_router.post("/api/projects/{project_id}/versions/{version_num}/visual-patch", response_model=ImportHtmlOut)
async def apply_version_visual_patch(
    project_id: str,
    version_num: int,
    body: VisualPatchRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Route-B Visual Edit Write-Back:
    Surgically patches dragged/resized/reordered/text-edited `data-pf-id` elements
    back into the NAS HTML source, commits an immutable new version V{N+1} (parent=version_num),
    and syncs local SSD workdir so the next Claude Code --resume turn preserves all visual edits.
    """
    proj = await require_owned_project(db, project_id, user)
    default_page = await get_default_screen_page(db, proj)
    _guard_assembly(default_page)
    if proj.is_running or default_page.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中禁止保存可视化微调，请等待任务完成或先停止任务",
        )

    await _require_version(db, default_page, version_num)

    ver_row, validation = await _save_version(
        db, user.ldap_username, proj, default_page, body, project_scope=True, version_num=version_num
    )
    await db.refresh(proj)
    await db.refresh(ver_row)

    return ImportHtmlOut(
        project=serialize_project(proj),
        version=serialize_version(ver_row, validation.referenced_hashes),
        warnings=validation.warnings,
    )


async def _set_baseline(db, user, project_id, page_id, number, *, project_scope):
    async with project_rw_lock(project_id).shared(), page_version_write_lock(page_id):
        proj = await db.get(Project, project_id, populate_existing=True)
        pg = await db.get(ProjectPage, page_id, populate_existing=True, with_for_update=True)
        if not proj or proj.owner_ldap != user or not pg or pg.project_id != project_id:
            raise HTTPException(status_code=404, detail="页面不存在或无访问权限")
        if pg.is_running or (project_scope and proj.is_running):
            raise HTTPException(status_code=409, detail="AI 任务运行中，无法切换基线版本")

        ver = await _require_version(db, pg, number)
        previous = pg.baseline_version
        primary = project_scope or await is_primary_screen(db, pg)
        pg.baseline_version = number
        pg.pending_revert_note = None
        if number < pg.current_version:
            artifact = " index.html " if project_scope else "代码"
            pg.pending_revert_note = (
                f"用户主动将当前基线从 V{pg.current_version} 回滚至历史版本 V{number} 继续修改。"
                f"磁盘上的{artifact}已还原为 V{number}，请以此作为唯一事实代码基准。"
            )
        pg.updated_at = utcnow()
        if primary:
            _sync_project_version(proj, pg)
        try:
            restore_workdir_from_version(user, project_id, number, page_id=page_id, nas_path=ver.nas_path)
            await db.commit()
        except BaseException:
            try:
                await db.rollback()
                actual = await db.scalar(select(ProjectPage.baseline_version).where(ProjectPage.id == page_id))
                if actual == previous:
                    old_path = await db.scalar(select(ProjectVersion.nas_path).where(
                        ProjectVersion.page_id == page_id, ProjectVersion.version_num == previous
                    )) if previous else None
                    sync_baseline_to_workdir(user, project_id, previous, page_id=page_id, nas_path=old_path)
            except Exception:
                logging.getLogger(__name__).exception("Failed to recover baseline for %s", page_id)
            raise
        result = proj if project_scope else pg
        await db.refresh(result)
        return serialize_project(result) if project_scope else serialize_page(result)


@project_router.post("/api/projects/{project_id}/baseline", response_model=ProjectOut)
async def set_project_baseline(
    project_id: str,
    body: SetBaselineRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await require_owned_project(db, project_id, user)
    default_page = await get_default_screen_page(db, proj)
    return await _set_baseline(db, user.ldap_username, project_id, default_page.id, body.version_num, project_scope=True)


@project_router.get("/api/projects/{project_id}/versions/{version_num}/export")
async def export_version_offline(
    project_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await require_owned_project(db, project_id, user)
    default_page = await get_default_screen_page(db, proj)

    ver = await _require_version(db, default_page, version_num)

    html = read_nas_version_html(user.ldap_username, project_id, version_num, page_id=default_page.id, nas_path=ver.nas_path)
    hashes = json.loads(ver.referenced_hashes or "[]")
    data, media_type, filename = build_offline_export_package(
        html,
        proj.name,
        version_num,
        hashes,
        asset_resolver=lambda h: resolve_project_asset_image_path(
            user.ldap_username, project_id, h, variant="original"
        ),
    )
    encoded = quote(filename)
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"prototype_V{version_num}{Path(filename).suffix}\"; filename*=UTF-8''{encoded}",
        },
    )


@page_router.post("/api/pages/{page_id}/import-html", response_model=ImportHtmlOut, status_code=status.HTTP_201_CREATED)
async def import_page_html(
    page_id: str,
    body: ImportHtmlRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await require_owned_page(db, page_id, user)
    _guard_assembly(pg)
    if pg.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="当前页面 AI 任务运行中，无法导入 HTML，请等待任务完成或先停止任务",
        )
    validation = validate_html_artifact(
        body.html,
        asset_resolver=lambda h: resolve_project_asset_image_path(user.ldap_username, proj.id, h),
    )
    if not validation.ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="导入的 HTML 校验未通过：" + "；".join(validation.errors),
        )
    ver_row, validation = await _save_version(
        db, user.ldap_username, proj, pg, body, project_scope=False, validation=validation
    )
    await db.refresh(pg)
    await db.refresh(proj)
    await db.refresh(ver_row)
    pages = await ensure_project_pages(db, proj)
    return ImportHtmlOut(
        project=serialize_project(proj, pages),
        page=serialize_page(pg),
        version=serialize_version(ver_row, validation.referenced_hashes),
        warnings=validation.warnings,
    )


@page_router.get("/api/pages/{page_id}/versions", response_model=list[ProjectVersionOut])
async def list_page_versions(
    page_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await require_owned_page(db, page_id, user)
    return await _list_alive_versions(db, pg.id)


@page_router.delete("/api/pages/{page_id}/versions/{version_num}", response_model=DeletePageVersionOut)
async def delete_page_version(
    page_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await require_owned_page(db, page_id, user)
    async with project_rw_lock(proj.id).shared(), page_version_write_lock(pg.id):
        proj = await db.get(Project, proj.id, populate_existing=True)
        pg = await db.get(ProjectPage, pg.id, populate_existing=True, with_for_update=True)
        if not proj or proj.owner_ldap != user.ldap_username or not pg or pg.project_id != proj.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="页面不存在或无访问权限")
        if pg.is_running or await db.scalar(
            select(Run.id).where(Run.page_id == pg.id, Run.status == "running").limit(1)
        ):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="当前页面有任务正在运行，请等待结束后再删除版本")

        ver = await db.scalar(
            select(ProjectVersion).execution_options(populate_existing=True).where(
                ProjectVersion.page_id == pg.id,
                ProjectVersion.version_num == version_num,
                ProjectVersion.is_deleted.is_(False),
            )
        )
        if ver is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在或已删除")

        primary = await is_primary_screen(db, pg)
        # Keep the row so MAX(version_num) still reserves its number for future writes.
        ver.is_deleted = True
        await db.flush()
        versions = await _list_alive_versions(db, pg.id)
        latest_alive = versions[0].version_num if versions else 0
        pg.current_version = latest_alive
        if pg.baseline_version == version_num or not latest_alive:
            pg.baseline_version = latest_alive
            pg.pending_revert_note = None
        if primary:
            _sync_project_version(proj, pg)
        else:
            pg.updated_at = proj.updated_at = utcnow()
        await db.commit()
        await db.refresh(pg)
        return DeletePageVersionOut(
            deleted_version_num=version_num, page=serialize_page(pg), versions=versions
        )


@page_router.patch("/api/pages/{page_id}/versions/{version_num}/commit-message", response_model=ProjectVersionOut)
async def update_page_version_commit_message(
    page_id: str,
    body: CommitMessageUpdate,
    version_num: int = ApiPath(..., ge=1),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await require_owned_page(db, page_id, user)
    ver = await _require_version(db, pg, version_num)
    ver.commit_message = body.commit_message
    await db.commit()
    await db.refresh(ver)
    return serialize_version(ver)


@page_router.get("/api/pages/{page_id}/versions/{version_num}/preview", response_class=HTMLResponse)
async def preview_page_version(
    page_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await require_owned_page(db, page_id, user)
    ver = await _require_version(db, pg, version_num)
    try:
        html = read_nas_version_html(user.ldap_username, proj.id, version_num, page_id=pg.id, nas_path=ver.nas_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="版本快照文件缺失") from exc
    hashes = json.loads(ver.referenced_hashes or "[]")
    inlined_html = build_preview_html(
        html,
        hashes,
        asset_resolver=lambda h: resolve_project_asset_image_path(
            user.ldap_username, proj.id, h, variant="original"
        ),
    )
    return HTMLResponse(content=inject_pf_ids(inlined_html))


@page_router.post("/api/pages/{page_id}/versions/{version_num}/visual-patch", response_model=ImportHtmlOut)
async def apply_page_version_visual_patch(
    page_id: str,
    version_num: int,
    body: VisualPatchRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await require_owned_page(db, page_id, user)
    _guard_assembly(pg)
    if pg.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中禁止保存可视化微调，请等待任务完成或先停止任务",
        )
    await _require_version(db, pg, version_num)

    ver_row, validation = await _save_version(
        db, user.ldap_username, proj, pg, body, project_scope=False, version_num=version_num
    )
    await db.refresh(pg)
    await db.refresh(proj)
    await db.refresh(ver_row)
    pages = await ensure_project_pages(db, proj)
    return ImportHtmlOut(
        project=serialize_project(proj, pages),
        page=serialize_page(pg),
        version=serialize_version(ver_row, validation.referenced_hashes),
        warnings=validation.warnings,
    )


@page_router.post("/api/pages/{page_id}/baseline", response_model=PageOut)
async def set_page_baseline(
    page_id: str,
    body: SetBaselineRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await require_owned_page(db, page_id, user)
    return await _set_baseline(db, user.ldap_username, proj.id, pg.id, body.version_num, project_scope=False)


@page_router.get("/api/pages/{page_id}/versions/{version_num}/export")
async def export_page_version_offline(
    page_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await require_owned_page(db, page_id, user)
    ver = await _require_version(db, pg, version_num)
    html = read_nas_version_html(user.ldap_username, proj.id, version_num, page_id=pg.id, nas_path=ver.nas_path)
    hashes = json.loads(ver.referenced_hashes or "[]")
    export_title = f"{proj.name}_{pg.name}" if pg.page_type == "screen" else f"{proj.name}_联调原型"
    data, media_type, filename = build_offline_export_package(
        html,
        export_title,
        version_num,
        hashes,
        asset_resolver=lambda h: resolve_project_asset_image_path(
            user.ldap_username, proj.id, h, variant="original"
        ),
    )
    encoded = quote(filename)
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"prototype_V{version_num}{Path(filename).suffix}\"; filename*=UTF-8''{encoded}",
        },
    )
