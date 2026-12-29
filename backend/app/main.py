"""Configure the FastAPI application, lifespan, middleware, and routes."""

from __future__ import annotations

import logging
import mimetypes
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

# Ensure strict ES module MIME types work reliably on Windows registries & minimal Linux images
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/wasm", ".wasm")

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import design_library_routes, html_routes
from app.config import settings
from app.crypto import encrypt_api_key, mask_api_key
from app.database import async_session_factory, init_db
from app.deconstruct_manager import deconstruct_manager
from app.harness import telemetry
from app.logging_setup import request_id_var, setup_logging, shutdown_logging
from app.mastergo_pipeline import (
    cleanup_expired_and_finished_bundles,
)
from app.models import UserSetting
from app.routers import (
    assembly,
    auth,
    deconstruct,
    designs,
    elements,
    mastergo,
    pages,
    projects,
    runs,
    sfs,
    system,
    versions,
)
from app.routers import settings as settings_routes
from app.run_manager import run_manager
from app.seed_elements import seed_preset_elements
from app.services.assembly_discussion import recover_turns
from app.sfs_manager import (
    sfs_manager,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    await run_manager.recover_orphaned_runs()
    await recover_turns()
    await sfs_manager.recover_orphaned_runs()
    await deconstruct_manager.recover_orphaned_jobs()
    try:
        await cleanup_expired_and_finished_bundles()
    except Exception:
        logger.exception("Failed to run startup MasterGo bundle cleanup")
    async with async_session_factory() as db:
        await seed_preset_elements(db)
        # Seed encrypted BYOK key for demo user (e.g. zhangsan) on first boot if configured,
        # while other users (lisi/wangwu) remain unconfigured for AC-21 testing.
        seed_user = (settings.seed_demo_byok_user or "").strip()
        if seed_user and settings.llm_api_key:
            existing_key = await db.get(UserSetting, seed_user)
            if not existing_key:
                db.add(
                    UserSetting(
                        user_ldap=seed_user,
                        api_key_encrypted=encrypt_api_key(settings.llm_api_key),
                        api_key_masked=mask_api_key(settings.llm_api_key),
                    )
                )
                await db.commit()
    telemetry.startup()
    try:
        yield
    finally:
        await telemetry.shutdown()
        shutdown_logging()


setup_logging(settings.log_level, settings.log_file, settings.log_retention_days)
logger = logging.getLogger("app.main")

app = FastAPI(
    title="AI 交互原型工作台 API",
    version="1.0.0",
    lifespan=lifespan,
)
app.include_router(html_routes.router, prefix="/api/projects/{project_id}")
app.include_router(html_routes.router, prefix="/api/pages/{page_id}")
app.include_router(design_library_routes.router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@app.middleware("http")
async def request_tracing_middleware(request: Request, call_next):
    raw_req_id = (request.headers.get("x-request-id") or "").strip()
    req_id = raw_req_id if _REQ_ID_RE.match(raw_req_id) else uuid.uuid4().hex[:8]
    token = request_id_var.set(req_id)
    start = time.perf_counter()
    method = request.method
    path = request.url.path
    try:
        response = await call_next(request)
    except Exception:
        duration_ms = (time.perf_counter() - start) * 1000.0
        logger.exception("%s %s -> 500 (%.0fms)", method, path, duration_ms)
        raise
    else:
        duration_ms = (time.perf_counter() - start) * 1000.0
        response.headers["X-Request-ID"] = req_id
        status_code = response.status_code
        is_quiet_path = (
            path == "/api/health"
            or path.startswith("/assets/")
            or (method == "GET" and path.startswith("/api/elements/assets/"))
            or (method == "GET" and path.startswith("/api/design-library/assets/"))
        )
        if status_code >= 500:
            logger.error("%s %s -> %d (%.0fms)", method, path, status_code, duration_ms)
        elif status_code >= 400:
            logger.warning("%s %s -> %d (%.0fms)", method, path, status_code, duration_ms)
        elif is_quiet_path:
            logger.debug("%s %s -> %d (%.0fms)", method, path, status_code, duration_ms)
        else:
            logger.info("%s %s -> %d (%.0fms)", method, path, status_code, duration_ms)
        return response
    finally:
        request_id_var.reset(token)


# Preserve the original registration order across settings and its user aliases.
app.include_router(system.health_router)
app.include_router(auth.router)
app.include_router(settings_routes.router)
app.include_router(auth.user_router)
app.include_router(system.router)


# Preserve the original registration order across project and page routes.
app.include_router(projects.router)
app.include_router(pages.router)
app.include_router(projects.delete_router)


# Keep finalize-kinds between element creation and update/delete.
app.include_router(elements.router)
app.include_router(deconstruct.finalize_router)
app.include_router(elements.mutation_router)

app.include_router(designs.project_router)
app.include_router(deconstruct.router)

# Keep run and SFS routes interleaved with imports and page interactions.
app.include_router(runs.project_list_router)
app.include_router(sfs.router)
app.include_router(runs.create_router)
app.include_router(versions.project_import_router)
app.include_router(runs.router)
app.include_router(versions.project_router)

app.include_router(designs.page_router)
app.include_router(runs.page_router)
app.include_router(pages.interaction_router)
app.include_router(sfs.page_router)
app.include_router(versions.page_router)
app.include_router(mastergo.router)
app.include_router(assembly.router)


# ---------------------------------------------------------------------------
# Packaged Frontend Static Serving (Single-Container / Standalone Delivery)
# ---------------------------------------------------------------------------
_dist_dir = Path(settings.frontend_dist_dir)
_SPA_STATIC_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico",
    ".css", ".js", ".mjs", ".map",
    ".woff", ".woff2", ".ttf", ".eot",
    ".json", ".xml", ".pdf", ".zip",
}

if _dist_dir.exists() and (_dist_dir / "index.html").exists():
    assets_dir = _dist_dir / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")


@app.get("/{full_path:path}", include_in_schema=False)
async def serve_spa(full_path: str):
    rel = full_path.lstrip("/")
    if (
        rel == "api"
        or rel.startswith(("api/", ".context/", "data:"))
        or len(full_path) > 1024
        or any(len(seg.encode("utf-8")) > 255 for seg in full_path.split("/"))
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    try:
        index_file = _dist_dir / "index.html"
        if not index_file.is_file():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
        if rel:
            dist_root = _dist_dir.resolve()
            candidate = (_dist_dir / rel).resolve()
            candidate.relative_to(dist_root)
            if candidate.is_file():
                return FileResponse(candidate)
    except HTTPException:
        raise
    except (ValueError, OSError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    if rel and Path(rel).suffix.lower() in _SPA_STATIC_EXTS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    return FileResponse(_dist_dir / "index.html", headers={"Cache-Control": "no-cache"})
