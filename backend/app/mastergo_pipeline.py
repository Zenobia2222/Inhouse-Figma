from __future__ import annotations

import asyncio
import hashlib
import io
import ipaddress
import json
import logging
import re
import shutil
import socket
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image
from sqlalchemy import select, update

from app.config import settings
from app.database import async_session_factory
from app.mastergo_mcp import (
    MasterGoError,
    MasterGoMCPClient,
    MasterGoMCPError,
    get_mastergo_import_semaphore,
)
from app.models import MasterGoBundle, utcnow
from app.schemas import MasterGoBundleOut
from app.storage import (
    _assert_safe_segment,
    _assert_within,
    atomic_write_bytes,
    atomic_write_text,
    get_nas_deconstruct_asset_path,
    get_nas_deconstruct_dir,
)

logger = logging.getLogger(__name__)

ALLOWED_BITMAP_HOST = "image-resource.mastergo.com"
MAX_BITMAP_BYTES = 20 * 1024 * 1024
MAX_MASTERGO_SECTIONS = 80
JOB_HARD_TIMEOUT_SECONDS = 480.0

_NOISE_KEYS = frozenset(
    {
        "fetchProgress",
        "componentDocumentLinks",
        "rules",
        "nextAction",
        "svgKey",
        "svgShortKey",
    }
)

_SAFE_OFFLINE_FONTS = frozenset(
    {
        "sans-serif",
        "serif",
        "monospace",
        "system-ui",
        "-apple-system",
        "blinkmacsystemfont",
        "segoe ui",
        "arial",
        "helvetica",
        "helvetica neue",
        "roboto",
        "pingfang sc",
        "microsoft yahei",
        "微软雅黑",
        "simhei",
        "simsun",
        "heiti sc",
        "noto sans cjk sc",
        "source han sans cn",
        "tahoma",
        "verdana",
        "georgia",
        "times new roman",
        "courier new",
        "consolas",
    }
)

_HTTP_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_EXTERNAL_URL_IN_CSS_RE = re.compile(r"url\(\s*['\"]?\s*(?:https?:|//|javascript:|data:text/html)", re.IGNORECASE)
_EXTERNAL_HREF_RE = re.compile(r"^\s*(?:https?:|//|javascript:|vbscript:|data:text/html)", re.IGNORECASE)
_DTD_ENTITY_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


class MasterGoPipelineError(MasterGoError):
    pass


def get_nas_mastergo_root(user_ldap: str, project_id: str) -> Path:
    u = _assert_safe_segment(user_ldap, "user_ldap")
    p = _assert_safe_segment(project_id, "project_id")
    d = _assert_within(
        settings.nas_path,
        settings.nas_path / "workspaces" / u / p / "deconstruct" / "mastergo",
    )
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_nas_mastergo_bundle_dir(user_ldap: str, project_id: str, bundle_id: str) -> Path:
    root = get_nas_mastergo_root(user_ldap, project_id)
    bid = _assert_safe_segment(bundle_id, "bundle_id")
    return _assert_within(root, root / bid)


def cleanup_mastergo_bundle_dir(user_ldap: str, project_id: str, bundle_id: str) -> bool:
    """
    Delete ONLY `deconstruct/mastergo/<bundle_id>/`.
    NEVER touches `deconstruct/crops/` or `deconstruct/sources/`.
    """
    try:
        bundle_dir = get_nas_mastergo_bundle_dir(user_ldap, project_id, bundle_id)
    except Exception:
        return False
    if bundle_dir.exists() and bundle_dir.is_dir():
        shutil.rmtree(bundle_dir, ignore_errors=True)
        return True
    return False


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1].lower()
    return tag.lower()


def _local_attr(name: str) -> str:
    if "}" in name:
        return name.rsplit("}", 1)[-1].lower()
    return name.lower()


def sanitize_svg_bytes(raw_svg: str | bytes) -> tuple[bytes, str]:
    """
    Parse and sanitize SVG XML:
    - Rejects DOCTYPE/ENTITY (XXE guard) and malformed XML.
    - Strips <script> and <foreignObject> elements.
    - Strips all on* event attributes.
    - Strips external http(s)://, //, javascript:, vbscript:, data:text/html links while preserving
      local `#...` and `url(#...)` anchors.
    - Computes SHA256 on final sanitized UTF-8 bytes.
    """
    text = raw_svg.decode("utf-8", errors="strict") if isinstance(raw_svg, bytes) else str(raw_svg or "")
    text = text.strip()
    if not text:
        raise MasterGoPipelineError("MASTERGO_SVG_INVALID", "提取到的 SVG 内容为空。")
    if _DTD_ENTITY_RE.search(text):
        raise MasterGoPipelineError("MASTERGO_SVG_INVALID", "SVG 包含被禁止的 DOCTYPE/ENTITY 声明，已拦截。")

    try:
        ET.register_namespace("", "http://www.w3.org/2000/svg")
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise MasterGoPipelineError("MASTERGO_SVG_INVALID", f"SVG XML 解析失败：{exc}") from exc

    if _local_tag(root.tag) != "svg":
        raise MasterGoPipelineError("MASTERGO_SVG_INVALID", "SVG 根节点不是 <svg>。")

    def _clean_elem(elem: ET.Element) -> None:
        # Remove disallowed children first
        for child in list(elem):
            ctag = _local_tag(child.tag)
            if ctag in ("script", "foreignobject"):
                elem.remove(child)
            else:
                _clean_elem(child)

        # Clean attributes
        for attr_name in list(elem.attrib.keys()):
            lname = _local_attr(attr_name)
            val = elem.attrib.get(attr_name, "")
            if lname.startswith("on"):
                del elem.attrib[attr_name]
                continue
            if lname in ("href", "src"):
                if _EXTERNAL_HREF_RE.match(val):
                    del elem.attrib[attr_name]
                    continue
            if _EXTERNAL_URL_IN_CSS_RE.search(val):
                cleaned_val = re.sub(
                    r"url\(\s*['\"]?\s*(?:https?:|//|javascript:|data:text/html)[^)]*\)",
                    "none",
                    val,
                    flags=re.IGNORECASE,
                )
                elem.attrib[attr_name] = cleaned_val

    _clean_elem(root)
    sanitized_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=False)
    sha = hashlib.sha256(sanitized_bytes).hexdigest()
    return sanitized_bytes, sha


def _assert_safe_bitmap_url(url: str) -> None:
    parsed = urlparse((url or "").strip())
    if parsed.scheme.lower() != "https":
        raise MasterGoPipelineError("MASTERGO_BITMAP_BLOCKED", f"拒绝非 HTTPS 位图地址：{url[:80]}")
    if "@" in (parsed.netloc or "") or parsed.username is not None or parsed.password is not None:
        raise MasterGoPipelineError("MASTERGO_BITMAP_BLOCKED", "位图 URL 包含非法用户信息。")
    host = (parsed.hostname or "").lower()
    if host != ALLOWED_BITMAP_HOST:
        raise MasterGoPipelineError(
            "MASTERGO_BITMAP_BLOCKED",
            f"位图域名 {host} 不在白名单（仅允许 {ALLOWED_BITMAP_HOST}）。",
        )
    if parsed.port not in (None, 443):
        raise MasterGoPipelineError("MASTERGO_BITMAP_BLOCKED", "位图 URL 端口非法。")

    # Reject DNS resolution to private/loopback/link-local/reserved IPs
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        for info in infos:
            ip_str = info[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_reserved
                or ip_obj.is_multicast
            ):
                raise MasterGoPipelineError("MASTERGO_BITMAP_SSRF", "位图域名解析到内网/保留 IP，已拦截。")
    except MasterGoPipelineError:
        raise
    except socket.gaierror:
        # Let httpx surface network error cleanly (or unit tests with mocked transport)
        pass


async def download_mastergo_bitmap(
    url: str,
    http_client: Optional[httpx.AsyncClient] = None,
) -> tuple[bytes, str]:
    """
    Download a bitmap from strict whitelist `image-resource.mastergo.com`,
    validating redirects against SSRF, enforcing 20MB cap, retrying once,
    and normalizing via PIL to PNG bytes (SHA256 computed on final PNG bytes).
    """
    _assert_safe_bitmap_url(url)
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=httpx.Timeout(30.0, connect=10.0),
        follow_redirects=False,
    )
    try:
        last_exc: Optional[Exception] = None
        for attempt in range(2):
            try:
                cur_url = url
                for _hop in range(4):
                    _assert_safe_bitmap_url(cur_url)
                    resp = await client.get(cur_url)
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location")
                        if not loc:
                            raise MasterGoPipelineError("MASTERGO_BITMAP_DOWNLOAD", "位图重定向缺少 Location 头。")
                        cur_url = urljoin(cur_url, loc)
                        continue
                    if resp.status_code != 200:
                        raise MasterGoPipelineError(
                            "MASTERGO_BITMAP_DOWNLOAD",
                            f"位图下载失败（HTTP {resp.status_code}）。",
                        )
                    raw = resp.content
                    if not raw or len(raw) > MAX_BITMAP_BYTES:
                        raise MasterGoPipelineError(
                            "MASTERGO_BITMAP_SIZE",
                            "位图为空或超过 20MB 上限。",
                        )
                    try:
                        with Image.open(io.BytesIO(raw)) as img:
                            img.load()
                            if img.mode not in ("RGB", "RGBA"):
                                img = img.convert("RGBA")
                            out_buf = io.BytesIO()
                            img.save(out_buf, format="PNG", optimize=True)
                            png_bytes = out_buf.getvalue()
                    except Exception as exc:
                        raise MasterGoPipelineError(
                            "MASTERGO_BITMAP_DECODE",
                            f"位图解码失败：{exc}",
                        ) from exc
                    sha = hashlib.sha256(png_bytes).hexdigest()
                    return png_bytes, sha
                raise MasterGoPipelineError("MASTERGO_BITMAP_REDIRECT", "位图重定向次数过多。")
            except MasterGoPipelineError:
                raise
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    await asyncio.sleep(1.0)
                    continue
                raise MasterGoPipelineError(
                    "MASTERGO_BITMAP_DOWNLOAD",
                    f"位图下载失败：{last_exc}",
                ) from exc
        raise MasterGoPipelineError("MASTERGO_BITMAP_DOWNLOAD", f"位图下载失败：{last_exc}")
    finally:
        if owns_client:
            await client.aclose()


_TEXT_SKIP_KEYS = frozenset({"characters", "text", "content", "rowTexts", "description", "placeholder"})
_IMAGE_FILL_KEYS = frozenset({"imageUrl", "imgUrl", "backgroundImage", "image"})


def _collect_bitmap_urls(obj: Any, out: list[str], parent_key: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in _NOISE_KEYS or k in _TEXT_SKIP_KEYS:
                continue
            _collect_bitmap_urls(v, out, parent_key=k)
    elif isinstance(obj, list):
        for item in obj:
            _collect_bitmap_urls(item, out, parent_key=parent_key)
    elif isinstance(obj, str):
        s = obj.strip()
        if not _HTTP_URL_RE.match(s) or s in out:
            return
        host = (urlparse(s).hostname or "").lower()
        if host == ALLOWED_BITMAP_HOST or parent_key in _IMAGE_FILL_KEYS:
            out.append(s)


def _extract_fonts_and_texts(
    obj: Any,
    fonts: set[str],
    required_texts: list[str],
    seen_texts: set[str],
) -> None:
    if isinstance(obj, dict):
        if obj.get("visible") is False:
            return
        # Font family extraction
        for fk in ("fontFamily", "font_family"):
            fv = obj.get(fk)
            if isinstance(fv, str) and fv.strip():
                fonts.add(fv.strip())
        font_obj = obj.get("font")
        if isinstance(font_obj, dict):
            fam = font_obj.get("family") or font_obj.get("fontFamily")
            if isinstance(fam, str) and fam.strip():
                fonts.add(fam.strip())
        styles_obj = obj.get("styles")
        if isinstance(styles_obj, dict):
            for sk, sv in styles_obj.items():
                if not str(sk).startswith("font_") or not isinstance(sv, dict):
                    continue
                val_obj = sv.get("value")
                if isinstance(val_obj, dict):
                    fam = val_obj.get("family") or val_obj.get("fontFamily")
                    if isinstance(fam, str) and fam.strip():
                        fonts.add(fam.strip())
                else:
                    fam = sv.get("family") or sv.get("fontFamily")
                    if isinstance(fam, str) and fam.strip():
                        fonts.add(fam.strip())

        # Text extraction (TEXT nodes + rowTexts)
        ntype = str(obj.get("type") or "").upper()
        if ntype == "TEXT":
            for tk in ("characters", "text", "content"):
                tv = obj.get(tk)
                if isinstance(tv, str):
                    cleaned = " ".join(tv.split()).strip()
                    if cleaned and len(cleaned) >= 2 and cleaned not in seen_texts:
                        seen_texts.add(cleaned)
                        required_texts.append(cleaned[:120])
                    break
        row_texts = obj.get("rowTexts")
        if isinstance(row_texts, list):
            for rt in row_texts:
                if isinstance(rt, str):
                    cleaned = " ".join(rt.split()).strip()
                    if cleaned and len(cleaned) >= 2 and cleaned not in seen_texts:
                        seen_texts.add(cleaned)
                        required_texts.append(cleaned[:120])
                elif isinstance(rt, list):
                    for sub in rt:
                        if isinstance(sub, str):
                            cleaned = " ".join(sub.split()).strip()
                            if cleaned and len(cleaned) >= 2 and cleaned not in seen_texts:
                                seen_texts.add(cleaned)
                                required_texts.append(cleaned[:120])

        for k, v in obj.items():
            if k in _NOISE_KEYS:
                continue
            _extract_fonts_and_texts(v, fonts, required_texts, seen_texts)
    elif isinstance(obj, list):
        for item in obj:
            _extract_fonts_and_texts(item, fonts, required_texts, seen_texts)


_SVG_NUM_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)")
SECTION_CHUNK_TARGET_BYTES = 25 * 1024


def _parse_svg_dimensions(svg_bytes: bytes) -> tuple[int, int]:
    try:
        root = ET.fromstring(svg_bytes)
        w = 0
        h = 0
        mw = _SVG_NUM_RE.match(root.attrib.get("width", ""))
        mh = _SVG_NUM_RE.match(root.attrib.get("height", ""))
        if mw:
            w = int(round(float(mw.group(1))))
        if mh:
            h = int(round(float(mh.group(1))))
        if w > 0 and h > 0:
            return w, h
        vb = root.attrib.get("viewBox") or root.attrib.get("viewbox") or ""
        parts = re.split(r"[\s,]+", vb.strip())
        if len(parts) == 4:
            vw = int(round(float(parts[2])))
            vh = int(round(float(parts[3])))
            return (w or vw), (h or vh)
        return w, h
    except Exception:
        return 0, 0


def denoise_and_localize_node(
    obj: Any,
    img_by_url: dict[str, str],
    svg_by_node_id: dict[str, str],
    localized_assets: list[dict[str, Any]],
    seen_asset_keys: set[tuple[str, str]],
    *,
    section_index: Optional[int] = None,
    section_name: str = "",
    asset_dims: Optional[dict[str, tuple[int, int]]] = None,
) -> Any:
    """
    Recursively strip MCP noise/guidance keys and hidden (`visible: False`) list items,
    replace bitmap URLs with local `./assets/<sha>.png`, and inject `localized_svg_asset`
    onto container nodes whose `id` matches `svg_by_node_id`.
    """
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        node_id = str(obj.get("id") or "")
        node_name = str(obj.get("name") or node_id or "asset")[:80]
        for k, v in obj.items():
            if k in _NOISE_KEYS:
                continue
            cleaned_v = denoise_and_localize_node(
                v,
                img_by_url,
                svg_by_node_id,
                localized_assets,
                seen_asset_keys,
                section_index=section_index,
                section_name=section_name,
                asset_dims=asset_dims,
            )
            cleaned[k] = cleaned_v
            if isinstance(cleaned_v, str) and cleaned_v.startswith("./assets/") and cleaned_v.endswith(".png"):
                key = (node_id, cleaned_v)
                if key not in seen_asset_keys:
                    seen_asset_keys.add(key)
                    aw, ah = (asset_dims or {}).get(cleaned_v, (0, 0))
                    localized_assets.append(
                        {
                            "section_index": section_index,
                            "section_name": section_name,
                            "node_id": node_id,
                            "name": node_name,
                            "kind": "png",
                            "path": cleaned_v,
                            "width": aw,
                            "height": ah,
                        }
                    )
        if node_id and node_id in svg_by_node_id:
            svg_path = svg_by_node_id[node_id]
            cleaned["localized_svg_asset"] = svg_path
            key = (node_id, svg_path)
            if key not in seen_asset_keys:
                seen_asset_keys.add(key)
                aw, ah = (asset_dims or {}).get(svg_path, (0, 0))
                localized_assets.append(
                    {
                        "section_index": section_index,
                        "section_name": section_name,
                        "node_id": node_id,
                        "name": node_name,
                        "kind": "svg",
                        "path": svg_path,
                        "width": aw,
                        "height": ah,
                    }
                )
        return cleaned
    if isinstance(obj, list):
        return [
            denoise_and_localize_node(
                item,
                img_by_url,
                svg_by_node_id,
                localized_assets,
                seen_asset_keys,
                section_index=section_index,
                section_name=section_name,
                asset_dims=asset_dims,
            )
            for item in obj
            if not (isinstance(item, dict) and item.get("visible") is False)
        ]
    if isinstance(obj, str):
        s = obj.strip()
        if s in img_by_url:
            return img_by_url[s]
        return obj
    return obj


def _parse_canvas_meta(
    toc: dict[str, Any],
    first_section: Optional[dict[str, Any]] = None,
) -> tuple[str, int, int, str, list[dict[str, Any]]]:
    canvas = toc.get("canvas") if isinstance(toc.get("canvas"), dict) else {}
    bbox = toc.get("bbox") or toc.get("absoluteBoundingBox") or {}

    root_container: dict[str, Any] = {}
    root_metadata: dict[str, Any] = {}
    if isinstance(first_section, dict):
        if isinstance(first_section.get("rootContainer"), dict):
            root_container = first_section["rootContainer"]
        elif isinstance(first_section.get("dsl"), dict) and isinstance(
            first_section["dsl"].get("rootContainer"), dict
        ):
            root_container = first_section["dsl"]["rootContainer"]
        if isinstance(first_section.get("rootMetadata"), dict):
            root_metadata = first_section["rootMetadata"]
        elif isinstance(first_section.get("dsl"), dict) and isinstance(
            first_section["dsl"].get("rootMetadata"), dict
        ):
            root_metadata = first_section["dsl"]["rootMetadata"]
    if not root_container and isinstance(toc.get("rootContainer"), dict):
        root_container = toc["rootContainer"]
    if not root_metadata and isinstance(toc.get("rootMetadata"), dict):
        root_metadata = toc["rootMetadata"]

    raw_name = None
    for cand in (
        root_container.get("name"),
        root_metadata.get("name"),
        toc.get("name"),
        toc.get("frameName"),
        canvas.get("name"),
    ):
        if cand is not None and str(cand).strip():
            raw_name = str(cand).strip()
            break
    frame_name = (raw_name or "MasterGo 画板")[:200]

    def _to_int(val: Any, default: int) -> int:
        try:
            if isinstance(val, str):
                cleaned = val.strip().lower()
                if cleaned.endswith("px"):
                    cleaned = cleaned[:-2].strip()
                val = cleaned
            n = int(round(float(val)))
            return n if n > 0 else default
        except Exception:
            return default

    w = _to_int(
        root_container.get("width")
        or canvas.get("width")
        or toc.get("width")
        or (bbox.get("width") if isinstance(bbox, dict) else None),
        1920,
    )
    h = _to_int(
        root_container.get("height")
        or root_container.get("minHeight")
        or canvas.get("height")
        or toc.get("height")
        or (bbox.get("height") if isinstance(bbox, dict) else None),
        1200,
    )
    if not root_container and isinstance(bbox, list) and len(bbox) >= 4:
        w = _to_int(bbox[2], w)
        h = _to_int(bbox[3], h)
    bg = str(
        root_container.get("background")
        or root_container.get("backgroundColor")
        or canvas.get("background")
        or toc.get("background")
        or "#101010"
    )

    raw_type = str(toc.get("type") or toc.get("nodeType") or "").upper()
    if raw_type in ("TEXT", "VECTOR", "PATH", "LINE", "ELLIPSE", "RECTANGLE") and (w < 300 or h < 200):
        raise MasterGoPipelineError(
            "MASTERGO_NOT_A_FRAME",
            f"所选图层类型为 {raw_type}（{w}×{h}），不是完整画板，请在 MasterGo 中选中整个画板后重新复制链接。",
        )

    sections = toc.get("sections")
    if not isinstance(sections, list):
        sections = []
    return frame_name, w, h, bg, sections


def _toc_has_canvas_dims(toc: dict[str, Any]) -> bool:
    canvas = toc.get("canvas") if isinstance(toc.get("canvas"), dict) else {}
    bbox = toc.get("bbox") or toc.get("absoluteBoundingBox") or {}
    root = toc.get("rootContainer") if isinstance(toc.get("rootContainer"), dict) else {}
    has_w = bool(
        root.get("width")
        or canvas.get("width")
        or toc.get("width")
        or (isinstance(bbox, dict) and bbox.get("width"))
    )
    has_h = bool(
        root.get("height")
        or root.get("minHeight")
        or canvas.get("height")
        or toc.get("height")
        or (isinstance(bbox, dict) and bbox.get("height"))
    )
    if isinstance(bbox, list) and len(bbox) >= 4 and bbox[2] and bbox[3]:
        return True
    return has_w and has_h


def prepare_reference_image(
    *,
    user_ldap: str,
    project_id: str,
    canvas_width: int,
    canvas_height: int,
    optional_reference_image_hash: Optional[str],
    rendered_png_bytes: Optional[bytes],
) -> tuple[Optional[str], str]:
    """
    Normalize optional reference image to 1:1 logical resolution (canvas_width x canvas_height)
    and persist under `deconstruct/sources/<sha256>.png`.
    User-uploaded reference takes priority; aspect ratio deviation > 5% raises error.
    """
    if optional_reference_image_hash:
        clean_hash = optional_reference_image_hash.strip().lower()
        src_path = get_nas_deconstruct_asset_path(user_ldap, project_id, "sources", clean_hash)
        if not src_path.exists():
            raise MasterGoPipelineError("MASTERGO_REF_NOT_FOUND", "所选参考截图不存在，请重新上传。")
        try:
            with Image.open(src_path) as img:
                img.load()
                iw, ih = img.size
                if iw <= 0 or ih <= 0:
                    raise MasterGoPipelineError("MASTERGO_REF_INVALID", "参考截图尺寸无效。")
                img_ratio = iw / float(ih)
                canvas_ratio = canvas_width / float(canvas_height)
                if abs(img_ratio - canvas_ratio) / canvas_ratio > 0.05:
                    raise MasterGoPipelineError(
                        "MASTERGO_REF_ASPECT_MISMATCH",
                        f"上传的参考截图宽高比（{iw}×{ih}）与画板（{canvas_width}×{canvas_height}）偏差超过 5%，请重新上传等比截图。",
                    )
                if iw == canvas_width and ih == canvas_height:
                    return clean_hash, "user_upload"
                resized = img.convert("RGBA").resize((canvas_width, canvas_height), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                resized.save(buf, format="PNG", optimize=True)
                norm_bytes = buf.getvalue()
        except MasterGoPipelineError:
            raise
        except Exception as exc:
            logger.warning("MasterGo user reference image read failed: %s", exc)
            raise MasterGoPipelineError("MASTERGO_REF_INVALID", "参考截图读取失败，请确认文件为有效 PNG/JPG 后重新上传。") from exc
        norm_sha = hashlib.sha256(norm_bytes).hexdigest()
        out_path = get_nas_deconstruct_asset_path(user_ldap, project_id, "sources", norm_sha)
        if not out_path.exists():
            atomic_write_bytes(out_path, norm_bytes)
        return norm_sha, "user_upload"

    if rendered_png_bytes:
        try:
            with Image.open(io.BytesIO(rendered_png_bytes)) as img:
                img.load()
                if img.size != (canvas_width, canvas_height):
                    img = img.convert("RGBA").resize((canvas_width, canvas_height), Image.Resampling.LANCZOS)
                elif img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA")
                buf = io.BytesIO()
                img.save(buf, format="PNG", optimize=True)
                norm_bytes = buf.getvalue()
            ref_sha = hashlib.sha256(norm_bytes).hexdigest()
            out_path = get_nas_deconstruct_asset_path(user_ldap, project_id, "sources", ref_sha)
            if not out_path.exists():
                atomic_write_bytes(out_path, norm_bytes)
            return ref_sha, "mcp_render"
        except Exception as exc:
            logger.warning("MasterGo rendered PNG normalization failed, degrading: %s", exc)
            return None, "none"

    return None, "none"


def build_bundle_prefill_prompt(bundle: MasterGoBundle) -> str:
    name = bundle.frame_name or f"画板 {bundle.layer_id}"
    return (
        f"请基于已导入的 MasterGo 设计快照「{name}」（{bundle.canvas_width}×{bundle.canvas_height}，"
        f"{bundle.section_count} 个分区，{bundle.asset_count} 个本地化资产）1:1 高保真生成可编辑 V1 原型页面。"
    )


def serialize_bundle_out(bundle: MasterGoBundle) -> MasterGoBundleOut:
    try:
        asset_hashes = json.loads(bundle.asset_hashes_json or "[]")
    except Exception:
        asset_hashes = []
    try:
        missing_fonts = json.loads(bundle.missing_fonts_json or "[]")
    except Exception:
        missing_fonts = []

    png_count = 0
    svg_count = 0
    for item in asset_hashes:
        if isinstance(item, dict):
            if item.get("kind") == "svg":
                svg_count += 1
            else:
                png_count += 1
        elif isinstance(item, str):
            if item.endswith(".svg"):
                svg_count += 1
            else:
                png_count += 1

    warnings: list[str] = []
    if bundle.state == "READY" and bundle.reference_source == "none":
        degrade_reason = ""
        try:
            idx_path = get_nas_mastergo_bundle_dir(bundle.user_ldap, bundle.project_id, bundle.id) / "index.json"
            if idx_path.exists():
                idx_data = json.loads(idx_path.read_text(encoding="utf-8"))
                if isinstance(idx_data, dict):
                    degrade_reason = str(idx_data.get("reference_degrade_reason") or "").strip()
        except Exception:
            degrade_reason = ""
        warnings.append(
            degrade_reason or "未获取到云端参考截图，已使用纯结构化设计事实编译。"
        )
    if missing_fonts:
        warnings.append(f"运行环境缺少设计稿字体：{', '.join(missing_fonts[:6])}，将使用离线安全字体回退。")

    def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
        if dt is None:
            return None
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)

    return MasterGoBundleOut(
        id=bundle.id,
        project_id=bundle.project_id,
        page_id=bundle.page_id,
        state=bundle.state,  # type: ignore[arg-type]
        file_id=bundle.file_id,
        page_node_id=bundle.page_node_id,
        layer_id=bundle.layer_id,
        frame_name=bundle.frame_name or "",
        canvas_width=bundle.canvas_width,
        canvas_height=bundle.canvas_height,
        reference_image_hash=bundle.reference_image_hash,
        reference_source=bundle.reference_source,  # type: ignore[arg-type]
        section_count=bundle.section_count,
        asset_count=bundle.asset_count,
        png_count=png_count,
        svg_count=svg_count,
        missing_fonts=[str(f) for f in missing_fonts],
        degraded_warnings=warnings,
        prefill_prompt=build_bundle_prefill_prompt(bundle) if bundle.state == "READY" else "",
        manifest_digest=bundle.manifest_digest,
        error_code=bundle.error_code,
        error_message=bundle.error_message,
        expires_at=_as_utc(bundle.expires_at),
        created_at=_as_utc(bundle.created_at) or utcnow(),
        updated_at=_as_utc(bundle.updated_at) or utcnow(),
    )


async def compile_mastergo_bundle_from_client(
    *,
    client: MasterGoMCPClient,
    bundle_id: str,
    user_ldap: str,
    project_id: str,
    file_id: str,
    layer_id: str,
    optional_reference_image_hash: Optional[str] = None,
    on_state: Optional[Any] = None,
    http_client: Optional[httpx.AsyncClient] = None,
) -> dict[str, Any]:
    """
    Deterministic 5-step MasterGo offline snapshot compiler.
    Returns compiled metadata dict ready to atomically publish bundle -> READY.
    """
    if on_state:
        await on_state("FETCHING")

    toc = await client.get_design_sections_toc(file_id, layer_id)
    frame_name, canvas_w, canvas_h, canvas_bg, toc_sections = _parse_canvas_meta(toc)

    raw_sections: list[dict[str, Any]] = []
    total_sections = len(toc_sections)
    if total_sections > MAX_MASTERGO_SECTIONS:
        raise MasterGoPipelineError(
            "MASTERGO_TOO_MANY_SECTIONS",
            f"检测到该链接包含 {total_sections} 个区块（超过单画板上限 {MAX_MASTERGO_SECTIONS}），疑似选中了多画板总览容器或整页。请在 MasterGo 中单独选中一个业务画板后再复制链接。",
        )

    # Step 1 fast-fail: validate optional user-uploaded reference aspect ratio before fetching sections
    if optional_reference_image_hash and _toc_has_canvas_dims(toc):
        prepare_reference_image(
            user_ldap=user_ldap,
            project_id=project_id,
            canvas_width=canvas_w,
            canvas_height=canvas_h,
            optional_reference_image_hash=optional_reference_image_hash,
            rendered_png_bytes=None,
        )

    for idx in range(total_sections):
        sec_data = await client.get_design_section(file_id, layer_id, idx)
        if not sec_data:
            raise MasterGoPipelineError("MASTERGO_SECTION_MISSING", f"设计稿第 {idx} 个分区缺失，已中止编译。")
        raw_sections.append(sec_data)

    if len(raw_sections) != total_sections:
        raise MasterGoPipelineError(
            "MASTERGO_SECTION_INCOMPLETE",
            f"设计稿分区不完整（预期 {total_sections}，实际 {len(raw_sections)}）。",
        )

    if raw_sections:
        frame_name, canvas_w, canvas_h, canvas_bg, _ = _parse_canvas_meta(toc, raw_sections[0])

    if on_state:
        await on_state("LOCALIZING")

    crops_dir = get_nas_deconstruct_dir(user_ldap, project_id, "crops")
    asset_records: list[dict[str, str]] = []

    # Step 2: Extract & sanitize SVGs
    svg_items = await client.extract_all_svgs(file_id, layer_id)
    svg_by_node_id: dict[str, str] = {}
    asset_dims: dict[str, tuple[int, int]] = {}
    for item in svg_items:
        nid = str(item.get("id") or item.get("nodeId") or item.get("node_id") or "").strip()
        raw_svg = item.get("svg") or item.get("content") or item.get("xml") or ""
        if not nid or not raw_svg:
            raise MasterGoPipelineError("MASTERGO_SVG_MISSING", "提取到的 SVG 项缺少节点 ID 或 XML 内容。")
        sanitized_bytes, sha = sanitize_svg_bytes(raw_svg)
        svg_path = _assert_within(crops_dir, crops_dir / f"{sha}.svg")
        if not svg_path.exists():
            atomic_write_bytes(svg_path, sanitized_bytes)
        rel_asset = f"./assets/{sha}.svg"
        svg_by_node_id[nid] = rel_asset
        asset_dims[rel_asset] = _parse_svg_dimensions(sanitized_bytes)
        asset_records.append({"hash": sha, "kind": "svg"})

    # Step 3: Collect and whitelist-download all bitmaps
    bitmap_urls: list[str] = []
    for sec in raw_sections:
        _collect_bitmap_urls(sec, bitmap_urls)

    img_by_url: dict[str, str] = {}
    for url in bitmap_urls:
        png_bytes, sha = await download_mastergo_bitmap(url, http_client=http_client)
        png_path = get_nas_deconstruct_asset_path(user_ldap, project_id, "crops", sha)
        if not png_path.exists():
            atomic_write_bytes(png_path, png_bytes)
        rel_asset = f"./assets/{sha}.png"
        img_by_url[url] = rel_asset
        try:
            with Image.open(io.BytesIO(png_bytes)) as im:
                asset_dims[rel_asset] = (int(im.size[0]), int(im.size[1]))
        except Exception:
            asset_dims[rel_asset] = (0, 0)
        asset_records.append({"hash": sha, "kind": "png"})

    # Step 4: Optional reference image (user upload preferred; else renderLayers with graceful degrade)
    rendered_png_bytes: Optional[bytes] = None
    ref_degrade_reason = ""
    if not optional_reference_image_hash:
        rendered_png_bytes, _degraded, ref_degrade_reason = await client.try_render_layer_png(file_id, layer_id)

    ref_hash, ref_source = prepare_reference_image(
        user_ldap=user_ldap,
        project_id=project_id,
        canvas_width=canvas_w,
        canvas_height=canvas_h,
        optional_reference_image_hash=optional_reference_image_hash,
        rendered_png_bytes=rendered_png_bytes,
    )
    if ref_source == "none" and not ref_degrade_reason:
        ref_degrade_reason = "未获取到云端参考截图，已使用纯结构化设计事实编译。"

    # Step 5: Denoise DSL & write ProtoForge Design IR v1
    bundle_dir = get_nas_mastergo_bundle_dir(user_ldap, project_id, bundle_id)
    sections_dir = bundle_dir / "sections"
    sections_dir.mkdir(parents=True, exist_ok=True)

    localized_assets: list[dict[str, Any]] = []
    seen_asset_keys: set[tuple[str, str]] = set()
    all_fonts: set[str] = set()
    required_texts: list[str] = []
    seen_texts: set[str] = set()
    section_index_entries: list[dict[str, Any]] = []
    cleaned_section_payloads: list[dict[str, Any]] = []

    for idx, sec in enumerate(raw_sections):
        meta = toc_sections[idx] if idx < len(toc_sections) and isinstance(toc_sections[idx], dict) else {}
        sec_id = str(meta.get("id") or (sec.get("id") if isinstance(sec, dict) else f"sec_{idx}"))
        sec_name = str(meta.get("name") or (sec.get("name") if isinstance(sec, dict) else f"分区 {idx}"))
        _extract_fonts_and_texts(sec, all_fonts, required_texts, seen_texts)
        clean_sec = denoise_and_localize_node(
            sec,
            img_by_url,
            svg_by_node_id,
            localized_assets,
            seen_asset_keys,
            section_index=idx,
            section_name=sec_name,
            asset_dims=asset_dims,
        )
        sec_rel = f"sections/sec_{idx:02d}.json"
        atomic_write_text(
            bundle_dir / sec_rel,
            json.dumps(clean_sec, ensure_ascii=False, indent=2),
        )
        section_index_entries.append(
            {
                "index": idx,
                "id": sec_id,
                "name": sec_name,
                "type": str(meta.get("type") or (clean_sec.get("type") if isinstance(clean_sec, dict) else "FRAME")),
                "bbox": meta.get("bbox") or meta.get("absoluteBoundingBox"),
                "file": sec_rel,
            }
        )
        cleaned_section_payloads.append(
            {
                "section_index": idx,
                "section_id": sec_id,
                "section_name": sec_name,
                "data": clean_sec,
            }
        )

    # Merge cleaned sections into ~25KB compact chunks (`sections/chunk_01.json`, ...)
    section_chunks: list[str] = []
    cur_chunk: list[dict[str, Any]] = []
    cur_chunk_bytes = 2

    def _flush_chunk() -> None:
        nonlocal cur_chunk, cur_chunk_bytes
        if not cur_chunk:
            return
        chunk_rel = f"sections/chunk_{len(section_chunks) + 1:02d}.json"
        chunk_text = json.dumps(cur_chunk, ensure_ascii=False, indent=1)
        atomic_write_text(bundle_dir / chunk_rel, chunk_text)
        section_chunks.append(chunk_rel)
        cur_chunk = []
        cur_chunk_bytes = 2

    for item in cleaned_section_payloads:
        item_bytes = len(json.dumps(item, ensure_ascii=False, indent=1).encode("utf-8"))
        if cur_chunk and (cur_chunk_bytes + item_bytes + 1) > SECTION_CHUNK_TARGET_BYTES:
            _flush_chunk()
        cur_chunk.append(item)
        cur_chunk_bytes += item_bytes + 1
    _flush_chunk()

    # Also ensure any SVG whose node_id didn't appear inside section nodes is still listed in localized_assets
    for nid, svg_rel in svg_by_node_id.items():
        if (nid, svg_rel) not in seen_asset_keys:
            seen_asset_keys.add((nid, svg_rel))
            aw, ah = asset_dims.get(svg_rel, (0, 0))
            localized_assets.append(
                {
                    "section_index": None,
                    "section_name": "",
                    "node_id": nid,
                    "name": f"svg_{nid}",
                    "kind": "svg",
                    "path": svg_rel,
                    "width": aw,
                    "height": ah,
                }
            )

    missing_fonts = sorted(
        f for f in all_fonts if f.strip().lower() not in _SAFE_OFFLINE_FONTS
    )

    ir_index = {
        "schema": "protoforge.design-ir/v1",
        "bundle_id": bundle_id,
        "canvas": {
            "width": canvas_w,
            "height": canvas_h,
            "background": canvas_bg,
            "unit": "css-px",
        },
        "sections": section_index_entries,
        "section_chunks": section_chunks,
        "localized_assets": localized_assets,
        "missing_fonts": missing_fonts,
        "required_texts": required_texts[:200],
        "reference_degrade_reason": ref_degrade_reason if ref_source == "none" else "",
    }
    index_bytes = json.dumps(ir_index, ensure_ascii=False, indent=2).encode("utf-8")
    atomic_write_bytes(bundle_dir / "index.json", index_bytes)
    manifest_digest = hashlib.sha256(index_bytes).hexdigest()

    # Deduplicate asset_records by (hash, kind)
    dedup_assets: list[dict[str, str]] = []
    seen_rec: set[tuple[str, str]] = set()
    for rec in asset_records:
        k = (rec["hash"], rec["kind"])
        if k not in seen_rec:
            seen_rec.add(k)
            dedup_assets.append(rec)

    return {
        "frame_name": frame_name,
        "canvas_width": canvas_w,
        "canvas_height": canvas_h,
        "reference_image_hash": ref_hash,
        "reference_source": ref_source,
        "section_count": total_sections,
        "asset_count": len(dedup_assets),
        "asset_hashes": dedup_assets,
        "missing_fonts": missing_fonts,
        "manifest_digest": manifest_digest,
    }


class MasterGoImportManager:
    """Async background job orchestrator for MasterGo offline snapshot compilation."""

    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task] = {}
        self._clients: dict[str, MasterGoMCPClient] = {}
        self._user_active: dict[str, str] = {}

    def has_active_import(self, user_ldap: str) -> bool:
        bid = self._user_active.get(user_ldap)
        if not bid:
            return False
        t = self._tasks.get(bid)
        return bool(t and not t.done())

    def start_background_import(
        self,
        *,
        bundle_id: str,
        user_ldap: str,
        project_id: str,
        file_id: str,
        layer_id: str,
        decrypted_token: str,
        optional_reference_image_hash: Optional[str] = None,
    ) -> None:
        self._user_active[user_ldap] = bundle_id
        task = asyncio.create_task(
            self._run_import_job(
                bundle_id=bundle_id,
                user_ldap=user_ldap,
                project_id=project_id,
                file_id=file_id,
                layer_id=layer_id,
                decrypted_token=decrypted_token,
                optional_reference_image_hash=optional_reference_image_hash,
            ),
            name=f"mg-import-{bundle_id}",
        )
        self._tasks[bundle_id] = task

    async def cancel_import(self, bundle_id: str, user_ldap: str, project_id: str) -> bool:
        task = self._tasks.get(bundle_id)
        client = self._clients.get(bundle_id)
        if client is not None:
            try:
                await client.close()
            except Exception:
                pass
        if task and not task.done():
            task.cancel()
            try:
                await task
            except BaseException:
                pass
        cleanup_mastergo_bundle_dir(user_ldap, project_id, bundle_id)
        async with async_session_factory() as db:
            await db.execute(
                update(MasterGoBundle)
                .where(
                    MasterGoBundle.id == bundle_id,
                    MasterGoBundle.state.in_(("QUEUED", "FETCHING", "LOCALIZING")),
                )
                .values(state="CANCELLED", updated_at=utcnow())
            )
            await db.commit()
        return True

    async def _update_state(self, bundle_id: str, state: str) -> None:
        async with async_session_factory() as db:
            await db.execute(
                update(MasterGoBundle)
                .where(MasterGoBundle.id == bundle_id)
                .values(state=state, updated_at=utcnow())
            )
            await db.commit()

    async def _run_import_job(
        self,
        *,
        bundle_id: str,
        user_ldap: str,
        project_id: str,
        file_id: str,
        layer_id: str,
        decrypted_token: str,
        optional_reference_image_hash: Optional[str],
    ) -> None:
        sem = get_mastergo_import_semaphore()
        client: Optional[MasterGoMCPClient] = None
        try:
            async with sem:
                client = MasterGoMCPClient(decrypted_token)
                self._clients[bundle_id] = client
                async with client:
                    compiled = await asyncio.wait_for(
                        compile_mastergo_bundle_from_client(
                            client=client,
                            bundle_id=bundle_id,
                            user_ldap=user_ldap,
                            project_id=project_id,
                            file_id=file_id,
                            layer_id=layer_id,
                            optional_reference_image_hash=optional_reference_image_hash,
                            on_state=lambda st: self._update_state(bundle_id, st),
                        ),
                        timeout=JOB_HARD_TIMEOUT_SECONDS,
                    )

            expires_at = utcnow() + timedelta(hours=max(1, int(settings.mastergo_bundle_ttl_hours)))
            async with async_session_factory() as db:
                await db.execute(
                    update(MasterGoBundle)
                    .where(MasterGoBundle.id == bundle_id)
                    .values(
                        state="READY",
                        frame_name=compiled["frame_name"],
                        canvas_width=compiled["canvas_width"],
                        canvas_height=compiled["canvas_height"],
                        reference_image_hash=compiled["reference_image_hash"],
                        reference_source=compiled["reference_source"],
                        section_count=compiled["section_count"],
                        asset_count=compiled["asset_count"],
                        asset_hashes_json=json.dumps(compiled["asset_hashes"], ensure_ascii=False),
                        missing_fonts_json=json.dumps(compiled["missing_fonts"], ensure_ascii=False),
                        manifest_digest=compiled["manifest_digest"],
                        error_code=None,
                        error_message=None,
                        expires_at=expires_at,
                        updated_at=utcnow(),
                    )
                )
                await db.commit()
            logger.info(
                "MasterGo bundle READY: bundle_id=%s project=%s sections=%d assets=%d",
                bundle_id,
                project_id,
                compiled["section_count"],
                compiled["asset_count"],
            )
        except asyncio.CancelledError:
            cleanup_mastergo_bundle_dir(user_ldap, project_id, bundle_id)
            async with async_session_factory() as db:
                await db.execute(
                    update(MasterGoBundle)
                    .where(MasterGoBundle.id == bundle_id)
                    .values(state="CANCELLED", updated_at=utcnow())
                )
                await db.commit()
        except asyncio.TimeoutError:
            cleanup_mastergo_bundle_dir(user_ldap, project_id, bundle_id)
            async with async_session_factory() as db:
                await db.execute(
                    update(MasterGoBundle)
                    .where(MasterGoBundle.id == bundle_id)
                    .values(
                        state="FAILED",
                        error_code="MASTERGO_JOB_TIMEOUT",
                        error_message="MasterGo 设计快照编译超时，请缩小目标画板范围或稍后重试。",
                        updated_at=utcnow(),
                    )
                )
                await db.commit()
        except MasterGoError as exc:
            cleanup_mastergo_bundle_dir(user_ldap, project_id, bundle_id)
            logger.warning("MasterGo bundle FAILED: bundle_id=%s code=%s", bundle_id, exc.code)
            async with async_session_factory() as db:
                await db.execute(
                    update(MasterGoBundle)
                    .where(MasterGoBundle.id == bundle_id)
                    .values(
                        state="FAILED",
                        error_code=exc.code,
                        error_message=exc.message[:500],
                        updated_at=utcnow(),
                    )
                )
                await db.commit()
        except Exception as exc:
            cleanup_mastergo_bundle_dir(user_ldap, project_id, bundle_id)
            logger.exception("MasterGo bundle unexpected error: bundle_id=%s", bundle_id)
            async with async_session_factory() as db:
                await db.execute(
                    update(MasterGoBundle)
                    .where(MasterGoBundle.id == bundle_id)
                    .values(
                        state="FAILED",
                        error_code="MASTERGO_INTERNAL_ERROR",
                        error_message="MasterGo 设计快照编译失败，请稍后重试；如持续失败请联系管理员。",
                        updated_at=utcnow(),
                    )
                )
                await db.commit()
        finally:
            self._clients.pop(bundle_id, None)
            self._tasks.pop(bundle_id, None)
            if self._user_active.get(user_ldap) == bundle_id:
                self._user_active.pop(user_ldap, None)


async def cleanup_expired_and_finished_bundles() -> int:
    """
    Startup & periodic cleanup:
    - Mark orphaned QUEUED / FETCHING / LOCALIZING bundles -> FAILED (interrupted by server restart).
    - Roll back orphaned non-expired GENERATING bundles -> READY (expired ones -> EXPIRED).
    - Mark expired READY bundles -> EXPIRED.
    - Clean temporary IR dirs for CONSUMED / EXPIRED / CANCELLED bundles -> CLEANED.
    NEVER deletes deconstruct/crops/ or deconstruct/sources/.
    """
    now = utcnow()
    cleaned = 0
    async with async_session_factory() as db:
        # 0a. Recover orphaned in-flight imports -> FAILED + remove temp dir
        inflight_res = await db.execute(
            select(MasterGoBundle).where(
                MasterGoBundle.state.in_(("QUEUED", "FETCHING", "LOCALIZING"))
            )
        )
        for b in inflight_res.scalars().all():
            cleanup_mastergo_bundle_dir(b.user_ldap, b.project_id, b.id)
            b.state = "FAILED"
            b.error_code = "MASTERGO_SERVER_RESTART"
            b.error_message = "服务重启导致导入任务中断，请重新发起导入。"
            b.updated_at = now

        # 0b. Recover orphaned GENERATING bundles -> READY (if not expired) or EXPIRED
        gen_res = await db.execute(
            select(MasterGoBundle).where(MasterGoBundle.state == "GENERATING")
        )
        for b in gen_res.scalars().all():
            exp = b.expires_at
            if exp is not None and exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp is not None and exp < now:
                b.state = "EXPIRED"
            else:
                b.state = "READY"
            b.updated_at = now

        # 1. Mark expired READY bundles
        await db.execute(
            update(MasterGoBundle)
            .where(
                MasterGoBundle.state == "READY",
                MasterGoBundle.expires_at.is_not(None),
                MasterGoBundle.expires_at < now,
            )
            .values(state="EXPIRED", updated_at=now)
            .execution_options(synchronize_session=False)
        )
        await db.commit()

        # 2. Clean temporary dirs for CONSUMED / EXPIRED / CANCELLED
        res = await db.execute(
            select(MasterGoBundle).where(
                MasterGoBundle.state.in_(("CONSUMED", "EXPIRED", "CANCELLED"))
            )
        )
        bundles = list(res.scalars().all())
        for b in bundles:
            cleanup_mastergo_bundle_dir(b.user_ldap, b.project_id, b.id)
            b.state = "CLEANED"
            b.updated_at = now
            cleaned += 1
        if cleaned:
            await db.commit()
    return cleaned


mastergo_import_manager = MasterGoImportManager()
