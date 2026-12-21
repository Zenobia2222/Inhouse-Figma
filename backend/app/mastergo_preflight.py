from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Optional

_SVG_PLACEHOLDER_RE = re.compile(r"@@SVG:[^@]+@@")
_TEXT_PLACEHOLDER_RE = re.compile(r"\bT\d+\|\d+:\d+\b")
_ASSET_REF_RE = re.compile(
    r"(?:(?:/\./assets/|/assets/|\./assets/|assets/))([a-f0-9]{64})\.(png|svg)",
    re.IGNORECASE,
)
_PCT_DIM_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(%|vw|vh)\s*$", re.IGNORECASE)
_PX_DIM_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:px)?\s*$", re.IGNORECASE)
_STYLE_WIDTH_RE = re.compile(r"(?:^|;)\s*width\s*:\s*([^;]+)", re.IGNORECASE)
_STYLE_HEIGHT_RE = re.compile(r"(?:^|;)\s*height\s*:\s*([^;]+)", re.IGNORECASE)

_INTERACTIVE_TAGS = frozenset({"button", "input", "textarea", "select", "a"})
_USER_TEXT_REPLACE_HINTS = ("替换文案", "修改文案", "改文案", "文案改为", "重写文案", "替换文字", "改成", "改为")


@dataclass
class MasterGoPreflightResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class _DomAuditParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._svg_depth = 0
        self.visible_text_chunks: list[str] = []
        self.interactive_count = 0
        self.text_node_count = 0
        self.img_nodes: list[dict[str, str]] = []
        self.top_svg_nodes: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t in ("script", "style", "noscript", "head", "title", "meta", "link"):
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t in _INTERACTIVE_TAGS or attr_map.get("role", "").lower() in ("button", "textbox", "link"):
            self.interactive_count += 1
        if t == "img":
            self.img_nodes.append(attr_map)
        if t == "svg":
            if self._svg_depth == 0:
                self.top_svg_nodes.append(attr_map)
            self._svg_depth += 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "head", "title", "meta", "link"):
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if t == "svg" and self._svg_depth > 0:
            self._svg_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        cleaned = " ".join((data or "").split()).strip()
        if cleaned:
            self.visible_text_chunks.append(cleaned)
            if len(cleaned) >= 2:
                self.text_node_count += 1


def _dim_covers_85pct(val: str, target_px: int) -> bool:
    if not val:
        return False
    m_pct = _PCT_DIM_RE.match(val)
    if m_pct:
        return float(m_pct.group(1)) >= 85.0
    m_px = _PX_DIM_RE.match(val)
    if m_px and target_px > 0:
        return float(m_px.group(1)) >= 0.85 * float(target_px)
    return False


def _node_covers_canvas(attrs: dict[str, str], canvas_w: int, canvas_h: int) -> bool:
    style = attrs.get("style", "")
    w_attr = attrs.get("width", "")
    h_attr = attrs.get("height", "")
    sw = _STYLE_WIDTH_RE.search(style)
    sh = _STYLE_HEIGHT_RE.search(style)
    w_val = sw.group(1).strip() if sw else w_attr
    h_val = sh.group(1).strip() if sh else h_attr
    if _dim_covers_85pct(w_val, canvas_w) and _dim_covers_85pct(h_val, canvas_h):
        return True
    # Also detect viewBox matching full canvas on a top-level <svg>
    vb = attrs.get("viewbox", "").strip()
    if vb:
        parts = re.split(r"[\s,]+", vb)
        if len(parts) == 4:
            try:
                vbw = float(parts[2])
                vbh = float(parts[3])
                if vbw >= 0.85 * canvas_w and vbh >= 0.85 * canvas_h:
                    if (not w_val and not h_val) or (_dim_covers_85pct(w_val, canvas_w) or _dim_covers_85pct(h_val, canvas_h)):
                        return True
            except ValueError:
                pass
    return False


def run_mastergo_preflight(
    bundled_html: str,
    *,
    asset_resolver: Callable[[str], Path],
    bundle_index_path: Optional[Path] = None,
    required_texts: Optional[list[str]] = None,
    reference_image_hash: Optional[str] = None,
    canvas_width: int = 1920,
    canvas_height: int = 1200,
    user_prompt: str = "",
) -> MasterGoPreflightResult:
    """
    Phase 5 hard preflight gate for MasterGo V1 runs (executed after
    `bundle_local_workspace_html()` and before `validate_html_artifact()`).
    Any violation is a hard error (never downgraded to warning).
    """
    errors: list[str] = []
    warnings: list[str] = []
    html = bundled_html or ""

    # 1. Placeholder zero-tolerance
    svg_ph = _SVG_PLACEHOLDER_RE.findall(html)
    if svg_ph:
        errors.append(f"检测到未解析的 SVG 占位符（共 {len(svg_ph)} 处，如 {svg_ph[0]}），已阻断提交。")
    txt_ph = _TEXT_PLACEHOLDER_RE.findall(html)
    if txt_ph:
        errors.append(f"检测到未解析的文本占位符（共 {len(txt_ph)} 处，如 {txt_ph[0]}），已阻断提交。")

    # 2. Hard asset existence, readability, non-empty, ext match, and reference_image_hash ban
    clean_ref_hash = (reference_image_hash or "").strip().lower()
    seen_refs: set[tuple[str, str]] = set()
    for m in _ASSET_REF_RE.finditer(html):
        h = m.group(1).lower()
        ext = m.group(2).lower()
        if (h, ext) in seen_refs:
            continue
        seen_refs.add((h, ext))

        if clean_ref_hash and h == clean_ref_hash:
            errors.append(
                f"禁止将设计稿参考截图（./assets/{h}.{ext}）直接作为业务图片嵌入 HTML。"
            )
            continue

        try:
            resolved = asset_resolver(h)
        except Exception as exc:
            errors.append(f"引用的资产 ./assets/{h}.{ext} 路径解析失败或越权：{exc}")
            continue

        if not resolved.exists() or not resolved.is_file():
            errors.append(f"引用的资产 ./assets/{h}.{ext} 在项目资产区不存在。")
            continue
        try:
            size = resolved.stat().st_size
            if size <= 0:
                errors.append(f"引用的资产 ./assets/{h}.{ext} 文件为空。")
                continue
            with resolved.open("rb") as fp:
                fp.read(16)
        except OSError as exc:
            errors.append(f"引用的资产 ./assets/{h}.{ext} 不可读取：{exc}")
            continue

        actual_ext = resolved.suffix.lstrip(".").lower()
        if actual_ext != ext:
            errors.append(
                f"引用的资产 ./assets/{h}.{ext} 扩展名不匹配（磁盘实际为 .{actual_ext}）。"
            )

    # 3. Anti-whole-page-dead-image cheat
    parser = _DomAuditParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass

    low_semantic_dom = parser.interactive_count <= 1 and parser.text_node_count <= 2
    if low_semantic_dom:
        if len(parser.img_nodes) == 1 and _node_covers_canvas(parser.img_nodes[0], canvas_width, canvas_height):
            errors.append("检测到整页单张 <img> 死图替代可编辑界面结构，已阻断提交。")
        elif len(parser.top_svg_nodes) == 1 and _node_covers_canvas(
            parser.top_svg_nodes[0], canvas_width, canvas_height
        ):
            errors.append("检测到单一顶层 <svg> 死图替代可编辑界面结构，已阻断提交。")

    # 4. Key text coverage check
    req_texts = list(required_texts or [])
    if not req_texts and bundle_index_path and bundle_index_path.exists():
        try:
            idx_data = json.loads(bundle_index_path.read_text(encoding="utf-8"))
            if isinstance(idx_data, dict) and isinstance(idx_data.get("required_texts"), list):
                req_texts = [str(t).strip() for t in idx_data["required_texts"] if str(t).strip()]
        except Exception:
            pass

    if len(req_texts) >= 6:
        visible_joined = " ".join(parser.visible_text_chunks)
        visible_compact = re.sub(r"\s+", "", visible_joined)
        matched = 0
        for item in req_texts:
            item_compact = re.sub(r"\s+", "", item)
            if item_compact and item_compact in visible_compact:
                matched += 1
        coverage = matched / float(len(req_texts))
        user_asked_rewrite = any(k in (user_prompt or "") for k in _USER_TEXT_REPLACE_HINTS)
        threshold = 0.30 if user_asked_rewrite else 0.50
        if coverage < threshold:
            errors.append(
                f"关键业务文案覆盖率过低（{matched}/{len(req_texts)} = {coverage * 100:.0f}%，低于阈值 {int(threshold * 100)}%），已阻断提交。"
            )

    return MasterGoPreflightResult(ok=len(errors) == 0, errors=errors, warnings=warnings)
