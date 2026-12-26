from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi import Path as ApiPath
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.commit_suggester import suggest_for_html_import, suggest_for_visual_patch
from app.database import get_db
from app.models import Project, ProjectPage, ProjectVersion, utcnow
from app.routers.deps import _require_owned_page, _require_owned_project
from app.routers.projects import _ensure_project_pages, _get_default_screen_page
from app.routers.serializers import (
    _serialize_page,
    _serialize_project,
    _serialize_version,
)
from app.schemas import (
    CommitMessageUpdate,
    ImportHtmlOut,
    ImportHtmlRequest,
    PageOut,
    ProjectOut,
    ProjectVersionOut,
    SetBaselineRequest,
    UserInfo,
)
from app.storage import (
    atomic_write_text,
    commit_html_to_nas_version,
    copy_nas_version_src,
    get_nas_version_src_dir,
    get_project_workdir,
    read_nas_version_html,
    resolve_project_asset_image_path,
    restore_workdir_from_version,
    sync_baseline_to_workdir,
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


@project_import_router.post("/api/projects/{project_id}/import-html", response_model=ImportHtmlOut)
async def import_existing_html(
    project_id: str,
    body: ImportHtmlRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Import an existing standalone HTML file into the current project as the next immutable version V{N}."""
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    if proj.is_running:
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

    max_ver_res = await db.execute(
        select(func.coalesce(func.max(ProjectVersion.version_num), 0)).where(
            ProjectVersion.project_id == project_id
        )
    )
    next_ver = int(max_ver_res.scalar_one()) + 1

    nas_path = commit_html_to_nas_version(
        user.ldap_username, project_id, next_ver, validation.normalized_html
    )
    workdir = get_project_workdir(user.ldap_username, project_id)
    atomic_write_text(workdir / "index.html", validation.normalized_html)

    ver_row = ProjectVersion(
        project_id=project_id,
        version_num=next_ver,
        parent_version=proj.current_version,
        nas_path=str(nas_path),
        referenced_hashes=json.dumps(validation.referenced_hashes),
        run_id=None,
        prompt_summary=f"导入已有 HTML：{body.filename}",
        suggested_commit_message=suggest_for_html_import(body.filename),
    )
    db.add(ver_row)
    proj.current_version = next_ver
    proj.baseline_version = next_ver
    proj.pending_revert_note = None
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(proj)
    await db.refresh(ver_row)

    return ImportHtmlOut(
        project=_serialize_project(proj),
        version=_serialize_version(ver_row, validation.referenced_hashes),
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
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")

    res = await db.execute(
        select(ProjectVersion)
        .where(ProjectVersion.project_id == project_id)
        .order_by(ProjectVersion.version_num.desc())
    )
    return [_serialize_version(v) for v in res.scalars().all()]


@project_router.patch("/api/projects/{project_id}/versions/{version_num}/commit-message", response_model=ProjectVersionOut)
async def update_project_version_commit_message(
    project_id: str,
    body: CommitMessageUpdate,
    version_num: int = ApiPath(..., ge=1),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await _require_owned_project(db, project_id, user)
    default_page = await _get_default_screen_page(db, proj)
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.project_id == proj.id,
            ProjectVersion.page_id == default_page.id,
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        res_null = await db.execute(
            select(ProjectVersion).where(
                ProjectVersion.project_id == proj.id,
                ProjectVersion.page_id.is_(None),
                ProjectVersion.version_num == version_num,
            )
        )
        ver = res_null.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")
    ver.commit_message = body.commit_message
    await db.commit()
    await db.refresh(ver)
    return _serialize_version(ver)


@project_router.get("/api/projects/{project_id}/versions/{version_num}/preview", response_class=HTMLResponse)
async def preview_version(
    project_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")

    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")

    try:
        html = read_nas_version_html(user.ldap_username, project_id, version_num, page_id=ver.page_id)
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="版本快照文件缺失")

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
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    if proj.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中禁止保存可视化微调，请等待任务完成或先停止任务",
        )

    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")

    max_ver_res = await db.execute(
        select(func.coalesce(func.max(ProjectVersion.version_num), 0)).where(
            ProjectVersion.project_id == project_id
        )
    )
    next_ver = int(max_ver_res.scalar_one()) + 1

    prev_src_dir = get_nas_version_src_dir(user.ldap_username, project_id, version_num, page_id=ver.page_id)
    if prev_src_dir.is_dir() and (prev_src_dir / "index.html").is_file():
        # Phase 4 Multi-Screen Mode: preserve modular src/ isolation via src/visual_overrides.js
        next_src_dir = copy_nas_version_src(user.ldap_username, project_id, version_num, next_ver, page_id=ver.page_id)
        assert next_src_dir is not None
        overrides_path = next_src_dir / "visual_overrides.js"
        existing_js = overrides_path.read_text(encoding="utf-8", errors="replace") if overrides_path.exists() else ""
        atomic_write_text(overrides_path, build_visual_overrides_script(body.patches, existing_js))
        src_index_path = next_src_dir / "index.html"
        src_index_html = ensure_visual_overrides_script_tag(src_index_path.read_text(encoding="utf-8", errors="replace"))
        atomic_write_text(src_index_path, src_index_html)
        bundled_html, _ = bundle_local_workspace_html(src_index_html, next_src_dir)
        validation = validate_html_artifact(
            bundled_html,
            asset_resolver=lambda h: resolve_project_asset_image_path(user.ldap_username, project_id, h),
        )
        if not validation.ok:
            import shutil as _shutil
            _shutil.rmtree(next_src_dir, ignore_errors=True)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="可视化微调回写校验未通过：" + "；".join(validation.errors),
            )
        nas_path = commit_html_to_nas_version(
            user.ldap_username, project_id, next_ver, validation.normalized_html, page_id=ver.page_id
        )
        sync_baseline_to_workdir(user.ldap_username, project_id, next_ver, page_id=ver.page_id)
    else:
        try:
            raw_html = read_nas_version_html(user.ldap_username, project_id, version_num, page_id=ver.page_id)
        except FileNotFoundError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="版本快照文件缺失")

        patched_html = apply_visual_patches(raw_html, body.patches)
        validation = validate_html_artifact(
            patched_html,
            asset_resolver=lambda h: resolve_project_asset_image_path(user.ldap_username, project_id, h),
        )
        if not validation.ok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="可视化微调回写校验未通过：" + "；".join(validation.errors),
            )

        nas_path = commit_html_to_nas_version(
            user.ldap_username, project_id, next_ver, validation.normalized_html, page_id=ver.page_id
        )
        workdir = get_project_workdir(user.ldap_username, project_id)
        atomic_write_text(workdir / "index.html", validation.normalized_html)

    summary_txt = body.summary.strip() or f"可视化拖拽微调（基于 V{version_num}，修改 {len(body.patches)} 处控件）"
    ver_row = ProjectVersion(
        project_id=project_id,
        page_id=ver.page_id,
        version_num=next_ver,
        parent_version=version_num,
        nas_path=str(nas_path),
        referenced_hashes=json.dumps(validation.referenced_hashes),
        run_id=None,
        prompt_summary=summary_txt[:240],
        suggested_commit_message=suggest_for_visual_patch(body.patches),
    )
    db.add(ver_row)
    proj.current_version = next_ver
    proj.baseline_version = next_ver
    proj.pending_revert_note = (
        f"用户在画布中对 V{version_num} 进行了可视化微调（{summary_txt}），"
        f"已保存为最新基准 V{next_ver}（见 <style id=\"pf-visual-overrides\"> 与 DOM 更新），"
        f"请保留这些位置/尺寸/文案调整并继续后续迭代。"
    )
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(proj)
    await db.refresh(ver_row)

    return ImportHtmlOut(
        project=_serialize_project(proj),
        version=_serialize_version(ver_row, validation.referenced_hashes),
        warnings=validation.warnings,
    )


@project_router.post("/api/projects/{project_id}/baseline", response_model=ProjectOut)
async def set_project_baseline(
    project_id: str,
    body: SetBaselineRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    if proj.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中，无法切换基线版本",
        )

    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
            ProjectVersion.version_num == body.version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{body.version_num} 不存在")

    # Restore local SSD workdir to target historical version while KEEPING session_id context (US-06)
    restore_workdir_from_version(user.ldap_username, project_id, body.version_num, page_id=ver.page_id)

    proj.baseline_version = body.version_num
    if body.version_num < proj.current_version:
        proj.pending_revert_note = (
            f"用户主动将当前基线从 V{proj.current_version} 回滚至历史版本 V{body.version_num} 继续修改。"
            f"磁盘上的 index.html 已还原为 V{body.version_num}，请以此作为唯一事实代码基准。"
        )
    else:
        proj.pending_revert_note = None
    if ver.page_id:
        page = await db.get(ProjectPage, ver.page_id)
        if page:
            page.baseline_version = body.version_num
            page.pending_revert_note = proj.pending_revert_note
            page.updated_at = utcnow()
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(proj)
    return _serialize_project(proj)


@project_router.get("/api/projects/{project_id}/versions/{version_num}/export")
async def export_version_offline(
    project_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")

    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.project_id == project_id,
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")

    html = read_nas_version_html(user.ldap_username, project_id, version_num, page_id=ver.page_id)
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
    proj, pg = await _require_owned_page(db, page_id, user)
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
    max_ver_res = await db.execute(
        select(func.coalesce(func.max(ProjectVersion.version_num), 0)).where(
            ProjectVersion.page_id == pg.id
        )
    )
    next_ver = int(max_ver_res.scalar_one()) + 1
    nas_path = commit_html_to_nas_version(
        user.ldap_username, proj.id, next_ver, validation.normalized_html, page_id=pg.id
    )
    workdir = get_project_workdir(user.ldap_username, proj.id, page_id=pg.id)
    atomic_write_text(workdir / "index.html", validation.normalized_html)

    fname = Path(body.filename or "imported.html").name[:80]
    ver_row = ProjectVersion(
        project_id=proj.id,
        page_id=pg.id,
        version_num=next_ver,
        parent_version=pg.baseline_version,
        nas_path=str(nas_path),
        referenced_hashes=json.dumps(validation.referenced_hashes),
        run_id=None,
        prompt_summary=f"手动导入 HTML：{fname}",
        suggested_commit_message=suggest_for_html_import(fname),
    )
    db.add(ver_row)
    pg.current_version = next_ver
    pg.baseline_version = next_ver
    pg.pending_revert_note = None
    pg.updated_at = utcnow()
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(pg)
    await db.refresh(proj)
    await db.refresh(ver_row)
    pages = await _ensure_project_pages(db, proj)
    return ImportHtmlOut(
        project=_serialize_project(proj, pages),
        page=_serialize_page(pg),
        version=_serialize_version(ver_row, validation.referenced_hashes),
        warnings=validation.warnings,
    )


@page_router.get("/api/pages/{page_id}/versions", response_model=list[ProjectVersionOut])
async def list_page_versions(
    page_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await _require_owned_page(db, page_id, user)
    res = await db.execute(
        select(ProjectVersion)
        .where(ProjectVersion.page_id == pg.id)
        .order_by(ProjectVersion.version_num.desc())
    )
    return [_serialize_version(v) for v in res.scalars().all()]


@page_router.patch("/api/pages/{page_id}/versions/{version_num}/commit-message", response_model=ProjectVersionOut)
async def update_page_version_commit_message(
    page_id: str,
    body: CommitMessageUpdate,
    version_num: int = ApiPath(..., ge=1),
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, pg = await _require_owned_page(db, page_id, user)
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.page_id == pg.id,
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")
    ver.commit_message = body.commit_message
    await db.commit()
    await db.refresh(ver)
    return _serialize_version(ver)


@page_router.get("/api/pages/{page_id}/versions/{version_num}/preview", response_class=HTMLResponse)
async def preview_page_version(
    page_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.page_id == pg.id,
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")
    try:
        html = read_nas_version_html(user.ldap_username, proj.id, version_num, page_id=pg.id)
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="版本快照文件缺失")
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
    proj, pg = await _require_owned_page(db, page_id, user)
    if pg.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中禁止保存可视化微调，请等待任务完成或先停止任务",
        )
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.page_id == pg.id,
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")

    max_ver_res = await db.execute(
        select(func.coalesce(func.max(ProjectVersion.version_num), 0)).where(
            ProjectVersion.page_id == pg.id
        )
    )
    next_ver = int(max_ver_res.scalar_one()) + 1

    next_src_dir = copy_nas_version_src(user.ldap_username, proj.id, version_num, next_ver, page_id=pg.id)
    if next_src_dir is not None:
        overrides_path = next_src_dir / "visual_overrides.js"
        existing_js = overrides_path.read_text(encoding="utf-8", errors="replace") if overrides_path.exists() else ""
        atomic_write_text(overrides_path, build_visual_overrides_script(body.patches, existing_js))
        src_index_path = next_src_dir / "index.html"
        src_index_html = ensure_visual_overrides_script_tag(src_index_path.read_text(encoding="utf-8", errors="replace"))
        atomic_write_text(src_index_path, src_index_html)
        bundled_html, _ = bundle_local_workspace_html(src_index_html, next_src_dir)
        validation = validate_html_artifact(
            bundled_html,
            asset_resolver=lambda h: resolve_project_asset_image_path(user.ldap_username, proj.id, h),
        )
        if not validation.ok:
            import shutil as _shutil
            _shutil.rmtree(next_src_dir, ignore_errors=True)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="可视化微调回写校验未通过：" + "；".join(validation.errors),
            )
        nas_path = commit_html_to_nas_version(
            user.ldap_username, proj.id, next_ver, validation.normalized_html, page_id=pg.id
        )
        sync_baseline_to_workdir(user.ldap_username, proj.id, next_ver, page_id=pg.id)
    else:
        try:
            raw_html = read_nas_version_html(user.ldap_username, proj.id, version_num, page_id=pg.id)
        except FileNotFoundError:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="版本快照文件缺失")
        patched_html = apply_visual_patches(raw_html, body.patches)
        validation = validate_html_artifact(
            patched_html,
            asset_resolver=lambda h: resolve_project_asset_image_path(user.ldap_username, proj.id, h),
        )
        if not validation.ok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="可视化微调回写校验未通过：" + "；".join(validation.errors),
            )
        nas_path = commit_html_to_nas_version(
            user.ldap_username, proj.id, next_ver, validation.normalized_html, page_id=pg.id
        )
        workdir = get_project_workdir(user.ldap_username, proj.id, page_id=pg.id)
        atomic_write_text(workdir / "index.html", validation.normalized_html)

    summary_txt = body.summary.strip() or f"可视化拖拽微调（基于 V{version_num}，修改 {len(body.patches)} 处控件）"
    ver_row = ProjectVersion(
        project_id=proj.id,
        page_id=pg.id,
        version_num=next_ver,
        parent_version=version_num,
        nas_path=str(nas_path),
        referenced_hashes=json.dumps(validation.referenced_hashes),
        run_id=None,
        prompt_summary=summary_txt[:240],
        suggested_commit_message=suggest_for_visual_patch(body.patches),
    )
    db.add(ver_row)
    pg.current_version = next_ver
    pg.baseline_version = next_ver
    pg.pending_revert_note = (
        f"用户在画布中对 V{version_num} 进行了可视化微调（{summary_txt}），"
        f"已保存为最新基准 V{next_ver}（见 <style id=\"pf-visual-overrides\"> 与 DOM 更新），"
        f"请保留这些位置/尺寸/文案调整并继续后续迭代。"
    )
    pg.updated_at = utcnow()
    proj.updated_at = utcnow()
    await db.commit()
    await db.refresh(pg)
    await db.refresh(proj)
    await db.refresh(ver_row)
    pages = await _ensure_project_pages(db, proj)
    return ImportHtmlOut(
        project=_serialize_project(proj, pages),
        page=_serialize_page(pg),
        version=_serialize_version(ver_row, validation.referenced_hashes),
        warnings=validation.warnings,
    )


@page_router.post("/api/pages/{page_id}/baseline", response_model=PageOut)
async def set_page_baseline(
    page_id: str,
    body: SetBaselineRequest,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    if pg.is_running:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI 任务运行中，无法切换基线版本",
        )
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.page_id == pg.id,
            ProjectVersion.version_num == body.version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{body.version_num} 不存在")
    restore_workdir_from_version(user.ldap_username, proj.id, body.version_num, page_id=pg.id)
    pg.baseline_version = body.version_num
    if body.version_num < pg.current_version:
        pg.pending_revert_note = (
            f"用户主动将当前基线从 V{pg.current_version} 回滚至历史版本 V{body.version_num} 继续修改。"
            f"磁盘上的代码已还原为 V{body.version_num}，请以此作为唯一事实代码基准。"
        )
    else:
        pg.pending_revert_note = None
    pg.updated_at = utcnow()
    await db.commit()
    await db.refresh(pg)
    return _serialize_page(pg)


@page_router.get("/api/pages/{page_id}/versions/{version_num}/export")
async def export_page_version_offline(
    page_id: str,
    version_num: int,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    proj, pg = await _require_owned_page(db, page_id, user)
    res = await db.execute(
        select(ProjectVersion).where(
            ProjectVersion.page_id == pg.id,
            ProjectVersion.version_num == version_num,
        )
    )
    ver = res.scalar_one_or_none()
    if not ver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"版本 V{version_num} 不存在")
    html = read_nas_version_html(user.ldap_username, proj.id, version_num, page_id=pg.id)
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
