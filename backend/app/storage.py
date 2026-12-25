from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Iterable, Literal, Optional

from PIL import Image, ImageOps

MAX_DESIGN_PIXELS = 64_000_000
Image.MAX_IMAGE_PIXELS = MAX_DESIGN_PIXELS

from app.config import settings

ELEMENT_ORIGINAL_MAX_EDGE = 4096
ELEMENT_DISPLAY_MAX_EDGE = 1024
ELEMENT_THUMB_MAX_EDGE = 320
DESIGN_ORIGINAL_MAX_EDGE = 4096
DESIGN_THUMB_MAX_EDGE = 320
MAX_DESIGN_UPLOAD_BYTES = 20 * 1024 * 1024
REFERENCE_AI_MAX_EDGE = 1920
ElementImageVariant = Literal["original", "display", "thumb"]
DesignImageVariant = Literal["original", "thumb"]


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
        for delay in (0.02, 0.05, 0.12, 0.25, None):
            try:
                os.replace(tmp_name, path)
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in (5, 32, 33) or delay is None:
                    raise
                time.sleep(delay)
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
def slugify_page_name(name: str, fallback: str = "page") -> str:
    """Generate a filesystem- & CSS-safe ASCII slug from a Page name."""
    raw = (name or "").strip().lower()
    ascii_part = re.sub(r"[^a-z0-9]+", "_", raw).strip("_")
    if ascii_part and len(ascii_part) >= 2:
        return ascii_part[:40]
    short_hash = hashlib.sha1((name or fallback).encode("utf-8")).hexdigest()[:6]
    base = re.sub(r"[^a-z0-9]+", "_", fallback.lower()).strip("_") or "page"
    return f"{base}_{short_hash}"[:48]


def get_project_workdir(user_ldap: str, project_id: str, page_id: Optional[str] = None) -> Path:
    u = _assert_safe_segment(user_ldap, "user_ldap")
    p = _assert_safe_segment(project_id, "project_id")
    if page_id:
        pg = _assert_safe_segment(page_id, "page_id")
        work = _assert_within(settings.work_path, settings.work_path / u / p / "pages" / pg)
    else:
        work = _assert_within(settings.work_path, settings.work_path / u / p)
    work.mkdir(parents=True, exist_ok=True)
    return work


def get_project_sessions_dir(user_ldap: str, project_id: str, page_id: Optional[str] = None) -> Path:
    d = get_project_workdir(user_ldap, project_id, page_id=page_id) / ".context" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# NAS Persistent Storage:
#   <NAS>/assets/elements/<sha256>.png
#   <NAS>/workspaces/<user_ldap>/<project_id>/versions/v{N}/index.html
# ---------------------------------------------------------------------------
def get_user_sfs_skill_path(user_ldap: str, skill_id: str) -> Path:
    owner = _assert_safe_segment(user_ldap, "user_ldap")
    skill = _assert_safe_segment(skill_id, "skill_id")
    return _assert_within(settings.nas_path, settings.nas_path / "sfs_skills" / owner / f"{skill}.md")


def get_project_sfs_dir(user_ldap: str, project_id: str, run_id: str) -> Path:
    u = _assert_safe_segment(user_ldap, "user_ldap")
    p = _assert_safe_segment(project_id, "project_id")
    r = _assert_safe_segment(run_id, "sfs_run_id")
    d = _assert_within(settings.work_path, settings.work_path / u / p / "sfs" / r)
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_nas_elements_dir() -> Path:
    d = settings.nas_path / "assets" / "elements"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_nas_element_image_path(image_hash: str) -> Path:
    if not _SAFE_HASH_RE.match(image_hash):
        raise ValueError("非法的图元图片 Hash")
    return _assert_within(get_nas_elements_dir(), get_nas_elements_dir() / f"{image_hash}.png")


def get_nas_element_svg_path(image_hash: str) -> Path:
    if not _SAFE_HASH_RE.match(image_hash):
        raise ValueError("非法的图元 SVG Hash")
    return _assert_within(get_nas_elements_dir(), get_nas_elements_dir() / f"{image_hash}.svg")


def resolve_element_asset_path_and_ext(
    image_hash: str,
    variant: ElementImageVariant = "original",
) -> tuple[Path, str]:
    """Resolve shared element asset path and extension ('png' or 'svg'), preserving PNG backward compatibility."""
    png_orig = get_nas_element_image_path(image_hash)
    if png_orig.exists():
        return get_nas_element_image_variant_path(image_hash, variant=variant), "png"
    svg_orig = get_nas_element_svg_path(image_hash)
    if svg_orig.exists():
        return svg_orig, "svg"
    return png_orig, "png"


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



def _rasterize_svg_to_png(svg_path: Path, max_edge: int) -> bytes | None:
    """Best-effort local rasterization of an SVG file to PNG bytes (cairosvg -> rsvg-convert -> svglib)."""
    # 1) cairosvg (pure Python API if installed)
    try:
        import cairosvg  # type: ignore

        raw_png = cairosvg.svg2png(url=str(svg_path), output_width=max_edge)
        if raw_png:
            with Image.open(io.BytesIO(raw_png)) as im:
                im.load()
                return _encode_resized_png(im, max_edge)
    except Exception:
        pass

    # 2) rsvg-convert CLI (librsvg2-bin on Debian/Linux)
    try:
        import shutil as _shutil
        import subprocess as _subprocess

        rsvg = _shutil.which("rsvg-convert")
        if rsvg:
            proc = _subprocess.run(
                [rsvg, "-w", str(max_edge), "-f", "png", str(svg_path)],
                capture_output=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                with Image.open(io.BytesIO(proc.stdout)) as im:
                    im.load()
                    return _encode_resized_png(im, max_edge)
    except Exception:
        pass

    # 3) svglib + reportlab.graphics.renderPM
    try:
        from reportlab.graphics import renderPM  # type: ignore
        from svglib.svglib import svg2rlg  # type: ignore

        drawing = svg2rlg(str(svg_path))
        if drawing is not None:
            raw_png = renderPM.drawToString(drawing, fmt="PNG")
            if raw_png:
                with Image.open(io.BytesIO(raw_png)) as im:
                    im.load()
                    return _encode_resized_png(im, max_edge)
    except Exception:
        pass

    return None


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
        svg_orig = get_nas_element_svg_path(image_hash)
        if svg_orig.exists():
            png_bytes = _rasterize_svg_to_png(svg_orig, max_edge)
            if png_bytes:
                atomic_write_bytes(target, png_bytes)
                return target
            return svg_orig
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


_SVG_DANGEROUS_RE = re.compile(
    r"(<script\b|javascript\s*:|\bon[a-z]+\s*=|<foreignObject\b)",
    re.IGNORECASE,
)
_SVG_ROOT_RE = re.compile(r"<svg\b([^>]*)>", re.IGNORECASE | re.DOTALL)
_SVG_VIEWBOX_RE = re.compile(
    r"""viewBox\s*=\s*["']\s*[+-]?\d*\.?\d+[\s,]+[+-]?\d*\.?\d+[\s,]+([+-]?\d*\.?\d+)[\s,]+([+-]?\d*\.?\d+)\s*["']""",
    re.IGNORECASE,
)
_SVG_WIDTH_RE = re.compile(r"""\bwidth\s*=\s*["']\s*(\d+(?:\.\d+)?)""", re.IGNORECASE)
_SVG_HEIGHT_RE = re.compile(r"""\bheight\s*=\s*["']\s*(\d+(?:\.\d+)?)""", re.IGNORECASE)


def save_immutable_element_svg(raw_bytes: bytes) -> tuple[str, Path, int, int, int]:
    """Validate and store an immutable SHA-256 .svg element asset in NAS."""
    try:
        svg_text = raw_bytes.decode("utf-8-sig").strip()
    except UnicodeDecodeError as exc:
        raise ValueError(f"SVG 文件编码非法，请提供 UTF-8 编码的 SVG: {exc}")

    root_match = _SVG_ROOT_RE.search(svg_text)
    if not root_match or "</svg>" not in svg_text.lower():
        raise ValueError("非法的 SVG 文件：缺少 <svg> 根元素或闭合标签")
    if _SVG_DANGEROUS_RE.search(svg_text):
        raise ValueError("SVG 包含不安全的脚本或事件属性（<script>/on*/javascript:），已拒绝入库")

    attrs = root_match.group(1)
    width, height = 256, 256
    wm = _SVG_WIDTH_RE.search(attrs)
    hm = _SVG_HEIGHT_RE.search(attrs)
    if wm and hm:
        width = max(1, min(4096, int(round(float(wm.group(1))))))
        height = max(1, min(4096, int(round(float(hm.group(1))))))
    else:
        vb = _SVG_VIEWBOX_RE.search(attrs)
        if vb:
            width = max(1, min(4096, int(round(float(vb.group(1))))))
            height = max(1, min(4096, int(round(float(vb.group(2))))))

    svg_bytes = svg_text.encode("utf-8")
    sha = hashlib.sha256(svg_bytes).hexdigest()
    target = get_nas_element_svg_path(sha)
    if not target.exists():
        atomic_write_bytes(target, svg_bytes)
    return sha, target, width, height, len(svg_bytes)


def get_nas_project_versions_dir(
    user_ldap: str, project_id: str, page_id: Optional[str] = None
) -> Path:
    u = _assert_safe_segment(user_ldap, "user_ldap")
    p = _assert_safe_segment(project_id, "project_id")
    if page_id:
        pg = _assert_safe_segment(page_id, "page_id")
        d = _assert_within(settings.nas_path, settings.nas_path / "workspaces" / u / p / "pages" / pg / "versions")
    else:
        d = _assert_within(settings.nas_path, settings.nas_path / "workspaces" / u / p / "versions")
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_nas_version_html_path(
    user_ldap: str, project_id: str, version_num: int, page_id: Optional[str] = None
) -> Path:
    if version_num < 1:
        raise ValueError("版本号必须 >= 1")
    vdir = get_nas_project_versions_dir(user_ldap, project_id, page_id=page_id)
    return _assert_within(vdir, vdir / f"v{version_num}" / "index.html")


def read_nas_version_html(
    user_ldap: str, project_id: str, version_num: int, page_id: Optional[str] = None
) -> str:
    path = get_nas_version_html_path(user_ldap, project_id, version_num, page_id=page_id)
    if not path.exists() and page_id:
        legacy = get_nas_version_html_path(user_ldap, project_id, version_num, page_id=None)
        if legacy.exists():
            path = legacy
    if not path.exists():
        raise FileNotFoundError(f"版本 V{version_num} 产物文件不存在")
    return path.read_text(encoding="utf-8")


def commit_html_to_nas_version(
    user_ldap: str, project_id: str, version_num: int, html_content: str, page_id: Optional[str] = None
) -> Path:
    """Atomically write validated HTML into immutable NAS version snapshot."""
    target = get_nas_version_html_path(user_ldap, project_id, version_num, page_id=page_id)
    atomic_write_text(target, html_content)
    return target


def archive_nas_version_snapshot(
    user_ldap: str, project_id: str, version_num: int, archive_key: str, page_id: Optional[str] = None
) -> Optional[Path]:
    """Keep a replaced version snapshot in the local backend workspace."""
    source_dir = get_nas_project_versions_dir(user_ldap, project_id, page_id=page_id) / f"v{version_num}"
    if not source_dir.exists():
        return None
    archive_root = get_project_workdir(user_ldap, project_id, page_id=page_id) / ".history" / archive_key
    archive_root.parent.mkdir(parents=True, exist_ok=True)
    if archive_root.exists():
        shutil.rmtree(archive_root, ignore_errors=True)
    for source_file in source_dir.rglob("*"):
        if not source_file.is_file():
            continue
        relative = source_file.relative_to(source_dir)
        target_file = archive_root / relative
        target_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_file, target_file)
    return archive_root


def get_nas_version_src_dir(
    user_ldap: str, project_id: str, version_num: int, page_id: Optional[str] = None
) -> Path:
    if version_num < 1:
        raise ValueError("版本号必须 >= 1")
    vdir = get_nas_project_versions_dir(user_ldap, project_id, page_id=page_id)
    return _assert_within(vdir, vdir / f"v{version_num}" / "src")


def has_modular_workspace_sources(workdir: Path) -> bool:
    """Detect whether workdir uses Phase 4 modular multi-screen layout (state.js / views/ / modals/)."""
    if not (workdir / "index.html").is_file():
        return False
    if (workdir / "state.js").is_file():
        return True
    for sub in ("views", "modals"):
        d = workdir / sub
        if d.is_dir() and any(p.is_file() and p.suffix.lower() in (".js", ".css") for p in d.rglob("*")):
            return True
    return False


def _clear_workdir_sources(workdir: Path) -> None:
    """Remove all generated source files/subdirs in workdir while preserving .context/ and .history/."""
    for entry in list(workdir.iterdir()):
        if entry.name in (".context", ".history"):
            continue
        try:
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink()
        except Exception:
            pass


def _copy_tree_filtered(src_root: Path, dst_root: Path) -> None:
    """Copy modular source tree while excluding .context/, __pycache__/, and hidden dotfiles."""
    dst_root.mkdir(parents=True, exist_ok=True)
    for item in src_root.iterdir():
        if item.name in (".context", "__pycache__") or item.name.startswith("."):
            continue
        target = dst_root / item.name
        if item.is_dir():
            _copy_tree_filtered(item, target)
        elif item.is_file():
            shutil.copyfile(item, target)


def commit_workspace_src_to_nas_version(
    user_ldap: str, project_id: str, version_num: int, workdir: Path, page_id: Optional[str] = None
) -> Path:
    """Atomically snapshot modular multi-screen source tree to NAS versions/v{N}/src/."""
    dst = get_nas_version_src_dir(user_ldap, project_id, version_num, page_id=page_id)
    dst.parent.mkdir(parents=True, exist_ok=True)
    staging = dst.parent / f".tmp_src_{os.getpid()}_{version_num}"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    _copy_tree_filtered(workdir, staging)
    if dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    os.replace(staging, dst)
    return dst


def _version_source_dir(
    user_ldap: str, project_id: str, version_num: int, page_id: Optional[str]
) -> Path:
    src = get_nas_version_src_dir(user_ldap, project_id, version_num, page_id=page_id)
    if page_id and not (src / "index.html").is_file() and not (src.parent / "index.html").is_file():
        return get_nas_version_src_dir(user_ldap, project_id, version_num, page_id=None)
    return src


def copy_nas_version_src(
    user_ldap: str, project_id: str, from_version: int, to_version: int, page_id: Optional[str] = None
) -> Optional[Path]:
    """Copy versions/v{from}/src/ -> versions/v{to}/src/ if modular sources exist."""
    src = _version_source_dir(user_ldap, project_id, from_version, page_id)
    if not (src.is_dir() and (src / "index.html").is_file()):
        return None
    return commit_workspace_src_to_nas_version(user_ldap, project_id, to_version, src, page_id=page_id)


def sync_baseline_to_workdir(
    user_ldap: str, project_id: str, baseline_version: int, page_id: Optional[str] = None
) -> Path:
    """
    Synchronize NAS baseline version into fixed local SSD workdir before running.
    - Multi-screen versions with `versions/v{N}/src/` restore the full modular source tree.
    - Single-page / legacy versions restore `versions/v{N}/index.html` only (Phase 3 behavior).
    """
    workdir = get_project_workdir(user_ldap, project_id, page_id=page_id)
    _clear_workdir_sources(workdir)
    if baseline_version > 0:
        nas_src = _version_source_dir(user_ldap, project_id, baseline_version, page_id)
        if nas_src.is_dir() and (nas_src / "index.html").is_file():
            _copy_tree_filtered(nas_src, workdir)
        else:
            nas_html = read_nas_version_html(user_ldap, project_id, baseline_version, page_id=page_id)
            atomic_write_text(workdir / "index.html", nas_html)
    return workdir


def restore_workdir_from_version(
    user_ldap: str, project_id: str, version_num: int, page_id: Optional[str] = None
) -> None:
    """Restore local workdir index.html back to previous good version on error/timeout/revert."""
    sync_baseline_to_workdir(user_ldap, project_id, version_num, page_id=page_id)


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


_WORK_ASSET_FILENAME_RE = re.compile(r"^[0-9a-f]{64}\.(png|svg)$")
_MAX_WORK_ASSET_SYNC_BYTES = 10 * 1024 * 1024


def sync_workdir_assets_to_project_crops(user_ldap: str, project_id: str, workdir: Path) -> int:
    """
    Copy valid newly generated/split assets from `<workdir>/assets/` back into the
    project NAS `deconstruct/crops/` directory so preflight checks, preview endpoints,
    and offline ZIP exports can resolve them seamlessly.
    """
    assets_dir = workdir / "assets"
    if assets_dir.is_symlink() or not assets_dir.is_dir():
        return 0

    crops_dir: Optional[Path] = None
    synced = 0
    for entry in assets_dir.iterdir():
        if entry.is_symlink() or not entry.is_file():
            continue
        if not _WORK_ASSET_FILENAME_RE.fullmatch(entry.name):
            continue
        try:
            src_path = _assert_within(assets_dir, entry)
            if src_path.stat().st_size > _MAX_WORK_ASSET_SYNC_BYTES:
                continue
        except (OSError, ValueError):
            continue
        if crops_dir is None:
            crops_dir = get_nas_deconstruct_dir(user_ldap, project_id, "crops")
        dst_path = _assert_within(crops_dir, crops_dir / entry.name)
        if not dst_path.exists():
            shutil.copyfile(src_path, dst_path)
            synced += 1
    return synced


def get_nas_designs_dir() -> Path:
    d = _assert_within(settings.nas_path, settings.nas_path / "assets" / "designs")
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_nas_design_image_path(image_hash: str) -> Path:
    if not _SAFE_HASH_RE.match(image_hash):
        raise ValueError("非法的共享设计稿图片 Hash")
    base = get_nas_designs_dir()
    return _assert_within(base, base / f"{image_hash}.png")


def get_nas_design_image_variant_path(
    image_hash: str, variant: DesignImageVariant = "original"
) -> Path:
    orig = get_nas_design_image_path(image_hash)
    if variant == "original" or not orig.exists():
        return orig
    vdir = get_nas_designs_dir() / "thumbs"
    vdir.mkdir(parents=True, exist_ok=True)
    target = _assert_within(vdir, vdir / f"{image_hash}.png")
    if target.exists():
        return target
    try:
        with Image.open(orig) as img:
            img.load()
            atomic_write_bytes(target, _encode_resized_png(img, DESIGN_THUMB_MAX_EDGE))
        return target
    except Exception:
        return orig


def normalize_design_png(raw_bytes: bytes, *, deconstruct: bool = False) -> tuple[bytes, Image.Image]:
    """Keep private and shared reference hashes identical while preserving crop canvas geometry."""
    if not raw_bytes:
        raise ValueError("上传的设计稿文件为空")
    if len(raw_bytes) > MAX_DESIGN_UPLOAD_BYTES:
        raise ValueError("设计稿图片体积超过 20MB 上限")
    try:
        raw_img = Image.open(io.BytesIO(raw_bytes))
        w, h = raw_img.size
        if w * h > MAX_DESIGN_PIXELS:
            raise ValueError("设计稿图片总像素不能超过 6400 万")
        if deconstruct:
            from app.deconstruct import (
                MAX_ASPECT_RATIO,
                MAX_DESIGN_EDGE,
                MAX_DESIGN_PIXELS as crop_pixels,
                _detect_magic_format,
            )

            _detect_magic_format(raw_bytes)
            if getattr(raw_img, "is_animated", False) or getattr(raw_img, "n_frames", 1) > 1:
                raise ValueError("请上传静态设计稿")
            if max(w, h) > MAX_DESIGN_EDGE or w * h > crop_pixels:
                raise ValueError("设计稿单边不能超过 8192px，总像素不能超过 2500 万")
            if max(w, h) > min(w, h) * MAX_ASPECT_RATIO:
                raise ValueError("暂不支持长宽比超过 5:1 的截图")
        raw_format = (raw_img.format or "").upper()
        if raw_format not in ("PNG", "JPEG", "JPG", "WEBP"):
            raise ValueError(f"仅支持 PNG / JPG / WebP 图片（当前为 {raw_format or '未知格式'}）")
        exif_orientation = raw_img.getexif().get(274, 1) if hasattr(raw_img, "getexif") else 1
        img = ImageOps.exif_transpose(raw_img)
        img.load()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"无法解析设计稿图片，请上传合法的 PNG / JPG / WebP: {exc}") from exc

    width, height = img.size
    if width <= 0 or height <= 0:
        raise ValueError("设计稿图片尺寸不合法")

    if deconstruct:
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), img

    resized_original = False
    if max(width, height) > DESIGN_ORIGINAL_MAX_EDGE:
        scale = DESIGN_ORIGINAL_MAX_EDGE / float(max(width, height))
        width = max(1, int(round(width * scale)))
        height = max(1, int(round(height * scale)))
        img = img.resize((width, height), Image.Resampling.LANCZOS)
        resized_original = True

    if raw_format == "PNG" and exif_orientation == 1 and not resized_original and img.mode in ("RGB", "RGBA"):
        png_bytes = raw_bytes
    else:
        out_buf = io.BytesIO()
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA")
        img.save(out_buf, format="PNG", compress_level=1)
        png_bytes = out_buf.getvalue()

    return png_bytes, img


def save_immutable_design_image(raw_bytes: bytes) -> tuple[str, Path, int, int, int]:
    png_bytes, img = normalize_design_png(raw_bytes)
    width, height = img.size
    sha = hashlib.sha256(png_bytes).hexdigest()
    target = get_nas_design_image_path(sha)
    if not target.exists():
        atomic_write_bytes(target, png_bytes)
    tdir = get_nas_designs_dir() / "thumbs"
    tdir.mkdir(parents=True, exist_ok=True)
    thumb_path = _assert_within(tdir, tdir / f"{sha}.png")
    if not thumb_path.exists():
        atomic_write_bytes(thumb_path, _encode_resized_png(img, DESIGN_THUMB_MAX_EDGE))
    return sha, target, width, height, len(png_bytes)


def resolve_reference_design_path(
    user_ldap: str,
    project_id: str,
    image_hash: str,
    variant: DesignImageVariant = "original",
    *,
    source: Optional[str] = None,
) -> Path:
    """
    Explicit sources never cross storage boundaries. Legacy callers without a source use:
      1) Project-private `workspaces/<ldap>/<project_id>/deconstruct/sources/<hash>.png`
      2) Global shared `assets/designs/<hash>.png` (or `thumbs/<hash>.png` when variant=='thumb')
    Does NOT check DB `is_deleted` so soft-deleted historical references stay immutable forever.
    NOTE: Never call this from `resolve_project_asset_image_path_and_ext` (keep reference & asset pools isolated).
    """
    h = (image_hash or "").strip().lower()
    if not _SAFE_HASH_RE.match(h):
        raise ValueError("非法的参考设计稿 Hash")
    if source == "library":
        return get_nas_design_image_variant_path(h, variant=variant)
    private_path = get_nas_deconstruct_asset_path(user_ldap, project_id, "sources", h)
    if source == "temp" or private_path.exists():
        return private_path
    return get_nas_design_image_variant_path(h, variant=variant)


def resolve_project_asset_image_path_and_ext(
    user_ldap: str,
    project_id: str,
    image_hash: str,
    variant: ElementImageVariant = "original",
) -> tuple[Path, str]:
    """Resolve project-private crop PNG first, then shared element PNG/SVG, returning (path, ext)."""
    if not _SAFE_HASH_RE.match(image_hash):
        raise ValueError("非法的图元图片 Hash")
    crop_path = get_nas_deconstruct_asset_path(user_ldap, project_id, "crops", image_hash)
    if crop_path.exists():
        return crop_path, "png"
    svg_crop_path = crop_path.with_suffix(".svg")
    if svg_crop_path.exists():
        return svg_crop_path, "svg"
    return resolve_element_asset_path_and_ext(image_hash, variant=variant)


def resolve_project_asset_image_path(
    user_ldap: str,
    project_id: str,
    image_hash: str,
    variant: ElementImageVariant = "original",
) -> Path:
    """Resolve ./assets/<hash>.(png|svg) from project-private crops first, then shared elements."""
    path, _ = resolve_project_asset_image_path_and_ext(user_ldap, project_id, image_hash, variant=variant)
    return path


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


def _fit_single_reference(src: Path, dst: Path, width: int, height: int, items: list[dict]) -> dict:
    """Project source-space placements once. Keep NAS pixels and retry snapshots untouched."""
    with Image.open(src) as image:
        sw, sh = image.size
        scale = min(width / sw, height / sh)
        cw, ch = max(1, round(sw * scale)), max(1, round(sh * scale))
        left, top = (width - cw) // 2, (height - ch) // 2
        if (sw, sh) == (width, height):
            shutil.copyfile(src, dst)
        else:
            canvas = Image.new("RGB", (width, height), "black")
            content = image.convert("RGBA").resize((cw, ch), Image.Resampling.LANCZOS)
            canvas.paste(content, (left, top), content)
            canvas.save(dst, format="PNG", compress_level=4)
    if (cw, ch) != (width, height):
        for item in items:
            rect = item.get("bbox_rel")
            if not isinstance(rect, dict):
                continue
            item["source_bbox_rel"] = rect
            item["bbox_rel"] = {
                **rect,
                "x_pct": (100 * left + cw * float(rect["x_pct"])) / width,
                "y_pct": (100 * top + ch * float(rect["y_pct"])) / height,
                "w_pct": cw * float(rect["w_pct"]) / width,
                "h_pct": ch * float(rect["h_pct"]) / height,
            }
    return dict(source=[sw, sh], scale=scale, content_box=[left, top, left+cw, top+ch])


def _write_ai_reference_copy(src_png: Path, dst_png: Path, max_edge: int = REFERENCE_AI_MAX_EDGE) -> tuple[int, int, int, int]:
    """Copy reference PNG for AI reading, downscaling to <= max_edge if larger while preserving NAS 4K original."""
    with Image.open(src_png) as im:
        im.load()
        orig_w, orig_h = im.size
        if max(orig_w, orig_h) <= max_edge:
            shutil.copyfile(src_png, dst_png)
            return orig_w, orig_h, orig_w, orig_h
        scale = max_edge / float(max(orig_w, orig_h))
        ai_w = max(1, int(round(orig_w * scale)))
        ai_h = max(1, int(round(orig_h * scale)))
        work = im if im.mode in ("RGB", "RGBA") else im.convert("RGBA")
        resized = work.resize((ai_w, ai_h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        resized.save(buf, format="PNG", compress_level=4)
        atomic_write_bytes(dst_png, buf.getvalue())
        return orig_w, orig_h, ai_w, ai_h


_ASSET_HASH_SCAN_RE = re.compile(r"(?:\./|/)assets/([a-f0-9]{64})\.(?:png|svg)", re.IGNORECASE)


def scan_asset_hashes_in_dir(root_dir: Path) -> list[str]:
    """Scan all .html/.css/.js files under root_dir for ./assets/<sha256>.(png|svg) references."""
    found: list[str] = []
    seen: set[str] = set()
    for f in sorted(root_dir.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in (".html", ".htm", ".css", ".js"):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for m in _ASSET_HASH_SCAN_RE.finditer(text):
            h = m.group(1).lower()
            if h not in seen:
                seen.add(h)
                found.append(h)
    return found


_SINGLE_PAGE_RUNTIME = re.compile(
    r'''<script\s+data-pf-runtime\s*=\s*(?:"1"|'1'|1)\s*>.*?</script\s*>''',
    re.IGNORECASE | re.DOTALL,
)


def clean_flow_entry(directory: Path) -> None:
    entry = directory / "index.html"
    if not entry.is_file():
        return
    html = entry.read_text(encoding="utf-8")
    cleaned, count = _SINGLE_PAGE_RUNTIME.subn("", html)
    if count:
        atomic_write_text(entry, cleaned)


def _snapshot_files(root: Path):
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("装配源文件不允许使用链接")
        if path.is_file():
            yield relative.as_posix(), path


def _digest_files(files: Iterable[tuple[str, Path]]) -> str:
    digest = hashlib.sha256()
    for name, path in sorted(files):
        digest.update(name.encode("utf-8") + b"\0")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def compute_dir_content_digest(root_dir: Path) -> str:
    return _digest_files(_snapshot_files(root_dir))


def _assembly_sources(user: str, project: str, page: str, version: int):
    src = get_nas_version_src_dir(user, project, version, page)
    if (src / "index.html").is_file():
        kind, files = "modular_src", dict(_snapshot_files(src))
    else:
        kind, files = "single_html", {"index.html": src.parent / "index.html"}
    overrides = src.parent / "visual_overrides.js"
    if overrides.is_file():
        files.setdefault(overrides.name, overrides)
    for path in files.values():
        _assert_within(src.parent, path)
    return kind, files


def _assembly_root(user: str, project: str) -> Path:
    base = get_nas_project_versions_dir(user, project).parent
    return _assert_within(base, base / "assembly_snapshots")


def _snapshot_segment(value: str) -> str:
    if value.startswith(".") or value.endswith("."):
        raise ValueError("非法快照路径")
    return _assert_safe_segment(value, "assembly")


def freeze_assembly_source_snapshots(
    user_ldap: str, project_id: str, session_id: str, source_pages: list[dict],
) -> tuple[list[dict], str]:
    """The caller supplies version_id and referenced_hashes from ProjectVersion."""
    root = _assembly_root(user_ldap, project_id)
    session = _assert_within(root, root / _snapshot_segment(session_id))
    session.mkdir(parents=True, exist_ok=True)
    snapshots = []
    slugs = set()
    for idx, source in enumerate(source_pages, 1):
        instance = _snapshot_segment(source.get("source_instance_id") or uuid.uuid4().hex)
        name = source.get("name") or f"页面 {idx}"
        base = _snapshot_segment(source.get("slug") or slugify_page_name(name))
        slug = base
        suffix = 2
        while slug.lower() in slugs:
            slug = f"{base}_{suffix}"
            suffix += 1
        slugs.add(slug.lower())
        version = int(source["version_num"])
        kind, files = _assembly_sources(user_ldap, project_id, source["page_id"], version)
        target = session / instance
        with tempfile.TemporaryDirectory(dir=session, prefix=".freeze-") as temp:
            stage = Path(temp)
            for relative, path in files.items():
                dest = stage / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
            refs = source.get("referenced_hashes") or []
            if isinstance(refs, str):
                refs = json.loads(refs)
            hashes = sorted(set(refs).union(scan_asset_hashes_in_dir(stage)))
            for h in hashes:
                if not resolve_project_asset_image_path(user_ldap, project_id, h).is_file():
                    raise FileNotFoundError(f"装配源页面缺少资产 {h}")
            digest = compute_dir_content_digest(stage)
            if target.exists():
                raise FileExistsError(target)
            stage.rename(target)
        snapshots.append({
            "source_instance_id": instance, "page_id": source["page_id"], "name": name,
            "slug": slug, "version_num": version, "version_id": source.get("version_id"),
            "source_kind": kind, "snapshot_dir": str(target),
            "content_digest": digest, "asset_hashes": hashes,
        })
    context = [{k: v for k, v in sp.items() if k != "snapshot_dir"} for sp in snapshots]
    encoded = json.dumps(context, sort_keys=True, separators=(",", ":")).encode()
    return snapshots, hashlib.sha256(encoded).hexdigest()


def check_source_snapshot_drift(
    user_ldap: str, project_id: str, snapshot: dict, current_version_num: int,
    current_version_id: Optional[str],
) -> bool:
    if not current_version_id or current_version_num != snapshot["version_num"]:
        return True
    if snapshot.get("version_id") and current_version_id != snapshot["version_id"]:
        return True
    try:
        kind, files = _assembly_sources(user_ldap, project_id, snapshot["page_id"], current_version_num)
        return kind != snapshot["source_kind"] or _digest_files(files.items()) != snapshot["content_digest"]
    except FileNotFoundError:
        return True


def _write_source_assets(work: Path, dest: Path, slug: str) -> dict[str, str]:
    from .assembly_scoper import build_source_template_js, extract_source_page_assets

    css, body = extract_source_page_assets(dest, slug)
    stylesheet = f"styles_{slug}.css"
    template = f"views/{slug}_source.js"
    atomic_write_text(dest / "scoped.css", css)
    atomic_write_text(dest / "body.html", body)
    atomic_write_text(_assert_within(work, work / stylesheet), css)
    atomic_write_text(_assert_within(work, work / template), build_source_template_js(slug, body))
    return {"scoped_css_file": stylesheet, "source_template_js": template}


def mount_frozen_snapshots_to_workdir(
    user_ldap: str, project_id: str, target_page_id: str, snapshots: list[dict],
) -> tuple[list[dict], list[str]]:
    root = _assembly_root(user_ldap, project_id)
    work = get_project_workdir(user_ldap, project_id, target_page_id)
    clean_flow_entry(work)
    folder = work / ".context" / "source_pages"
    _assert_within(work, folder)
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    mounted, inherited = [], []
    for snapshot in snapshots:
        src = _assert_within(root, Path(snapshot["snapshot_dir"]))
        if len(src.relative_to(root).parts) != 2 or src.name != snapshot["source_instance_id"]:
            raise ValueError("快照实例路径不匹配")
        dest = folder / _snapshot_segment(snapshot["slug"])
        dest.mkdir()
        for relative, path in _snapshot_files(src):
            (dest / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest / relative)
        if compute_dir_content_digest(dest) != snapshot["content_digest"]:
            raise ValueError("装配快照内容指纹不匹配")
        clean_flow_entry(dest)
        entry = {k: v for k, v in snapshot.items() if k != "snapshot_dir"}
        entry["root_path"] = dest.relative_to(work).as_posix()
        entry["files"] = sorted(p.relative_to(work).as_posix() for _, p in _snapshot_files(dest))
        entry.update(_write_source_assets(work, dest, entry["slug"]))
        mounted.append(entry)
        inherited.extend(snapshot["asset_hashes"])
    return mounted, list(dict.fromkeys(inherited))


def prepare_flow_source_snapshot(
    user_ldap: str,
    project_id: str,
    flow_page_id: str,
    source_pages: list[dict],
) -> tuple[list[dict], list[str]]:
    """
    Mount selected screen pages into <flow_workdir>/.context/source_pages/<slug>/
    (preferring modular `src/` if available, falling back to single-file `index.html`),
    and automatically scan all referenced `./assets/<sha256>.(png|svg)` hashes for silent inheritance.
    """
    workdir = get_project_workdir(user_ldap, project_id, page_id=flow_page_id)
    clean_flow_entry(workdir)
    src_pages_root = workdir / ".context" / "source_pages"
    if src_pages_root.exists():
        shutil.rmtree(src_pages_root)
    src_pages_root.mkdir(parents=True, exist_ok=True)

    mounted: list[dict] = []
    inherited_hashes: list[str] = []
    seen_hashes: set[str] = set()
    used_slugs: set[str] = set()

    for idx, sp in enumerate(source_pages, start=1):
        sp_id = sp["page_id"]
        sp_name = sp.get("name") or f"页面 {idx}"
        sp_ver = int(sp.get("version_num") or 0)
        if sp_ver < 1:
            continue
        base_slug = sp.get("slug") or slugify_page_name(sp_name, fallback=f"page_{idx}")
        slug = base_slug
        suffix = 2
        while slug in used_slugs:
            slug = f"{base_slug}_{suffix}"
            suffix += 1
        used_slugs.add(slug)

        target_dir = src_pages_root / _snapshot_segment(slug)
        target_dir.mkdir(parents=True, exist_ok=True)

        nas_src = _version_source_dir(user_ldap, project_id, sp_ver, sp_id)

        if nas_src.is_dir() and (nas_src / "index.html").is_file():
            _copy_tree_filtered(nas_src, target_dir)
            source_kind = "modular_src"
        else:
            html_content = read_nas_version_html(user_ldap, project_id, sp_ver, page_id=sp_id)
            atomic_write_text(target_dir / "index.html", html_content)
            source_kind = "single_html"

        clean_flow_entry(target_dir)
        rel_files = sorted(
            f".context/source_pages/{slug}/{p.relative_to(target_dir).as_posix()}"
            for p in target_dir.rglob("*")
            if p.is_file()
        )
        page_hashes = scan_asset_hashes_in_dir(target_dir)
        for h in page_hashes:
            if h not in seen_hashes:
                seen_hashes.add(h)
                inherited_hashes.append(h)

        mounted.append(
            {
                "page_id": sp_id,
                "name": sp_name,
                "slug": slug,
                "version_num": sp_ver,
                "source_kind": source_kind,
                "root_path": f".context/source_pages/{slug}",
                "files": rel_files,
                "asset_hashes": page_hashes,
                **_write_source_assets(workdir, target_dir, slug),
            }
        )

    return mounted, inherited_hashes


def clear_workdir_mastergo_context(workdir: Path) -> None:
    """Always wipe `<workdir>/.context/mastergo/` without touching `.context/elements/`."""
    mg_ctx = workdir / ".context" / "mastergo"
    if mg_ctx.exists():
        shutil.rmtree(mg_ctx, ignore_errors=True)


def prepare_run_element_snapshot(
    user_ldap: str,
    project_id: str,
    run_id: str,
    elements: Iterable[dict],
    reference_image_hash: Optional[str] = None,
    reference_images: Optional[list[dict]] = None,
    page_id: Optional[str] = None,
    source_pages: Optional[list[dict]] = None,
    inherited_asset_hashes: Optional[list[str]] = None,
    mastergo_bundle_id: Optional[str] = None,
    viewport_w: int = 1920,
    viewport_h: int = 1200,
    incremental: bool = False,
) -> tuple[Path, dict]:
    """
    Snapshot selected elements (shared PNG/SVG or project-private crops) and reference designs into:
      <workdir>/.context/elements/manifest.json
      <workdir>/.context/elements/<hash>.<png|svg>
      <workdir>/.context/elements/ref_01.png, ref_02.png, ...
    Isolated from subsequent edits or soft-deletes in the shared library.
    Always clears `<workdir>/.context/mastergo/` first; mounts MasterGo IR ONLY when `mastergo_bundle_id` is explicitly passed.
    """
    workdir = get_project_workdir(user_ldap, project_id, page_id=page_id)
    clear_workdir_mastergo_context(workdir)

    if mastergo_bundle_id:
        u = _assert_safe_segment(user_ldap, "user_ldap")
        p = _assert_safe_segment(project_id, "project_id")
        bid = _assert_safe_segment(mastergo_bundle_id, "mastergo_bundle_id")
        src_bundle = _assert_within(
            settings.nas_path,
            settings.nas_path / "workspaces" / u / p / "deconstruct" / "mastergo" / bid,
        )
        if not src_bundle.exists() or not (src_bundle / "index.json").exists():
            raise FileNotFoundError(f"MasterGo 离线设计快照目录不存在或已失效：{bid}")
        dst_mg = workdir / ".context" / "mastergo"
        shutil.copytree(src_bundle, dst_mg)
        # Materialize localized ./assets/<hash>.(png|svg) into <workdir>/assets/ so CLI agents can inspect directly
        try:
            mg_index = json.loads((dst_mg / "index.json").read_text(encoding="utf-8"))
            loc_assets = mg_index.get("localized_assets") if isinstance(mg_index, dict) else []
            if isinstance(loc_assets, list) and loc_assets:
                crops_dir = get_nas_deconstruct_dir(user_ldap, project_id, "crops")
                dst_assets_dir = workdir / "assets"
                dst_assets_dir.mkdir(parents=True, exist_ok=True)
                asset_re = re.compile(r"^\./assets/([a-f0-9]{64})\.(png|svg)$", re.IGNORECASE)
                for entry in loc_assets:
                    if not isinstance(entry, dict):
                        continue
                    m = asset_re.match(str(entry.get("path") or "").strip())
                    if not m:
                        continue
                    ahash, aext = m.group(1).lower(), m.group(2).lower()
                    src_f = _assert_within(crops_dir, crops_dir / f"{ahash}.{aext}")
                    dst_f = _assert_within(dst_assets_dir, dst_assets_dir / f"{ahash}.{aext}")
                    if src_f.exists() and not dst_f.exists():
                        shutil.copyfile(src_f, dst_f)
        except Exception:
            pass

    ctx_dir = workdir / ".context" / "elements"
    if ctx_dir.exists():
        shutil.rmtree(ctx_dir, ignore_errors=True)
    ctx_dir.mkdir(parents=True, exist_ok=True)

    manifest_items = []
    for item in elements:
        img_hash = (item.get("image_hash") or "").strip()
        has_image = bool(img_hash) and item.get("source") != "canvas_target"
        file_ext = "png"
        if has_image:
            src_asset, file_ext = resolve_project_asset_image_path_and_ext(user_ldap, project_id, img_hash)
            dst_asset = ctx_dir / f"{img_hash}.{file_ext}"
            if src_asset.exists() and not dst_asset.exists():
                shutil.copyfile(src_asset, dst_asset)
        local_rel = f".context/elements/{img_hash}.{file_ext}" if has_image else None
        entry = {
            "element_id": item["element_id"],
            "instance_id": item.get("instance_id"),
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
            "element_kind": (
                "texture"
                if str(item.get("element_kind") or "").lower() == "texture"
                else ("control" if str(item.get("element_kind") or "").lower() == "control" else None)
            ),
            "image_hash": img_hash or None,
            "file_ext": file_ext if has_image else None,
            "local_path": local_rel,
            "local_image_path": local_rel,
            "export_asset_path": f"./assets/{img_hash}.{file_ext}" if has_image else None,
        }
        manifest_items.append(entry)


    manifest: dict = {"run_id": run_id, "elements": manifest_items}

    # Merge reference_images list with legacy single reference_image_hash (strictly preserving order, deduped)
    merged_refs: list[dict] = []
    seen_hashes: set[str] = set()
    for ref in (reference_images or []):
        h = (ref.get("image_hash") or "").strip().lower()
        if h and _SAFE_HASH_RE.match(h) and h not in seen_hashes:
            seen_hashes.add(h)
            merged_refs.append({"image_hash": h, "name": (ref.get("name") or "").strip(), "source": ref.get("source")})
    if reference_image_hash:
        h = reference_image_hash.strip().lower()
        if _SAFE_HASH_RE.match(h) and h not in seen_hashes:
            seen_hashes.add(h)
            merged_refs.append({"image_hash": h, "name": "设计稿原图"})

    mounted_refs: list[dict] = []
    for idx, ref in enumerate(merged_refs, start=1):
        h = ref["image_hash"]
        src_ref = resolve_reference_design_path(user_ldap, project_id, h, source=ref.get("source"))
        if not src_ref.exists():
            continue
        rel_name = "reference_design.png" if idx == 1 else f"ref_{idx:02d}.png"
        dst_ref = ctx_dir / rel_name
        if not incremental and not mastergo_bundle_id and len(merged_refs) == 1 and (viewport_w, viewport_h) == (1920, 1200):
            fit = _fit_single_reference(src_ref, dst_ref, viewport_w, viewport_h, manifest_items)
            manifest["canvas_fit"] = fit
            orig_w, orig_h = fit["source"]
            ai_w, ai_h = viewport_w, viewport_h
            src_ref = dst_ref
        else:
            ai_max_edge = 1280 if (incremental and len(merged_refs) > 1) else REFERENCE_AI_MAX_EDGE
            orig_w, orig_h, ai_w, ai_h = _write_ai_reference_copy(src_ref, dst_ref, max_edge=ai_max_edge)
        mounted_refs.append(
            {
                "index": idx,
                "name": ref["name"] or f"设计稿 {idx}",
                "image_hash": h,
                "path": f".context/elements/{rel_name}",
                "orig_width": orig_w,
                "orig_height": orig_h,
                "ai_width": ai_w,
                "ai_height": ai_h,
            }
        )
        if idx == 1:
            manifest["reference_image_path"] = f".context/elements/{rel_name}"
            if incremental:
                continue
            skeleton = _extract_canvas_skeleton(src_ref)
            if skeleton:
                manifest["canvas_skeleton"] = skeleton
            if mastergo_bundle_id:
                continue
            try:
                from app.visual_rsi import extract_rich_design_spec, render_coordinate_ruler_image

                dspec = extract_rich_design_spec(
                    src_ref,
                    viewport_w=viewport_w,
                    viewport_h=viewport_h,
                    elements=manifest_items,
                )
                if dspec:
                    manifest["design_spec"] = dspec
                ruler_dst = ctx_dir / "reference_ruler.png"
                if render_coordinate_ruler_image(src_ref, ruler_dst, viewport_w=viewport_w, viewport_h=viewport_h):
                    manifest["reference_ruler_path"] = ".context/elements/reference_ruler.png"
            except Exception:
                pass

    _annotate_layout_hierarchy(manifest_items)
    if mounted_refs:
        manifest["reference_images"] = mounted_refs

    if source_pages:
        manifest["source_pages"] = source_pages

    if inherited_asset_hashes:
        already_mounted = {str(it.get("image_hash") or "").lower() for it in manifest_items if it.get("image_hash")}
        inherited_entries: list[dict] = []
        for h in inherited_asset_hashes:
            hl = (h or "").strip().lower()
            if not hl or not _SAFE_HASH_RE.match(hl) or hl in already_mounted:
                continue
            src_asset, file_ext = resolve_project_asset_image_path_and_ext(user_ldap, project_id, hl)
            if not src_asset.exists():
                continue
            dst_asset = ctx_dir / f"{hl}.{file_ext}"
            shutil.copyfile(src_asset, dst_asset)
            already_mounted.add(hl)
            inherited_entries.append(
                {
                    "image_hash": hl,
                    "file_ext": file_ext,
                    "local_path": f".context/elements/{hl}.{file_ext}",
                    "export_asset_path": f"./assets/{hl}.{file_ext}",
                }
            )
        if inherited_entries:
            manifest["inherited_assets"] = inherited_entries

    manifest_path = ctx_dir / "manifest.json"
    atomic_write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest_path, manifest


def delete_page_storage(user_ldap: str, project_id: str, page_id: str) -> None:
    """Clean up local SSD workdir and NAS versions for a deleted single Page without touching other pages."""
    u = _assert_safe_segment(user_ldap, "user_ldap")
    p = _assert_safe_segment(project_id, "project_id")
    pg = _assert_safe_segment(page_id, "page_id")
    work = _assert_within(settings.work_path, settings.work_path / u / p / "pages" / pg)
    nas = _assert_within(settings.nas_path, settings.nas_path / "workspaces" / u / p / "pages" / pg)
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    if nas.exists():
        shutil.rmtree(nas, ignore_errors=True)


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
