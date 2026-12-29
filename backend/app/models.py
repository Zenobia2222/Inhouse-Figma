from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str = "") -> str:
    uid = uuid.uuid4().hex[:16]
    return f"{prefix}_{uid}" if prefix else uid


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("prj"))
    owner_ldap: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    session_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    current_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    baseline_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pending_revert_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_running: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    active_run_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    pages: Mapped[list["ProjectPage"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="ProjectPage.sort_order, ProjectPage.created_at",
    )
    versions: Mapped[list["ProjectVersion"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="ProjectVersion.version_num"
    )
    runs: Mapped[list["Run"]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="Run.created_at"
    )
    designs: Mapped[list["ProjectDesign"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="ProjectDesign.sort_order, ProjectDesign.created_at",
    )


class ProjectPage(Base):
    """Phase 4 v2.0 first-class page entity: Project (1) -> Page (N: screen | flow) -> Version (N)."""

    __tablename__ = "project_pages"

    origin_kind: Mapped[str] = mapped_column(String(16), default="manual", nullable=False)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("pag"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), default="page", nullable=False)
    page_type: Mapped[str] = mapped_column(String(16), default="screen", nullable=False)  # screen | flow
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    session_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    current_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    baseline_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pending_revert_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_running: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    active_run_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    project: Mapped["Project"] = relationship(back_populates="pages")
    versions: Mapped[list["ProjectVersion"]] = relationship(
        back_populates="page", cascade="all, delete-orphan", order_by="ProjectVersion.version_num"
    )
    runs: Mapped[list["Run"]] = relationship(
        back_populates="page", cascade="all, delete-orphan", order_by="Run.created_at"
    )
    designs: Mapped[list["ProjectDesign"]] = relationship(
        back_populates="page",
        cascade="all, delete-orphan",
        order_by="ProjectDesign.sort_order, ProjectDesign.created_at",
    )


class ProjectVersion(Base):
    __tablename__ = "project_versions"
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (
        UniqueConstraint("page_id", "version_num", name="uq_page_version_num"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("ver"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), index=True, nullable=False
    )
    page_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("project_pages.id", ondelete="CASCADE"), index=True, nullable=True
    )
    version_num: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    nas_path: Mapped[str] = mapped_column(String(512), nullable=False)
    referenced_hashes: Mapped[str] = mapped_column(Text, default="[]", nullable=False)  # JSON array
    run_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    prompt_summary: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    commit_message: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    suggested_commit_message: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    project: Mapped["Project"] = relationship(back_populates="versions")
    page: Mapped[Optional["ProjectPage"]] = relationship(back_populates="versions")


class SharedElement(Base):
    __tablename__ = "elements"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("elm"))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(48), default="通用控件", nullable=False)
    purpose: Mapped[str] = mapped_column(Text, default="", nullable=False)
    behavior: Mapped[str] = mapped_column(Text, default="", nullable=False)
    appearance_desc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    effect_desc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    interaction_desc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    base_width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    base_height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    element_kind: Mapped[Optional[str]] = mapped_column(String(16), nullable=True, default=None)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    image_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    nas_image_path: Mapped[str] = mapped_column(String(512), nullable=False)
    creator_ldap: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    is_preset: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class Run(Base):
    __tablename__ = "runs"

    run_kind: Mapped[str] = mapped_column(String(16), default="prototype", nullable=False)
    assembly_plan_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("run"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), index=True, nullable=False
    )
    page_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("project_pages.id", ondelete="CASCADE"), index=True, nullable=True
    )
    user_ldap: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(String(24), default="auto", nullable=False)
    element_ids: Mapped[str] = mapped_column(Text, default="[]", nullable=False)  # JSON array of IDs
    element_snapshots_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)  # Frozen display info
    source_page_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)  # Flow assembly source pages
    mastergo_bundle_id: Mapped[Optional[str]] = mapped_column(String(48), nullable=True, index=True)
    viewport_width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    viewport_height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    baseline_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    result_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="running", index=True, nullable=False)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message_safe: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_detail_safe: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped["Project"] = relationship(back_populates="runs")
    page: Mapped[Optional["ProjectPage"]] = relationship(back_populates="runs")
    events: Mapped[list["RunEvent"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="RunEvent.seq"
    )


class RunEvent(Base):
    __tablename__ = "run_events"
    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_run_event_seq"),
        Index("ix_run_events_run_seq", "run_id", "seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    card_type: Mapped[str] = mapped_column(String(24), nullable=False)  # thinking|read|edit|validate
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    run: Mapped["Run"] = relationship(back_populates="events")


class SfsRun(Base):
    __tablename__ = "sfs_runs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("sfs"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), index=True, nullable=False
    )
    page_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("project_pages.id", ondelete="CASCADE"), index=True, nullable=True
    )
    user_ldap: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    version_num: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    include_session: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    instruction: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="running", index=True, nullable=False)
    markdown: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    facts_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    manifest_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    warnings_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    error_message_safe: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped["Project"] = relationship()
    events: Mapped[list["SfsRunEvent"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="SfsRunEvent.seq"
    )


class SfsRunEvent(Base):
    __tablename__ = "sfs_run_events"
    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_sfs_run_event_seq"),
        Index("ix_sfs_run_events_run_seq", "run_id", "seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("sfs_runs.id", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    card_type: Mapped[str] = mapped_column(String(24), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    run: Mapped["SfsRun"] = relationship(back_populates="events")


class UserSetting(Base):
    """Per-LDAP-user Fernet-encrypted BYOK API key storage (US-11)."""

    __tablename__ = "user_settings"

    user_ldap: Mapped[str] = mapped_column(String(128), primary_key=True)
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_masked: Mapped[str] = mapped_column(String(32), nullable=False)
    preferred_model: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    deconstruct_model: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    gateway_base_url: Mapped[Optional[str]] = mapped_column(String(256), nullable=True)
    deconstruct_api_key_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    deconstruct_api_key_masked: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    mastergo_token_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    mastergo_token_masked: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    harness_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class ProjectDesign(Base):
    """Per-page design draft pool (Phase 4 v2.0: Page-isolated reference PNGs)."""

    __tablename__ = "project_designs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("des"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), index=True, nullable=False
    )
    page_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("project_pages.id", ondelete="CASCADE"), index=True, nullable=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    image_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    width: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    height: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    project: Mapped["Project"] = relationship(back_populates="designs")
    page: Mapped[Optional["ProjectPage"]] = relationship(back_populates="designs")


class MasterGoBundle(Base):
    """Phase 5: Immutable offline compiled design snapshot from MasterGo MCP."""

    __tablename__ = "mastergo_bundles"

    id: Mapped[str] = mapped_column(String(48), primary_key=True, default=lambda: new_id("mgb"))
    project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("projects.id", ondelete="CASCADE"), index=True, nullable=False
    )
    page_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("project_pages.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_ldap: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    state: Mapped[str] = mapped_column(String(24), default="QUEUED", index=True, nullable=False)
    file_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    page_node_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    layer_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    frame_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    canvas_width: Mapped[int] = mapped_column(Integer, default=1920, nullable=False)
    canvas_height: Mapped[int] = mapped_column(Integer, default=1200, nullable=False)
    reference_image_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reference_source: Mapped[str] = mapped_column(String(24), default="none", nullable=False)
    section_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    asset_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    asset_hashes_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    missing_fonts_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    manifest_digest: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


# ---------------------------------------------------------------------------
# Phase 6: Team Shared Design Library (two-level hierarchy, immutable versions)
# ---------------------------------------------------------------------------
class DesignLibraryProject(Base):
    __tablename__ = "design_library_projects"
    __table_args__ = (
        Index(
            "uq_dlp_name_active",
            "name",
            unique=True,
            sqlite_where=text("is_deleted = 0"),
            postgresql_where=text("is_deleted = false"),
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("dlp"))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    creator_ldap: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class DesignLibraryFolder(Base):
    __tablename__ = "design_library_folders"
    __table_args__ = (
        Index("ix_dlf_project_active", "library_project_id", "is_deleted", "sort_order"),
        Index(
            "uq_dlf_project_name_active",
            "library_project_id",
            "name",
            unique=True,
            sqlite_where=text("is_deleted = 0"),
            postgresql_where=text("is_deleted = false"),
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("dlf"))
    library_project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("design_library_projects.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    creator_ldap: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class DesignAsset(Base):
    __tablename__ = "design_assets"
    __table_args__ = (
        Index("ix_das_folder_active", "folder_id", "is_deleted", "updated_at"),
        Index("ix_das_project_active", "library_project_id", "is_deleted", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("das"))
    library_project_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("design_library_projects.id", ondelete="RESTRICT"), nullable=False
    )
    folder_id: Mapped[Optional[str]] = mapped_column(
        String(40), ForeignKey("design_library_folders.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    creator_ldap: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class DesignAssetVersion(Base):
    __tablename__ = "design_asset_versions"
    __table_args__ = (
        UniqueConstraint("asset_id", "version_num", name="uq_design_asset_version_num"),
        Index("ix_dav_asset_active_ver", "asset_id", "is_deleted", "version_num"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("dav"))
    asset_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("design_assets.id", ondelete="RESTRICT"), nullable=False
    )
    version_num: Mapped[int] = mapped_column(Integer, nullable=False)
    version_label: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    image_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    width: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    height: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    uploader_ldap: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    mastergo_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class DeconstructJob(Base):
    __tablename__ = "deconstruct_jobs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("dcj"))
    project_id: Mapped[str] = mapped_column(String(40), ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    owner_ldap: Mapped[str] = mapped_column(String(64), index=True)
    source_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default="running", index=True)
    model: Mapped[str] = mapped_column(String(256))
    last_seq: Mapped[int] = mapped_column(Integer, default=0)
    result_json: Mapped[Optional[str]] = mapped_column(Text)
    error_code: Mapped[Optional[str]] = mapped_column(String(64))
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class DeconstructJobEvent(Base):
    __tablename__ = "deconstruct_job_events"
    __table_args__ = (
        UniqueConstraint("job_id", "seq", name="uq_deconstruct_job_event_seq"),
        Index("ix_deconstruct_job_events_job_seq", "job_id", "seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(String(40), ForeignKey("deconstruct_jobs.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    card_type: Mapped[str] = mapped_column(String(24))
    payload_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AssemblySession(Base):
    __tablename__ = "assembly_sessions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("asm"))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    workbench_page_id: Mapped[str] = mapped_column(ForeignKey("project_pages.id", ondelete="CASCADE"), index=True)
    owner_ldap: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    source_snapshots_json: Mapped[str] = mapped_column(Text, default="[]")
    context_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    active_turn_id: Mapped[Optional[str]] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AssemblyMessage(Base):
    __tablename__ = "assembly_messages"
    __table_args__ = (UniqueConstraint("session_id", "seq", name="uq_assembly_msg_seq"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("amsg"))
    session_id: Mapped[str] = mapped_column(ForeignKey("assembly_sessions.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    references_json: Mapped[str] = mapped_column(Text, default="[]")
    tool_trace_json: Mapped[str] = mapped_column(Text, default="[]")
    plan_id: Mapped[Optional[str]] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16), default="completed")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AssemblyPlan(Base):
    __tablename__ = "assembly_plans"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("apl"))
    session_id: Mapped[str] = mapped_column(ForeignKey("assembly_sessions.id", ondelete="CASCADE"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    source_snapshots_json: Mapped[str] = mapped_column(Text)
    plan_json: Mapped[str] = mapped_column(Text)
    plan_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="ready")
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), unique=True, nullable=True)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    target_page_id: Mapped[Optional[str]] = mapped_column(String(40))
    run_id: Mapped[Optional[str]] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
