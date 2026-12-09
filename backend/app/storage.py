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

from PIL import Image, ImageOps

from app.config import settings

ELEMENT_ORIGINAL_MAX_EDGE = 4096
ELEMENT_DISPLAY_MAX_EDGE = 1024
ELEMENT_THUMB_MAX_EDGE = 320
ElementImageVariant = Literal["original", "display", "thumb"]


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


def _encode_resized_png(img: Image.Image, max_edge: int) -> bytes:
    work = img
    if work.mode not in ("RGB", "RGBA"):
        work = work.convert("RGBA")
    w, h = work.size
    if max(w, h) > max_edge:
        scale = max_edge / float(max(w, h))
        nw = max(1, int(round(w * scale)))
        nh = max(1, int(round(h * scale)))
        work = work.resize((nw, nh), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    work.save(buf, format="PNG", compress_level=6)
    return buf.getvalue()


def _write_element_variants(sha: str, img: Image.Image) -> None:
    base_dir = get_nas_elements_dir()
    for subdir, max_edge in (("display", ELEMENT_DISPLAY_MAX_EDGE), ("thumbs", ELEMENT_THUMB_MAX_EDGE)):
        vdir = base_dir / subdir
        vdir.mkdir(parents=True, exist_ok=True)
        target = _assert_within(vdir, vdir / f"{sha}.png")
        if not target.exists():
            atomic_write_bytes(target, _encode_resized_png(img, max_edge))


def get_nas_element_image_variant_path(
    image_hash: str,
    variant: ElementImageVariant = "original",
) -> Path:
    """Return path to original / display (<=1024px) / thumb (<=320px) element PNG, lazily generating variants."""
    orig = get_nas_element_image_path(image_hash)
    if variant == "original":
        return orig
    if variant not in ("display", "thumb"):
        raise ValueError("非法的图元图片规格")

    subdir = "display" if variant == "display" else "thumbs"
    max_edge = ELEMENT_DISPLAY_MAX_EDGE if variant == "display" else ELEMENT_THUMB_MAX_EDGE
    vdir = get_nas_elements_dir() / subdir
    vdir.mkdir(parents=True, exist_ok=True)
    target = _assert_within(vdir, vdir / f"{image_hash}.png")
    if target.exists():
        return target
    if not orig.exists():
        return orig
    try:
        with Image.open(orig) as img:
            img.load()
            atomic_write_bytes(target, _encode_resized_png(img, max_edge))
        return target
    except Exception:
        return orig


def save_immutable_element_image(raw_bytes: bytes) -> tuple[str, Path, int, int, int]:
    """Normalize uploaded PNG/JPG into immutable SHA-256 PNG + display/thumb variants in NAS asset pool."""
    try:
        raw_img = Image.open(io.BytesIO(raw_bytes))
        raw_format = (raw_img.format or "").upper()
        exif_orientation = raw_img.getexif().get(274, 1) if hasattr(raw_img, "getexif") else 1
        img = ImageOps.exif_transpose(raw_img)
        img.load()
    except Exception as exc:
        raise ValueError(f"无法解析图片文件，请上传合法的 PNG 或 JPG 图片: {exc}")

    width, height = img.size
    if width <= 0 or height <= 0:
        raise ValueError("图片尺寸不合法")

    resized_original = False
    if max(width, height) > ELEMENT_ORIGINAL_MAX_EDGE:
        scale = ELEMENT_ORIGINAL_MAX_EDGE / float(max(width, height))
        width = max(1, int(round(width * scale)))
        height = max(1, int(round(height * scale)))
        img = img.resize((width, height), Image.Resampling.LANCZOS)
        resized_original = True

    # Fast-path: already a clean, oriented PNG within 4096px -> keep original bytes without slow re-encode
    if raw_format == "PNG" and exif_orientation == 1 and not resized_original and img.mode in ("RGB", "RGBA"):
        png_bytes = raw_bytes
    else:
        out_buf = io.BytesIO()
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA")
        img.save(out_buf, format="PNG", compress_level=1)
        png_bytes = out_buf.getvalue()

    sha = hashlib.sha256(png_bytes).hexdigest()
    target = get_nas_element_image_path(sha)
    # Content-addressed immutable write: safe under concurrent duplicate uploads
    if not target.exists():
        atomic_write_bytes(target, png_bytes)
    _write_element_variants(sha, img)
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
    # Remove any stale standalone CSS/JS files left over from V1 four-file creation so iterative
    # revisions NEVER accidentally edit an unlinked styles.css / app.js / data.js!
    for stale_name in ("styles.css", "data.js", "app.js"):
        stale_file = workdir / stale_name
        if stale_file.exists():
            try:
                stale_file.unlink()
            except Exception:
                pass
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
    variant: ElementImageVariant = "original",
) -> Path:
    """Resolve ./assets/<hash>.png from project-private crops first, then shared elements."""
    if not _SAFE_HASH_RE.match(image_hash):
        raise ValueError("非法的图元图片 Hash")
    crop_path = get_nas_deconstruct_asset_path(user_ldap, project_id, "crops", image_hash)
    if crop_path.exists():
        return crop_path
    return get_nas_element_image_variant_path(image_hash, variant=variant)


def _annotate_layout_hierarchy(items: list[dict]) -> None:
    """Deterministically infer spatial zone and parent-child containment from bbox_rel."""
    boxes: list[tuple[int, float, float, float, float, float]] = []
    for idx, it in enumerate(items):
        b = it.get("bbox_rel")
        if not isinstance(b, dict):
            continue
        try:
            x1 = float(b["x_pct"])
            y1 = float(b["y_pct"])
            w = float(b["w_pct"])
            h = float(b["h_pct"])
        except (KeyError, TypeError, ValueError):
            continue
        if w <= 0 or h <= 0:
            continue
        boxes.append((idx, x1, y1, x1 + w, y1 + h, w * h))
        if y1 < 16.0 and h < 25.0:
            it["zone"] = "顶部栏"
        elif y1 >= 78.0:
            it["zone"] = "底部栏"
        else:
            it["zone"] = "主工作区"

    for idx_b, bx1, by1, bx2, by2, area_b in boxes:
        best_parent: tuple[float, str] | None = None
        for idx_a, ax1, ay1, ax2, ay2, area_a in boxes:
            if idx_a == idx_b or area_a <= area_b * 1.15:
                continue
            ix1 = max(ax1 - 1.0, bx1)
            iy1 = max(ay1 - 1.0, by1)
            ix2 = min(ax2 + 1.0, bx2)
            iy2 = min(ay2 + 1.0, by2)
            if ix2 <= ix1 or iy2 <= iy1:
                continue
            inter = (ix2 - ix1) * (iy2 - iy1)
            if inter / area_b >= 0.82:
                if best_parent is None or area_a < best_parent[0]:
                    best_parent = (area_a, items[idx_a]["name"])
        if best_parent:
            items[idx_b]["parent_name"] = best_parent[1]


def _extract_canvas_skeleton(ref_png_path: Path) -> dict | None:
    """Sample exact dimensions and background palette from reference design PNG via Pillow."""
    try:
        with Image.open(ref_png_path) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size

            def _sample_hex(fx: float, fy: float) -> str:
                px = max(0, min(w - 1, int(w * fx)))
                py = max(0, min(h - 1, int(h * fy)))
                r, g, b = rgb.getpixel((px, py))
                return f"#{r:02x}{g:02x}{b:02x}"

            return {
                "width": w,
                "height": h,
                "palette_samples": {
                    "top_bg": _sample_hex(0.50, 0.03),
                    "top_left_bg": _sample_hex(0.03, 0.03),
                    "mid_bg": _sample_hex(0.50, 0.50),
                    "bottom_bg": _sample_hex(0.50, 0.97),
                },
            }
    except Exception:
        return None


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
        img_hash = (item.get("image_hash") or "").strip()
        has_image = bool(img_hash) and item.get("source") != "canvas_target"
        local_rel = f".context/elements/{img_hash}.png" if has_image else None
        if has_image:
            src_png = resolve_project_asset_image_path(user_ldap, project_id, img_hash)
            dst_png = ctx_dir / f"{img_hash}.png"
            if src_png.exists():
                shutil.copy2(src_png, dst_png)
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
            "image_hash": img_hash or None,
            "local_path": local_rel,
            "local_image_path": local_rel,
            "export_asset_path": f"./assets/{img_hash}.png" if has_image else None,
        }
        manifest_items.append(entry)

    _annotate_layout_hierarchy(manifest_items)

    manifest: dict = {"run_id": run_id, "elements": manifest_items}
    if reference_image_hash and _SAFE_HASH_RE.match(reference_image_hash):
        src_ref = get_nas_deconstruct_asset_path(user_ldap, project_id, "sources", reference_image_hash)
        if src_ref.exists():
            dst_ref = ctx_dir / "reference_design.png"
            shutil.copy2(src_ref, dst_ref)
            manifest["reference_image_path"] = ".context/elements/reference_design.png"
            skeleton = _extract_canvas_skeleton(dst_ref)
            if skeleton:
                manifest["canvas_skeleton"] = skeleton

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
