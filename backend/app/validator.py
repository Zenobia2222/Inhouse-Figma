from __future__ import annotations

import base64
import io
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import html5lib

from app.storage import get_nas_element_image_path


OFFLINE_CSP_META = (
    '<meta http-equiv="Content-Security-Policy" '
    "content=\"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "frame-src 'self' data: blob:; child-src 'self' data: blob:; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'none';\">"
)

# Detect external URLs in HTML resource tags and CSS imports/urls
_EXTERNAL_SCRIPT_RE = re.compile(
    r"<script\b[^>]*\bsrc\s*=\s*['\"]?\s*(https?:|//)[^'\"\s>]+", re.IGNORECASE
)
_EXTERNAL_LINK_RE = re.compile(
    r"<link\b[^>]*\bhref\s*=\s*['\"]?\s*(https?:|//)[^'\"\s>]+", re.IGNORECASE
)
_EXTERNAL_MEDIA_RE = re.compile(
    r"<(?:img|iframe|source|video|audio|embed|object)\b[^>]*\b(?:src|data)\s*=\s*['\"]?\s*(https?:|//)[^'\"\s>]+",
    re.IGNORECASE,
)
_EXTERNAL_CSS_IMPORT_RE = re.compile(
    r"@import\s+(?:url\(\s*)?['\"]?\s*(https?:|//)[^'\"\s)]+", re.IGNORECASE
)
_EXTERNAL_CSS_URL_RE = re.compile(
    r"url\(\s*['\"]?\s*(https?:|//)[^'\"\s)]+", re.IGNORECASE
)

# Extract referenced immutable element hashes (handles /./assets/, /assets/, ./assets/, assets/, /.context/elements/, .context/elements/, /api/elements/assets/)
_ELEMENT_ASSET_RE = re.compile(
    r"(?:/\./assets/|/assets/|\./assets/|assets/|(?:/\./|/|\./)?\.context/elements/|/api/elements/assets/)([a-f0-9]{64})\.(png|svg)",
    re.IGNORECASE,
)

# Detect residual .context/ workspace references (e.g. reference_design.png / ref_02.png) after valid element hashes were normalized
_FORBIDDEN_CONTEXT_REF_RE = re.compile(
    r"""(?:(?:\b(?:src|href|data|poster)\s*=\s*['"]?)|(?:url\(\s*['"]?))\s*(?:\./|/)?\.context/[^'"\s)>]+""",
    re.IGNORECASE,
)


@dataclass
class ValidationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    referenced_hashes: list[str] = field(default_factory=list)
    normalized_html: str = ""


def normalize_asset_paths(html: str) -> tuple[str, list[str]]:
    """Normalize any reference to element PNG/SVG assets into canonical ./assets/<hash>.<ext>."""
    found: list[str] = []

    def _repl(match: re.Match[str]) -> str:
        h = match.group(1).lower()
        ext = match.group(2).lower()
        if h not in found:
            found.append(h)
        return f"./assets/{h}.{ext}"

    normalized = _ELEMENT_ASSET_RE.sub(_repl, html)
    return normalized, found


_LOCAL_LINK_CSS_RE = re.compile(
    r"<link\b(?P<attrs>[^>]*?)\bhref\s*=\s*['\"](?P<href>[^'\"]+)['\"](?P<tail>[^>]*?)/?>",
    re.IGNORECASE,
)
_LOCAL_SCRIPT_SRC_RE = re.compile(
    r"<script\b(?P<attrs>[^>]*?)\bsrc\s*=\s*['\"](?P<src>[^'\"]+)['\"](?P<tail>[^>]*?)>\s*</script>",
    re.IGNORECASE,
)


def _safe_local_asset(project_dir: Path, rel_ref: str) -> Path | None:
    """Resolve a local relative CSS/JS reference strictly inside project_dir."""
    ref = rel_ref.strip()
    if not ref or ref.startswith(("http://", "https://", "//", "data:", "blob:", "/")):
        return None
    # Strip query/hash fragments
    ref = ref.split("?", 1)[0].split("#", 1)[0].lstrip("./")
    if not ref or ref.startswith(".context/"):
        return None
    root = project_dir.resolve()
    candidate = (root / ref).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return candidate


def bundle_local_workspace_html(raw_html: str, project_dir: Path) -> tuple[str, list[str]]:
    """
    Decouple multi-file Agent generation from single-file offline HTML delivery:
    Automatically inline local workspace `<link rel="stylesheet" href="...">` and `<script src="...">`
    into self-contained `<style>` and `<script>` blocks before PF-003 validation and NAS commit.
    """
    bundled_files: list[str] = []

    def _inline_css(match: re.Match[str]) -> str:
        full_tag = match.group(0)
        if "stylesheet" not in full_tag.lower():
            return full_tag
        href = match.group("href")
        target = _safe_local_asset(project_dir, href)
        if not target:
            return full_tag
        css_text = target.read_text(encoding="utf-8", errors="replace")
        rel_name = target.relative_to(project_dir.resolve()).as_posix()
        if rel_name not in bundled_files:
            bundled_files.append(rel_name)
        return f"<style>\n/* bundled: {rel_name} */\n{css_text}\n</style>"

    def _inline_js(match: re.Match[str]) -> str:
        src = match.group("src")
        target = _safe_local_asset(project_dir, src)
        if not target:
            return match.group(0)
        js_text = target.read_text(encoding="utf-8", errors="replace")
        # Prevent accidental premature closing tag inside inline JS strings
        js_text = js_text.replace("</script>", "<\\/script>")
        rel_name = target.relative_to(project_dir.resolve()).as_posix()
        if rel_name not in bundled_files:
            bundled_files.append(rel_name)
        return f"<script>\n/* bundled: {rel_name} */\n{js_text}\n</script>"

    out = _LOCAL_LINK_CSS_RE.sub(_inline_css, raw_html)
    out = _LOCAL_SCRIPT_SRC_RE.sub(_inline_js, out)
    out = _bridge_top_level_script_globals(out)
    return out, bundled_files


_SCRIPT_BLOCK_RE = re.compile(r"<script\b([^>]*)>([\s\S]*?)</script>", re.IGNORECASE)
_TOP_LEVEL_CONST_LET_RE = re.compile(r"^(?:const|let)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=", re.MULTILINE)


def _bridge_top_level_script_globals(html: str) -> str:
    """
    Guard against the classic multi-file JS crash where `data.js` defines top-level
    `const DATA = {...}` while `app.js` reads `window.DATA` (ES6 const/let does NOT
    attach to `window`). If another script reads `window.<NAME>`, safely expose it.
    """
    blocks = list(_SCRIPT_BLOCK_RE.finditer(html))
    if len(blocks) < 2:
        return html
    all_js = "\n".join(m.group(2) for m in blocks)

    def _patch(match: re.Match[str]) -> str:
        attrs, body = match.group(1), match.group(2)
        if re.search(r'\btype\s*=\s*[\'"](?!text/javascript|application/javascript)', attrs, re.IGNORECASE):
            return match.group(0)
        decls = dict.fromkeys(_TOP_LEVEL_CONST_LET_RE.findall(body))
        bridges = [
            f"if(typeof window!=='undefined'&&typeof {name}!=='undefined'&&window.{name}===undefined){{window.{name}={name};}}"
            for name in decls
            if f"window.{name}" in all_js
        ]
        if not bridges:
            return match.group(0)
        return f"<script{attrs}>{body}\n/* pf-global-bridge */\n{''.join(bridges)}\n</script>"

    return _SCRIPT_BLOCK_RE.sub(_patch, html)


def _check_inline_scripts_syntax(html: str) -> list[str]:
    """Run fast `node --check` on inline JS blocks if Node.js is available in PATH."""
    node_bin = shutil.which("node")
    if not node_bin:
        return []
    errors: list[str] = []
    for idx, m in enumerate(_SCRIPT_BLOCK_RE.finditer(html), start=1):
        attrs, body = m.group(1), m.group(2)
        if re.search(r'\bsrc\s*=', attrs, re.IGNORECASE):
            continue
        if re.search(r'\btype\s*=\s*[\'"](?!text/javascript|application/javascript)', attrs, re.IGNORECASE):
            continue
        code = body.strip()
        if not code:
            continue
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
                tf.write(code)
                tmp_path = Path(tf.name)
            proc = subprocess.run(
                [node_bin, "--check", str(tmp_path)],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode != 0:
                err_msg = (proc.stderr or proc.stdout or "").strip().splitlines()
                brief = " | ".join(err_msg[:3])[:220]
                errors.append(f"第 {idx} 段内联 <script> 存在 JS 语法错误：{brief}")
        except Exception:
            pass
        finally:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except Exception:
                    pass
    return errors


def validate_html_artifact(
    html: str,
    asset_resolver: Callable[[str], Path] = get_nas_element_image_path,
) -> ValidationResult:
    """
    PF-003 Lightweight Artifact Validation Gate:
    1. Non-empty & valid HTML5 structural syntax via html5lib.
    2. Block all external network dependencies (http/https/protocol-relative scripts, links, media, CSS).
       Explicitly permits harmless XML namespaces like xmlns="http://www.w3.org/2000/svg".
    3. Normalize & extract referenced immutable element asset hashes.
    """
    errors: list[str] = []
    warnings: list[str] = []

    if not html or not html.strip():
        return ValidationResult(ok=False, errors=["生成的 HTML 内容为空，校验未通过"])

    stripped = html.strip()
    if len(stripped) < 40 or ("<html" not in stripped.lower() and "<body" not in stripped.lower() and "<div" not in stripped.lower()):
        errors.append("HTML 结构不完整，缺少基本页面文档结构（<html>/<body> 或根容器）")

    # 1. Parse with html5lib to verify syntax & DOM structure
    try:
        parser = html5lib.HTMLParser(strict=False)
        doc = parser.parse(stripped)
        if doc is None or len(list(doc)) == 0:
            errors.append("HTML 解析结果为空，语法结构不合法")
    except Exception as exc:
        errors.append(f"HTML 语法解析失败：{exc}")

    # 2. Check external dependencies
    for label, pattern in [
        ("外部脚本 <script src>", _EXTERNAL_SCRIPT_RE),
        ("外部样式/资源 <link href>", _EXTERNAL_LINK_RE),
        ("外部媒体/嵌入资源", _EXTERNAL_MEDIA_RE),
        ("外部 CSS @import", _EXTERNAL_CSS_IMPORT_RE),
        ("外部 CSS url()", _EXTERNAL_CSS_URL_RE),
    ]:
        matches = list(pattern.finditer(stripped))
        if matches:
            sample = matches[0].group(0)[:100]
            errors.append(f"检测到禁止的外部网络依赖（{label}）：{sample}")

    # 2.5 Check for unreplaced skeleton placeholders & non-empty rendered body content
    placeholder_re = re.compile(
        r"<!--\s*(?:BODY|TOPBAR|MAIN|CONTENT|HEADER|SIDEBAR|FOOTER|TODO)\s*-->|/\*\s*(?:SCRIPT|JS|CODE|TODO)\s*\*/",
        re.IGNORECASE,
    )
    pm = placeholder_re.search(stripped)
    if pm:
        errors.append(f"检测到未填充的占位符骨架（{pm.group(0)}），请输出完整的页面主体与交互脚本")

    body_match = re.search(r"<body\b[^>]*>([\s\S]*?)</body>", stripped, re.IGNORECASE)
    if body_match:
        body_inner = body_match.group(1)
        body_no_scripts = re.sub(r"<(?:script|style)\b[^>]*>[\s\S]*?</(?:script|style)>", "", body_inner, flags=re.IGNORECASE)
        body_no_comments = re.sub(r"<!--[\s\S]*?-->", "", body_no_scripts)
        visible_text = re.sub(r"<[^>]+>", " ", body_no_comments)
        visible_text = re.sub(r"\s+", " ", visible_text).strip()
        has_script_render = bool(re.search(r"<script\b[^>]*>[\s\S]{120,}</script>", stripped, re.IGNORECASE))
        if len(visible_text) < 10 and not has_script_render:
            errors.append("页面 <body> 缺少可见内容或有效渲染脚本，疑似空白骨架文件")

    # 2.6 Validate inline JS syntax via node --check (catches truncated/malformed scripts)
    errors.extend(_check_inline_scripts_syntax(stripped))

    # 2.7 Warn if <img> tags have missing/empty src attribute (fragile if JS fails)
    empty_imgs = [
        m.group(0)[:100]
        for m in re.finditer(r"<img\b[^>]*>", stripped, re.IGNORECASE)
        if not re.search(r"\bsrc\s*=\s*['\"][^'\"]+['\"]", m.group(0), re.IGNORECASE)
    ]
    if empty_imgs:
        warnings.append(f"检测到 {len(empty_imgs)} 个未静态指定 src 的 <img> 标签，建议直接在 HTML 写入 src=\"./assets/<hash>.png\"")

    # 3. Extract referenced element asset hashes & block residual .context/ references
    normalized_html, hashes = normalize_asset_paths(stripped)
    if _FORBIDDEN_CONTEXT_REF_RE.search(normalized_html):
        errors.append(
            "检测到禁止引用的内部工作区路径（.context/...）：设计稿参考图仅供 Read 视觉参考，"
            "严禁写入 <img src> 或 CSS url()，请改用已提供的 ./assets/<hash>.png 或纯 HTML/CSS/SVG 实现"
        )
    valid_hashes: list[str] = []
    for h in hashes:
        try:
            p = asset_resolver(h)
            if p.exists():
                valid_hashes.append(h)
            else:
                warnings.append(f"引用的图元资源 {h[:10]}... 在资产池中不存在")
        except Exception:
            warnings.append(f"忽略非法资源 Hash {h[:10]}")

    return ValidationResult(
        ok=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        referenced_hashes=valid_hashes,
        normalized_html=normalized_html,
    )


_ASSEMBLY_HOST = re.compile(r'\s*(?:<!doctype html>\s*)?<html\b[^>]*\bdata-pf-assembly-host="1"', re.I)


def build_preview_html(
    html: str,
    referenced_hashes: list[str] | None = None,
    asset_resolver: Callable[[str], Path] = get_nas_element_image_path,
) -> str:
    """
    Prepare HTML for left sandboxed <iframe sandbox="allow-scripts" srcdoc="...">:
    Inline any referenced ./assets/<hash>.png as data:image/png;base64,... to prevent broken images.
    """
    if _ASSEMBLY_HOST.match(html):
        return html
    normalized, detected = normalize_asset_paths(html)
    all_hashes = list(dict.fromkeys((referenced_hashes or []) + detected))
    result = normalized
    for h in all_hashes:
        try:
            asset_path = asset_resolver(h)
            if asset_path.exists():
                is_svg = asset_path.suffix.lower() == ".svg"
                mime = "image/svg+xml" if is_svg else "image/png"
                b64 = base64.b64encode(asset_path.read_bytes()).decode("ascii")
                data_uri = f"data:{mime};base64,{b64}"
                result = result.replace(f"./assets/{h}.svg", data_uri)
                result = result.replace(f"./assets/{h}.png", data_uri)
        except Exception:
            continue
    # Self-heal legacy snapshots that had a leading slash prepended before data:image/ URIs
    result = re.sub(r"(^|[\"'(\s=])/data:image/", r"\1data:image/", result, flags=re.IGNORECASE)
    return result


def inject_offline_csp(html: str) -> str:
    if re.search(r"""<meta\b[^>]*\bhttp-equiv\s*=\s*["']?Content-Security-Policy\b""", html, re.I):
        return html
    head_match = re.search(r"<head\b[^>]*>", html, re.IGNORECASE)
    if head_match:
        idx = head_match.end()
        return html[:idx] + "\n  " + OFFLINE_CSP_META + html[idx:]
    html_match = re.search(r"<html\b[^>]*>", html, re.IGNORECASE)
    if html_match:
        idx = html_match.end()
        return html[:idx] + f"\n<head>\n  {OFFLINE_CSP_META}\n</head>" + html[idx:]
    return f"<!DOCTYPE html>\n<html>\n<head>\n  <meta charset=\"UTF-8\">\n  {OFFLINE_CSP_META}\n</head>\n<body>\n{html}\n</body>\n</html>"


def build_offline_export_package(
    html: str,
    project_name: str,
    version_num: int,
    referenced_hashes: list[str] | None = None,
    asset_resolver: Callable[[str], Path] = get_nas_element_image_path,
) -> tuple[bytes, str, str]:
    """
    US-08 / AC-14 Unified Offline ZIP Export:
    - Always packages a standalone .zip archive containing offline-CSP `index.html`
      plus any referenced `assets/<hash>.png` files so colleagues can unzip & double-click offline.
    Returns (content_bytes, media_type, filename).
    """
    if _ASSEMBLY_HOST.match(html):
        normalized, detected, referenced_hashes = html, [], []
    else:
        normalized, detected = normalize_asset_paths(html)
    all_hashes = [
        h
        for h in dict.fromkeys((referenced_hashes or []) + detected)
        if asset_resolver(h).exists()
    ]
    export_html = inject_offline_csp(normalized)
    safe_name = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fa5_-]+", "_", project_name).strip("_") or "prototype"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("index.html", export_html.encode("utf-8"))
        for h in all_hashes:
            asset_path = asset_resolver(h)
            if asset_path.exists():
                ext = "svg" if asset_path.suffix.lower() == ".svg" else "png"
                zf.write(asset_path, arcname=f"assets/{h}.{ext}")
    return (
        buf.getvalue(),
        "application/zip",
        f"{safe_name}_V{version_num}_offline.zip",
    )
