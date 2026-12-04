from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Iterable, Literal, Optional

from PIL import Image

from app.config import settings


_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,80}$")
_SAFE_HASH_RE = re.compile(r"^[a-f0-9]{64}$")


def _assert_safe_segment(value: str, label: str) -> str:
    if not value or not _SAFE_ID_RE.match(value) or ".." in value or "/" in value or "\\" in value:
        raise ValueError(f"非法的 {label} 标识，已拒绝路径访问")
    return value


def _assert_within(base: Path, target: Path) -> Path:
    base_res = base.resolve()
    target_res = target.resolve()
    try:
        target_res.relative_to(base_res)
    except ValueError:
        raise PermissionError("检测到越权路径或目录穿越访问，已拦截")
    return target_res


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def atomic_write_text(path: Path, content: str) -> None:
    atomic_write_bytes(path, content.encode("utf-8"))


# ---------------------------------------------------------------------------
# Local SSD Fixed Workspace: /data/work/<user_ldap>/<project_id>/
# Fixed per-project cwd guarantees CC/DSH --resume session_id hits 100%
# ---------------------------------------------------------------------------
def get_project_workdir(user_ldap: str, project_id: str) -> Path:
    u = _assert_safe_segment(user_ldap, "user_ldap")
    p = _assert_safe_segment(project_id, "project_id")
    work = _assert_within(settings.work_path, settings.work_path / u / p)
    work.mkdir(parents=True, exist_ok=True)
    return work


def get_project_sessions_dir(user_ldap: str, project_id: str) -> Path:
    d = get_project_workdir(user_ldap, project_id) / ".context" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# NAS Persistent Storage:
#   <NAS>/assets/elements/<sha256>.png
#   <NAS>/workspaces/<user_ldap>/<project_id>/versions/v{N}/index.html
# ---------------------------------------------------------------------------
def get_nas_elements_dir() -> Path:
    d = settings.nas_path / "assets" / "elements"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_nas_element_image_path(image_hash: str) -> Path:
    if not _SAFE_HASH_RE.match(image_hash):
        raise ValueError("非法的图元图片 Hash")
    return _assert_within(get_nas_elements_dir(), get_nas_elements_dir() / f"{image_hash}.png")


def save_immutable_element_image(raw_bytes: bytes) -> tuple[str, Path, int, int, int]:
    """Normalize uploaded PNG/JPG into immutable SHA-256 PNG in NAS asset pool."""
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        img.load()
    except Exception as exc:
        raise ValueError(f"无法解析图片文件，请上传合法的 PNG 或 JPG 图片: {exc}")

    width, height = img.size
    if width <= 0 or height <= 0 or width > 4096 or height > 4096:
        raise ValueError("图片尺寸不合法（最大支持 4096×4096）")

    # Normalize to PNG bytes for deterministic content-addressed hashing
    out_buf = io.BytesIO()
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGBA")
    img.save(out_buf, format="PNG", optimize=True)
    png_bytes = out_buf.getvalue()

    sha = hashlib.sha256(png_bytes).hexdigest()
    target = get_nas_element_image_path(sha)
    # Content-addressed immutable write: safe under concurrent duplicate uploads
    if not target.exists():
        atomic_write_bytes(target, png_bytes)
    return sha, target, width, height, len(png_bytes)


def get_nas_project_versions_dir(user_ldap: str, project_id: str) -> Path:
    u = _assert_safe_segment(user_ldap, "user_ldap")
    p = _assert_safe_segment(project_id, "project_id")
    d = _assert_within(settings.nas_path, settings.nas_path / "workspaces" / u / p / "versions")
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_nas_version_html_path(user_ldap: str, project_id: str, version_num: int) -> Path:
    if version_num < 1:
        raise ValueError("版本号必须 >= 1")
    vdir = get_nas_project_versions_dir(user_ldap, project_id)
    return _assert_within(vdir, vdir / f"v{version_num}" / "index.html")


def read_nas_version_html(user_ldap: str, project_id: str, version_num: int) -> str:
    path = get_nas_version_html_path(user_ldap, project_id, version_num)
    if not path.exists():
        raise FileNotFoundError(f"版本 V{version_num} 产物文件不存在")
    return path.read_text(encoding="utf-8")


def commit_html_to_nas_version(
    user_ldap: str, project_id: str, version_num: int, html_content: str
) -> Path:
    """Atomically write validated HTML into immutable NAS version snapshot."""
    target = get_nas_version_html_path(user_ldap, project_id, version_num)
    atomic_write_text(target, html_content)
    return target


def sync_baseline_to_workdir(user_ldap: str, project_id: str, baseline_version: int) -> Path:
    """Synchronize NAS baseline version into fixed local SSD workdir before running."""
    workdir = get_project_workdir(user_ldap, project_id)
    index_path = workdir / "index.html"
    if baseline_version > 0:
        nas_html = read_nas_version_html(user_ldap, project_id, baseline_version)
        atomic_write_text(index_path, nas_html)
    else:
        if index_path.exists():
            index_path.unlink()
    return workdir


def restore_workdir_from_version(user_ldap: str, project_id: str, version_num: int) -> None:
    """Restore local workdir index.html back to previous good version on error/timeout/revert."""
    sync_baseline_to_workdir(user_ldap, project_id, version_num)


def get_nas_deconstruct_dir(
    user_ldap: str,
    project_id: str,
    kind: Literal["sources", "crops"],
) -> Path:
    if kind not in ("sources", "crops"):
        raise ValueError("非法的拆解资源目录类型")
    u = _assert_safe_segment(user_ldap, "user_ldap")
    p = _assert_safe_segment(project_id, "project_id")
    d = _assert_within(
        settings.nas_path,
        settings.nas_path / "workspaces" / u / p / "deconstruct" / kind,
    )
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_nas_deconstruct_asset_path(
    user_ldap: str,
    project_id: str,
    kind: Literal["sources", "crops"],
    image_hash: str,
) -> Path:
    if not _SAFE_HASH_RE.match(image_hash):
        raise ValueError("非法的拆解图片 Hash")
    base = get_nas_deconstruct_dir(user_ldap, project_id, kind)
    return _assert_within(base, base / f"{image_hash}.png")


def resolve_project_asset_image_path(
    user_ldap: str,
    project_id: str,
    image_hash: str,
) -> Path:
    """Resolve ./assets/<hash>.png from project-private crops first, then shared elements."""
    if not _SAFE_HASH_RE.match(image_hash):
        raise ValueError("非法的图元图片 Hash")
    crop_path = get_nas_deconstruct_asset_path(user_ldap, project_id, "crops", image_hash)
    if crop_path.exists():
        return crop_path
    return get_nas_element_image_path(image_hash)


def prepare_run_element_snapshot(
    user_ldap: str,
    project_id: str,
    run_id: str,
    elements: Iterable[dict],
    reference_image_hash: Optional[str] = None,
) -> tuple[Path, dict]:
    """
    Snapshot selected elements (shared or project-private crops) into:
      <workdir>/.context/elements/manifest.json
      <workdir>/.context/elements/<hash>.png
    Isolated from subsequent edits or soft-deletes in the shared library.
    """
    workdir = get_project_workdir(user_ldap, project_id)
    ctx_dir = workdir / ".context" / "elements"
    if ctx_dir.exists():
        shutil.rmtree(ctx_dir, ignore_errors=True)
    ctx_dir.mkdir(parents=True, exist_ok=True)

    manifest_items = []
    for item in elements:
        img_hash = item["image_hash"]
        src_png = resolve_project_asset_image_path(user_ldap, project_id, img_hash)
        dst_png = ctx_dir / f"{img_hash}.png"
        if src_png.exists():
            shutil.copy2(src_png, dst_png)
        local_rel = f".context/elements/{img_hash}.png"
        entry = {
            "element_id": item["element_id"],
            "source": item.get("source", "shared"),
            "name": item["name"],
            "category": item.get("category", "通用控件"),
            "description": item["description"],
            "appearance_desc": item.get("appearance_desc") or "",
            "effect_desc": item.get("effect_desc") or "",
            "interaction_desc": item.get("interaction_desc") or "",
            "base_width": item.get("base_width"),
            "base_height": item.get("base_height"),
            "bbox_rel": item.get("bbox_rel"),
            "image_hash": img_hash,
            "local_path": local_rel,
            "local_image_path": local_rel,
            "export_asset_path": f"./assets/{img_hash}.png",
        }
        manifest_items.append(entry)

    manifest: dict = {"run_id": run_id, "elements": manifest_items}
    if reference_image_hash and _SAFE_HASH_RE.match(reference_image_hash):
        src_ref = get_nas_deconstruct_asset_path(user_ldap, project_id, "sources", reference_image_hash)
        if src_ref.exists():
            shutil.copy2(src_ref, ctx_dir / "reference_design.png")
            manifest["reference_image_path"] = ".context/elements/reference_design.png"

    manifest_path = ctx_dir / "manifest.json"
    atomic_write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest_path, manifest


def delete_project_storage(user_ldap: str, project_id: str) -> None:
    """Clean up both local SSD workdir and NAS workspace on project deletion."""
    u = _assert_safe_segment(user_ldap, "user_ldap")
    p = _assert_safe_segment(project_id, "project_id")
    work = _assert_within(settings.work_path, settings.work_path / u / p)
    nas = _assert_within(settings.nas_path, settings.nas_path / "workspaces" / u / p)
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    if nas.exists():
        shutil.rmtree(nas, ignore_errors=True)
