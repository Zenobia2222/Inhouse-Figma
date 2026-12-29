"""Convert database records into API response models."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.models import (
    Project,
    ProjectDesign,
    ProjectPage,
    ProjectVersion,
    Run,
    SfsRun,
    SharedElement,
)
from app.schemas import (
    AttachedElementSnapshot,
    ElementOut,
    PageOut,
    ProjectDesignOut,
    ProjectOut,
    ProjectVersionOut,
    RunOut,
    SfsRunOut,
    StandardTraceEvent,
)


def as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def serialize_page(pg: ProjectPage) -> PageOut:
    return PageOut(
        origin_kind=getattr(pg, "origin_kind", None) or "manual",
        id=pg.id,
        project_id=pg.project_id,
        name=pg.name,
        slug=pg.slug,
        page_type="flow" if pg.page_type == "flow" else "screen",
        sort_order=pg.sort_order,
        session_id=pg.session_id,
        current_version=pg.current_version,
        baseline_version=pg.baseline_version,
        pending_revert_note=pg.pending_revert_note,
        is_running=pg.is_running,
        active_run_id=pg.active_run_id,
        created_at=as_utc(pg.created_at) or pg.created_at,
        updated_at=as_utc(pg.updated_at) or pg.updated_at,
    )


def serialize_project(p: Project, pages: Optional[list[ProjectPage]] = None) -> ProjectOut:
    page_outs = [serialize_page(pg) for pg in (pages or [])]
    return ProjectOut(
        id=p.id,
        owner_ldap=p.owner_ldap,
        name=p.name,
        session_id=p.session_id,
        current_version=p.current_version,
        baseline_version=p.baseline_version,
        pending_revert_note=p.pending_revert_note,
        is_running=p.is_running,
        active_run_id=p.active_run_id,
        pages=page_outs,
        created_at=as_utc(p.created_at) or p.created_at,
        updated_at=as_utc(p.updated_at) or p.updated_at,
    )


def serialize_element(e: SharedElement, current_user_ldap: str) -> ElementOut:
    file_ext = "svg" if Path(e.nas_image_path or "").suffix.lower() == ".svg" else "png"
    return ElementOut(
        id=e.id,
        name=e.name,
        category=e.category,
        purpose=getattr(e, "purpose", "") or e.description,
        behavior=getattr(e, "behavior", "") or "",
        appearance_desc=getattr(e, "appearance_desc", None),
        effect_desc=getattr(e, "effect_desc", None),
        interaction_desc=getattr(e, "interaction_desc", None),
        base_width=getattr(e, "base_width", None),
        base_height=getattr(e, "base_height", None),
        element_kind=getattr(e, "element_kind", None),
        description=e.description,
        image_hash=e.image_hash,
        image_url=f"/api/elements/assets/{e.image_hash}.{file_ext}",
        file_ext=file_ext,
        creator_ldap=e.creator_ldap,
        can_edit=(e.creator_ldap == current_user_ldap),
        version=e.version,
        is_preset=e.is_preset,
        created_at=as_utc(e.created_at) or e.created_at,
        updated_at=as_utc(e.updated_at) or e.updated_at,
    )


def serialize_version(v: ProjectVersion, hashes: Optional[list[str]] = None) -> ProjectVersionOut:
    if hashes is None:
        try:
            parsed = json.loads(v.referenced_hashes or "[]")
            hashes = parsed if isinstance(parsed, list) else []
        except Exception:
            hashes = []
    return ProjectVersionOut(
        id=v.id,
        project_id=v.project_id,
        page_id=v.page_id,
        version_num=v.version_num,
        parent_version=getattr(v, "parent_version", 0),
        referenced_hashes=hashes,
        run_id=v.run_id,
        prompt_summary=v.prompt_summary,
        commit_message=getattr(v, "commit_message", "") or "",
        suggested_commit_message=getattr(v, "suggested_commit_message", "") or "",
        has_external_assets=len(hashes) > 0,
        created_at=as_utc(v.created_at) or v.created_at,
    )


def serialize_run(r: Run, latest_version_map: Optional[dict[str, int]] = None) -> RunOut:
    try:
        elem_ids = json.loads(r.element_ids or "[]")
    except Exception:
        elem_ids = []
    try:
        snapshots_raw = json.loads(r.element_snapshots_json or "[]")
    except Exception:
        snapshots_raw = []
    attached: list[AttachedElementSnapshot] = []
    if isinstance(snapshots_raw, list):
        for item in snapshots_raw:
            try:
                if latest_version_map and isinstance(item, dict) and item.get("design_asset_id"):
                    item = {**item, "latest_version_num": latest_version_map.get(str(item["design_asset_id"]))}
                attached.append(AttachedElementSnapshot(**item))
            except Exception:
                continue

    events: list[StandardTraceEvent] = []
    for ev_row in sorted(r.events, key=lambda x: x.seq):
        try:
            events.append(StandardTraceEvent.model_validate_json(ev_row.payload_json))
        except Exception:
            continue

    try:
        src_page_ids = json.loads(getattr(r, "source_page_ids_json", "[]") or "[]")
    except Exception:
        src_page_ids = []
    return RunOut(
        run_kind=getattr(r, "run_kind", None) or "prototype",
        assembly_plan_id=getattr(r, "assembly_plan_id", None),
        id=r.id,
        project_id=r.project_id,
        page_id=getattr(r, "page_id", None),
        user_ldap=r.user_ldap,
        prompt=r.prompt,
        mode=getattr(r, "mode", "auto"),
        element_ids=elem_ids,
        attached_elements=attached,
        source_page_ids=src_page_ids,
        mastergo_bundle_id=getattr(r, "mastergo_bundle_id", None),
        baseline_version=r.baseline_version,
        result_version=r.result_version,
        status=r.status,  # type: ignore[arg-type]
        error_code=getattr(r, "error_code", None),
        error_message_safe=r.error_message_safe,
        events=events,
        created_at=as_utc(r.created_at) or r.created_at,
        finished_at=as_utc(r.finished_at),
    )


def serialize_sfs_run(r: SfsRun) -> SfsRunOut:
    try:
        facts = json.loads(r.facts_json or "null")
    except Exception:
        facts = None
    try:
        manifest = json.loads(r.manifest_json or "null")
    except Exception:
        manifest = None
    try:
        warnings = json.loads(r.warnings_json or "[]")
    except Exception:
        warnings = []
    events: list[StandardTraceEvent] = []
    for row in sorted(r.events, key=lambda x: x.seq):
        try:
            events.append(StandardTraceEvent.model_validate_json(row.payload_json))
        except Exception:
            continue
    return SfsRunOut(
        id=r.id,
        project_id=r.project_id,
        page_id=r.page_id,
        source=r.source,
        version_num=r.version_num,
        include_session=r.include_session,
        instruction=r.instruction,
        status=r.status,
        markdown=r.markdown,
        facts=facts,
        manifest=manifest,
        warnings=warnings,
        events=events,
        error_message_safe=r.error_message_safe,
        created_at=as_utc(r.created_at) or r.created_at,
        finished_at=as_utc(r.finished_at),
    )


def serialize_project_design(d: ProjectDesign) -> ProjectDesignOut:
    img_url = (
        f"/api/pages/{d.page_id}/designs/{d.id}/image"
        if getattr(d, "page_id", None)
        else f"/api/projects/{d.project_id}/designs/{d.id}/image"
    )
    return ProjectDesignOut(
        id=d.id,
        project_id=d.project_id,
        page_id=getattr(d, "page_id", None),
        name=d.name,
        image_hash=d.image_hash,
        width=d.width,
        height=d.height,
        sort_order=d.sort_order,
        image_url=img_url,
        created_at=as_utc(d.created_at) or d.created_at,
    )
