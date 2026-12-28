"""Check ownership of projects and pages for API requests."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Project, ProjectPage
from app.schemas import UserInfo


async def require_owned_page(
    db: AsyncSession, page_id: str, user: UserInfo
) -> tuple[Project, ProjectPage]:
    pg = await db.get(ProjectPage, page_id)
    if not pg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="页面不存在")
    proj = await db.get(Project, pg.project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="页面不存在或无访问权限")
    return proj, pg


async def require_owned_project(db: AsyncSession, project_id: str, user: UserInfo) -> Project:
    proj = await db.get(Project, project_id)
    if not proj or proj.owner_ldap != user.ldap_username:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在或无访问权限")
    return proj
