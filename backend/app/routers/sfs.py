"""Start and stream SFS runs and manage SFS skill definitions."""

from __future__ import annotations

import json

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    status,
)
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.auth import get_current_user
from app.database import async_session_factory, get_db
from app.models import (
    ProjectPage,
)
from app.routers.deps import require_owned_page, require_owned_project
from app.routers.projects import get_default_screen_page
from app.routers.serializers import (
    serialize_sfs_run,
)
from app.schemas import (
    SfsRunCreate,
    SfsRunOut,
    UserInfo,
)
from app.sfs_manager import (
    SKILL_PATHS,
    get_skill_meta,
    read_skill_markdown,
    sfs_manager,
    write_skill_markdown,
)

router = APIRouter()
page_router = APIRouter()


@router.post("/api/projects/{project_id}/sfs-runs", response_model=SfsRunOut, status_code=status.HTTP_202_ACCEPTED)
async def create_sfs_run(
    project_id: str,
    request: Request,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await require_owned_project(db, project_id, user)
    page = await get_default_screen_page(db, project)
    return await _start_sfs_run(request, db, user, page)


async def _start_sfs_run(request: Request, db: AsyncSession, user: UserInfo, page: ProjectPage) -> SfsRunOut:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
    uploads: list[tuple[str, bytes]] = []
    try:
        if content_type in {"multipart/form-data", "application/x-www-form-urlencoded"}:
            async with request.form() as form:
                fields = dict(form)
                if isinstance(fields.get("targets"), str):
                    fields["targets"] = json.loads(fields["targets"])
                body = SfsRunCreate.model_validate(fields)
                for item in form.getlist("files"):
                    if hasattr(item, "read"):
                        uploads.append((item.filename or "input.html", await item.read()))
        else:
            body = SfsRunCreate.model_validate_json(await request.body())
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_input=False, include_url=False)) from exc
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail="组件列表格式错误") from exc
    run = await sfs_manager.start_run(
        db=db,
        user_ldap=user.ldap_username,
        page=page,
        source=body.source,
        version_num=body.version_num,
        include_session=body.include_session,
        instruction=body.instruction,
        files=uploads,
        targets=[item.model_dump() for item in body.targets],
        skill_override=body.skill_override,
    )
    return serialize_sfs_run(run)


@router.get("/api/sfs-runs/{run_id}", response_model=SfsRunOut)
async def get_sfs_run(
    run_id: str,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    run = await sfs_manager.get_run(db, user.ldap_username, run_id)
    return serialize_sfs_run(run)


# ---------------------------------------------------------------------------
# SFS Skill online viewing & editing (SKILL.md bodies under .claude/skills/)
# ---------------------------------------------------------------------------

class SfsSkillContentIn(BaseModel):
    content: str = Field(..., min_length=1, max_length=200_000)


@router.get("/api/sfs-skills")
async def list_sfs_skills(user: UserInfo = Depends(get_current_user)):
    """List available SFS skills with metadata; default skill is flagged."""
    return [get_skill_meta(skill_id, user.ldap_username) for skill_id in SKILL_PATHS]


@router.get("/api/sfs-skills/{skill_id}")
async def get_sfs_skill(
    skill_id: str,
    user: UserInfo = Depends(get_current_user),
):
    """Return one skill's editable Markdown body (front-matter stripped)."""
    meta = get_skill_meta(skill_id, user.ldap_username)
    return {**meta, "content": read_skill_markdown(skill_id, user.ldap_username)}


@router.put("/api/sfs-skills/{skill_id}")
async def save_sfs_skill(
    skill_id: str,
    body: SfsSkillContentIn,
    user: UserInfo = Depends(get_current_user),
):
    """Persist an edited SKILL.md body; front-matter is preserved from the original file."""
    content = write_skill_markdown(skill_id, body.content, user.ldap_username)
    return {**get_skill_meta(skill_id, user.ldap_username), "content": content}


@router.get("/api/sfs-runs/{run_id}/stream")
async def stream_sfs_run(
    run_id: str,
    afterSeq: int = Query(default=0, ge=0),
    user: UserInfo = Depends(get_current_user),
):
    async with async_session_factory() as db:
        await sfs_manager.get_run(db, user.ldap_username, run_id)
    return EventSourceResponse(
        sfs_manager.stream(run_id, after_seq=afterSeq),
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@page_router.post("/api/pages/{page_id}/sfs-runs", response_model=SfsRunOut, status_code=status.HTTP_202_ACCEPTED)
async def create_page_sfs_run(
    page_id: str,
    request: Request,
    user: UserInfo = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    _, page = await require_owned_page(db, page_id, user)
    return await _start_sfs_run(request, db, user, page)
