"""Render and evaluate visual reconstruction candidates."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import httpx
import numpy as np
from PIL import Image, ImageDraw

from app.harness import DEFAULT_FIDELITY_TARGET, UsageStats, resolve_model_profile
from app.llm_gateway import (
    extract_anthropic_text,
    extract_chat_completion_text,
    gateway_error,
    is_openai_chat,
    normalize_messages_endpoint,
    strip_json_fences,
)
from app.llm_gateway import post_gateway_messages as _post_gateway_messages
from app.sanitizer import sanitize_text

logger = logging.getLogger(__name__)

# Protect single-worker FastAPI event loop & memory from unbounded concurrent Chromium launches.
_RENDER_SEMAPHORE = asyncio.Semaphore(2)
_CRITIC_MAX_EDGE = 1568

_WINDOWS_BROWSER_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def discover_chromium_executable() -> Optional[str]:
    """Locate system Chromium/Chrome/Edge across Linux/Docker and Windows."""
    env_bin = (os.getenv("CHROMIUM_EXECUTABLE_PATH") or "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        found = shutil.which(name)
        if found:
            return found
    for win_path in _WINDOWS_BROWSER_CANDIDATES:
        if Path(win_path).is_file():
            return win_path
    return None


def _rgb_to_hex(rgb: tuple[int, int, int] | np.ndarray) -> str:
    r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
    return f"#{r:02x}{g:02x}{b:02x}"


# ---------------------------------------------------------------------------
# 1. Deterministic Visual Design Spec Extractor (Pillow + NumPy, <150ms)
# ---------------------------------------------------------------------------
def extract_rich_design_spec(
    ref_png_path: Path,
    *,
    viewport_w: int = 1920,
    viewport_h: int = 1200,
    elements: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """
    Deterministically extract exact layout geometry, dominant/accent hex palettes,
    structural band dimensions, and per-element sampled colors from the reference PNG.
    """
    try:
        with Image.open(ref_png_path) as im:
            rgb = im.convert("RGB")
            orig_w, orig_h = rgb.size
            # Analyze on a crisp half-res buffer (960x600) for 2px band precision & noise resilience
            small_w = 960
            small_h = max(200, int(round(960 * (orig_h / max(1, orig_w)))))
            small = rgb.resize((small_w, small_h), Image.Resampling.BILINEAR)
            arr = np.asarray(small, dtype=np.float32)
            full_arr = np.asarray(rgb, dtype=np.float32)
    except Exception as exc:
        logger.warning("extract_rich_design_spec failed: %s", exc)
        return {}

    # 1. Dominant & accent theme palette via quantized histogram + exact per-bucket median RGB
    flat_rgb = arr.reshape(-1, 3)
    q = (flat_rgb // 12).astype(np.int32)
    keys = q[:, 0] * 10000 + q[:, 1] * 100 + q[:, 2]
    uniq, counts = np.unique(keys, return_counts=True)
    order = np.argsort(-counts)
    total_px = float(arr.shape[0] * arr.shape[1])

    dominant_palette: list[dict[str, Any]] = []
    accent_palette: list[dict[str, Any]] = []
    for idx in order[:40]:
        k = int(uniq[idx])
        c = int(counts[idx])
        pct = round(100.0 * c / total_px, 1)
        bucket_px = flat_rgb[keys == k]
        med = np.median(bucket_px, axis=0) if len(bucket_px) else np.array([0.0, 0.0, 0.0])
        r, g, b = int(round(med[0])), int(round(med[1])), int(round(med[2]))
        hx = _rgb_to_hex((r, g, b))
        mx, mn = max(r, g, b), min(r, g, b)
        sat = (mx - mn) / float(mx) if mx > 15 else 0.0
        if len(dominant_palette) < 8 and pct >= 0.8:
            dominant_palette.append({"hex": hx, "pct": pct})
        if len(accent_palette) < 6 and sat >= 0.35 and mx >= 80 and pct >= 0.15:
            accent_palette.append({"hex": hx, "pct": pct})

    # 2. Detect structural bands (top header, bottom bar, left sidebar, right panel)
    row_means = arr.mean(axis=1)  # (H, 3)
    col_means = arr.mean(axis=0)  # (W, 3)
    row_diffs = np.linalg.norm(np.diff(row_means, axis=0), axis=1)
    col_diffs = np.linalg.norm(np.diff(col_means, axis=0), axis=1)

    def _find_band(diffs: np.ndarray, lo_frac: float, hi_frac: float, total_len: int, target_len: int) -> Optional[int]:
        lo = max(1, int(total_len * lo_frac))
        hi = min(len(diffs) - 1, int(total_len * hi_frac))
        if hi <= lo:
            return None
        seg = diffs[lo:hi]
        peak_i = int(np.argmax(seg))
        if float(seg[peak_i]) < 8.0:
            return None
        return int(round((lo + peak_i + 1) / float(total_len) * target_len))

    top_bar_h = _find_band(row_diffs, 0.025, 0.12, small_h, viewport_h)
    bottom_bar_y = _find_band(row_diffs, 0.86, 0.975, small_h, viewport_h)
    left_rail_w = _find_band(col_diffs, 0.03, 0.28, small_w, viewport_w)
    right_panel_x = _find_band(col_diffs, 0.68, 0.95, small_w, viewport_w)

    def _region_median_hex(x0f: float, y0f: float, x1f: float, y1f: float) -> str:
        x0 = max(0, min(small_w - 1, int(small_w * x0f)))
        x1 = max(x0 + 1, min(small_w, int(small_w * x1f)))
        y0 = max(0, min(small_h - 1, int(small_h * y0f)))
        y1 = max(y0 + 1, min(small_h, int(small_h * y1f)))
        med = np.median(arr[y0:y1, x0:x1].reshape(-1, 3), axis=0)
        return _rgb_to_hex(med)

    bands: dict[str, Any] = {
        "top_strip_hex": _region_median_hex(0.05, 0.0, 0.95, 0.045),
        "left_strip_hex": _region_median_hex(0.0, 0.15, 0.14, 0.85),
        "center_bg_hex": _region_median_hex(0.25, 0.25, 0.75, 0.75),
        "right_strip_hex": _region_median_hex(0.84, 0.15, 1.0, 0.85),
        "bottom_strip_hex": _region_median_hex(0.05, 0.94, 0.95, 1.0),
    }
    if top_bar_h:
        bands["estimated_top_bar_height_px"] = top_bar_h
    if bottom_bar_y:
        bands["estimated_bottom_bar_height_px"] = max(0, viewport_h - bottom_bar_y)
    if left_rail_w:
        bands["estimated_left_panel_width_px"] = left_rail_w
    if right_panel_x:
        bands["estimated_right_panel_width_px"] = max(0, viewport_w - right_panel_x)

    # 3. 4x3 coarse background grid hex summary for spatial color grounding
    grid_colors: list[str] = []
    for r in range(3):
        row_cells = []
        for c in range(4):
            row_cells.append(_region_median_hex(c * 0.25, r / 3.0, (c + 1) * 0.25, (r + 1) / 3.0))
        grid_colors.append(" | ".join(row_cells))

    # 4. Detect main foreground window / modal bounding box & strong vertical splits (for exact R1 layout)
    # Compare against outer edge border color to locate centered modals (e.g. dark canvas + light modal)
    border_px = np.concatenate([arr[0, :], arr[-1, :], arr[:, 0], arr[:, -1]], axis=0)
    edge_bg = np.median(border_px, axis=0)
    fg_mask = np.abs(arr - edge_bg).mean(axis=2) > 22.0
    # Exclude top bar (top 8%) when locating main content window
    body_y0 = int(small_h * 0.08)
    body_fg = fg_mask[body_y0:, :]
    fg_frac = float(body_fg.mean())
    detected_main_window_px: Optional[dict[str, int]] = None
    if 0.15 <= fg_frac <= 0.82:
        row_fg = body_fg.mean(axis=1) > 0.12
        col_fg = body_fg.mean(axis=0) > 0.12
        if row_fg.any() and col_fg.any():
            ry1 = int(np.argmax(row_fg)) + body_y0
            ry2 = small_h - 1 - int(np.argmax(row_fg[::-1]))
            cx1 = int(np.argmax(col_fg))
            cx2 = small_w - 1 - int(np.argmax(col_fg[::-1]))
            if (cx2 - cx1) > small_w * 0.25 and (ry2 - ry1) > small_h * 0.25:
                mx = int(round(cx1 / float(small_w) * viewport_w))
                my = int(round(ry1 / float(small_h) * viewport_h))
                mw = int(round((cx2 - cx1 + 1) / float(small_w) * viewport_w))
                mh = int(round((ry2 - ry1 + 1) / float(small_h) * viewport_h))
                detected_main_window_px = {"x": mx, "y": my, "w": mw, "h": mh}
                bands["detected_main_window_px"] = detected_main_window_px

    # 5. Exact target pixel bboxes & local fill/edge colors for mounted elements
    element_specs: list[dict[str, Any]] = []
    for el in elements or []:
        bbox_rel = el.get("bbox_rel")
        if not isinstance(bbox_rel, dict):
            continue
        try:
            xp = float(bbox_rel.get("x_pct", 0.0))
            yp = float(bbox_rel.get("y_pct", 0.0))
            wp = float(bbox_rel.get("w_pct", 0.0))
            hp = float(bbox_rel.get("h_pct", 0.0))
        except (TypeError, ValueError):
            continue
        if wp <= 0 or hp <= 0:
            continue
        px_x = int(round(xp / 100.0 * viewport_w))
        px_y = int(round(yp / 100.0 * viewport_h))
        px_w = max(4, int(round(wp / 100.0 * viewport_w)))
        px_h = max(4, int(round(hp / 100.0 * viewport_h)))

        ox0 = max(0, min(orig_w - 1, int(round(xp / 100.0 * orig_w))))
        oy0 = max(0, min(orig_h - 1, int(round(yp / 100.0 * orig_h))))
        ox1 = max(ox0 + 1, min(orig_w, int(round((xp + wp) / 100.0 * orig_w))))
        oy1 = max(oy0 + 1, min(orig_h, int(round((yp + hp) / 100.0 * orig_h))))
        patch = full_arr[oy0:oy1, ox0:ox1]
        bg_med = np.median(patch.reshape(-1, 3), axis=0)
        border_strip = np.concatenate([patch[0, :], patch[-1, :], patch[:, 0], patch[:, -1]], axis=0)
        border_med = np.median(border_strip, axis=0)

        element_specs.append(
            {
                "element_id": el.get("element_id"),
                "instance_id": el.get("instance_id"),
                "name": el.get("name"),
                "element_kind": el.get("element_kind"),
                "bbox_px": {"x": px_x, "y": px_y, "w": px_w, "h": px_h},
                "fill_hex": _rgb_to_hex(bg_med),
                "border_hex": _rgb_to_hex(border_med),
            }
        )

    # 6. Full-resolution deterministic CV "Reverse MasterGo Inspector" blueprint
    cv_blueprint: dict[str, Any] = {}
    try:
        from app.rendering.cv_inspector import extract_cv_layout_blueprint

        cv_blueprint = extract_cv_layout_blueprint(
            ref_png_path,
            viewport_w=viewport_w,
            viewport_h=viewport_h,
            top_bar_h=top_bar_h,
        )
    except Exception as cv_exc:
        logger.debug("extract_cv_layout_blueprint skipped: %s", cv_exc)

    return {
        "orig_width": orig_w,
        "orig_height": orig_h,
        "target_viewport": {"width": viewport_w, "height": viewport_h},
        "dominant_palette": dominant_palette,
        "accent_palette": accent_palette,
        "structural_bands": bands,
        "coarse_color_grid_3x4": grid_colors,
        "element_specs": element_specs,
        "cv_blueprint": cv_blueprint,
    }


def render_coordinate_ruler_image(
    ref_png_path: Path,
    out_png_path: Path,
    *,
    viewport_w: int = 1920,
    viewport_h: int = 1200,
    max_edge: int = 1568,
) -> Optional[Path]:
    """
    Generate a pixel-ruler annotated copy of the reference design (subtle 100px tick marks
    on outer margins + faint 200px dashed gridlines) so VLMs can read exact target px coordinates
    instead of eyeballing layout offsets.
    """
    try:
        with Image.open(ref_png_path) as im:
            rgb = im.convert("RGBA")
            w, h = rgb.size
            if max(w, h) > max_edge:
                scale = max_edge / float(max(w, h))
                nw = max(1, int(round(w * scale)))
                nh = max(1, int(round(h * scale)))
                rgb = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
            else:
                nw, nh = w, h

            overlay = Image.new("RGBA", (nw, nh), (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            sx = nw / float(viewport_w)
            sy = nh / float(viewport_h)

            # Faint 200px alignment gridlines (very low alpha so UI stays crisp)
            for gx in range(200, viewport_w, 200):
                px = int(round(gx * sx))
                draw.line([(px, 0), (px, nh)], fill=(0, 190, 255, 42), width=1)
            for gy in range(200, viewport_h, 200):
                py = int(round(gy * sy))
                draw.line([(0, py), (nw, py)], fill=(0, 190, 255, 42), width=1)

            # Crisp 100px ticks & numeric px labels along top & left edges
            for gx in range(100, viewport_w, 100):
                px = int(round(gx * sx))
                is_major = gx % 200 == 0
                tick_h = 10 if is_major else 6
                draw.line([(px, 0), (px, tick_h)], fill=(0, 210, 255, 210), width=1)
                if is_major:
                    draw.rectangle((px - 18, 2, px + 18, 14), fill=(15, 23, 42, 185))
                    draw.text((px - 14, 3), str(gx), fill=(56, 232, 255, 255))
            for gy in range(100, viewport_h, 100):
                py = int(round(gy * sy))
                is_major = gy % 200 == 0
                tick_w = 10 if is_major else 6
                draw.line([(0, py), (tick_w, py)], fill=(0, 210, 255, 210), width=1)
                if is_major:
                    draw.rectangle((2, py - 6, 36, py + 6), fill=(15, 23, 42, 185))
                    draw.text((5, py - 5), str(gy), fill=(56, 232, 255, 255))

            merged = Image.alpha_composite(rgb, overlay).convert("RGB")
            out_png_path.parent.mkdir(parents=True, exist_ok=True)
            merged.save(out_png_path, format="PNG", compress_level=6)
            return out_png_path
    except Exception as exc:
        logger.warning("render_coordinate_ruler_image failed: %s", exc)
        return None


# ---------------------------------------------------------------------------
# 2. Tier 1: Async Playwright Render & Deterministic Hard Constraint Audit
# ---------------------------------------------------------------------------
@dataclass
class RenderAuditResult:
    available: bool = True
    error: str = ""
    render_ms: int = 0
    viewport_w: int = 1920
    viewport_h: int = 1200
    scroll_width: int = 0
    scroll_height: int = 0
    overflow_x: bool = False
    overflow_y: bool = False
    broken_images: int = 0
    console_errors: list[str] = field(default_factory=list)
    missing_texture_hashes: list[str] = field(default_factory=list)
    invisible_texture_count: int = 0
    offscreen_control_count: int = 0
    control_count: int = 0
    visible_text_len: int = 0
    rendered_elements: list[dict[str, Any]] = field(default_factory=list)
    dom_control_rects: list[dict[str, Any]] = field(default_factory=list)
    out_png: Optional[str] = None
    layout_issues: list[dict[str, Any]] = field(default_factory=list)

    @property
    def hard_constraints_ok(self) -> bool:
        if not self.available:
            return False
        return (
            not self.overflow_x
            and not self.overflow_y
            and self.broken_images == 0
            and len(self.console_errors) == 0
            and len(self.missing_texture_hashes) == 0
            and self.invisible_texture_count == 0
            and self.offscreen_control_count == 0
            and self.visible_text_len >= 10
        )

    def hard_error_list(self) -> list[str]:
        if not self.available:
            return [self.error or "渲染不可用，未验证硬约束"]
        errs: list[str] = []
        if self.overflow_x:
            errs.append(f"横向视口溢出：scrollWidth={self.scroll_width}px > {self.viewport_w}px")
        if self.overflow_y:
            errs.append(f"纵向视口溢出：scrollHeight={self.scroll_height}px > {self.viewport_h}px")
        if self.broken_images > 0:
            errs.append(f"存在 {self.broken_images} 张破损图片（naturalWidth===0）")
        if self.missing_texture_hashes:
            short = ", ".join(h[:12] for h in self.missing_texture_hashes[:8])
            errs.append(f"漏贴 {len(self.missing_texture_hashes)} 个必需 [贴图] 资产（./assets/<hash>）：{short}")
        if self.offscreen_control_count:
            errs.append(f"{self.offscreen_control_count} 个控件完全在视口外，检查绝对定位是否重复加上父容器坐标")
        if self.invisible_texture_count > 0:
            errs.append(f"存在 {self.invisible_texture_count} 个 [贴图] 未在视口内可见渲染")
        if self.console_errors:
            errs.append(f"存在 {len(self.console_errors)} 条运行时 JS 报错：{self.console_errors[0][:140]}")
        if self.visible_text_len < 10:
            errs.append("页面可见文本几乎为空，疑似白屏或脚本未渲染")
        return errs

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "error": self.error,
            "render_ms": self.render_ms,
            "viewport": f"{self.viewport_w}x{self.viewport_h}",
            "scroll_width": self.scroll_width,
            "scroll_height": self.scroll_height,
            "overflow_x": self.overflow_x,
            "overflow_y": self.overflow_y,
            "broken_images": self.broken_images,
            "console_errors": self.console_errors,
            "missing_texture_hashes": self.missing_texture_hashes,
            "invisible_texture_count": self.invisible_texture_count,
            "offscreen_control_count": self.offscreen_control_count,
            "control_count": self.control_count,
            "visible_text_len": self.visible_text_len,
            "hard_constraints_ok": self.hard_constraints_ok,
            "hard_errors": self.hard_error_list(),
            "layout_issues": self.layout_issues,
        }


async def render_html_to_png_and_metrics(
    inlined_html: str,
    out_png: Path,
    *,
    viewport_w: int = 1920,
    viewport_h: int = 1200,
    required_texture_hashes: Optional[list[str]] = None,
    raw_html_for_texture_check: str = "",
    layer_measurement=None,
) -> RenderAuditResult:
    """
    Render inlined HTML at exact `viewport_w x viewport_h` via headless Chromium (async_playwright),
    save screenshot to `out_png`, and collect deterministic DOM hard constraints.
    Never raises unhandled exceptions; returns `available=False` on environment absence.
    """
    req_hashes = [h.strip().lower() for h in (required_texture_hashes or []) if h and h.strip()]
    source_html = raw_html_for_texture_check or inlined_html
    missing_hashes = [
        h
        for h in req_hashes
        if not re.search(rf"assets/{re.escape(h)}\.(?:png|svg)", source_html, re.IGNORECASE)
    ]

    try:
        from playwright.async_api import async_playwright
    except Exception as exc:
        return RenderAuditResult(
            available=False,
            error=f"Playwright 未安装，跳过渲染质检: {sanitize_text(str(exc), 160)}",
            viewport_w=viewport_w,
            viewport_h=viewport_h,
            missing_texture_hashes=missing_hashes,
        )

    chrome_bin = discover_chromium_executable()
    console_errors: list[str] = []
    t0 = time.monotonic()

    async with _RENDER_SEMAPHORE:
        browser = None
        try:
            async with async_playwright() as pw:
                launch_kwargs: dict[str, Any] = {
                    "headless": True,
                    "args": ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
                }
                if chrome_bin:
                    launch_kwargs["executable_path"] = chrome_bin
                browser = await pw.chromium.launch(**launch_kwargs)
                context = await browser.new_context(
                    viewport={"width": viewport_w, "height": viewport_h},
                    device_scale_factor=1,
                )
                page = await context.new_page()
                page.on(
                    "console",
                    lambda msg: console_errors.append(sanitize_text(msg.text, 240))
                    if msg.type == "error" and len(console_errors) < 5
                    else None,
                )
                page.on(
                    "pageerror",
                    lambda err: console_errors.append(sanitize_text(str(err), 240))
                    if len(console_errors) < 5
                    else None,
                )

                await page.set_content(inlined_html, wait_until="load", timeout=20000)
                await page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
                await page.wait_for_timeout(150)

                dom_stats = await page.evaluate(
                    """() => {
                        const docEl = document.documentElement;
                        const imgs = Array.from(document.images);
                        const brokenImgs = imgs.filter(i => !i.complete || i.naturalWidth === 0).length;
                        const textureEls = Array.from(document.querySelectorAll('img[data-pf-role="texture"]'));
                        const hiddenTextures = textureEls.filter(el => {
                            const r = el.getBoundingClientRect();
                            const visibleWidth = Math.min(innerWidth, r.right) - Math.max(0, r.left);
                            const visibleHeight = Math.min(innerHeight, r.bottom) - Math.max(0, r.top);
                            return visibleWidth < 2 || visibleHeight < 2 ||
                                !el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
                        });
                        const invisibleTextures = hiddenTextures.length;
                        const describe = el => (el.tagName.toLowerCase() +
                            (el.id ? '#' + el.id : '') + Array.from(el.classList, c => '.' + c).join('')).slice(0, 90);
                        const layoutIssues = [];
                        const observe = (el, reason) => {
                            const r = el.getBoundingClientRect();
                            const parent = el.offsetParent;
                            const p = parent?.getBoundingClientRect();
                            layoutIssues.push({
                                reason, element: describe(el), box: [r.x,r.y,r.width,r.height].map(Math.round),
                                offsetParent: parent ? describe(parent) : null,
                                parentOrigin: p ? [Math.round(p.x),Math.round(p.y)] : null,
                                localOffset: [el.offsetLeft,el.offsetTop]
                            });
                        };
                        for (const el of hiddenTextures.slice(0,8)) observe(el, '贴图不可见');
                        const overflowX = Math.max(docEl.scrollWidth,document.body.scrollWidth) > innerWidth + 4;
                        const overflowY = Math.max(docEl.scrollHeight,document.body.scrollHeight) > innerHeight + 4;
                        if (overflowX || overflowY) {
                            for (const el of document.body.querySelectorAll('*')) {
                                if (layoutIssues.length >= 12) break;
                                const r = el.getBoundingClientRect();
                                if (r.width && r.height && !hiddenTextures.includes(el) &&
                                    ((overflowX && r.right > innerWidth + 4) ||
                                     (overflowY && r.bottom > innerHeight + 4))) observe(el, '越界候选');
                            }
                        }
                        const controlNodes = document.querySelectorAll(
                            'button, input, textarea, select, [role="button"], [data-pf-role="button"], [data-pf-role="textbox"]'
                        );
                        const controls = controlNodes.length;
                        const offscreen = Array.from(controlNodes).filter(el=>{
                            const r=el.getBoundingClientRect();
                            return r.width>2 && r.height>2 && el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})
                                && (r.left>=innerWidth || r.top>=innerHeight || r.right<=0 || r.bottom<=0);
                        }).length;
                        const textLen = (document.body && document.body.innerText ? document.body.innerText.trim().length : 0);
                        const tracked = Array.from(document.querySelectorAll('[data-pf-component], [data-pf-role]'))
                            .slice(0, 60)
                            .map(el => {
                                const r = el.getBoundingClientRect();
                                return {
                                    comp: el.getAttribute('data-pf-component') || '',
                                    role: el.getAttribute('data-pf-role') || el.tagName.toLowerCase(),
                                    x: Math.round(r.x),
                                    y: Math.round(r.y),
                                    w: Math.round(r.width),
                                    h: Math.round(r.height),
                                };
                            });
                        const layoutNodes = Array.from(
                            document.querySelectorAll('header, nav, aside, main, section, footer, img[data-pf-role="texture"]')
                        ).slice(0, 18).map(el => {
                            const r = el.getBoundingClientRect();
                            const cls = (typeof el.className === 'string' && el.className.trim())
                                ? '.' + el.className.trim().split(/\\s+/)[0]
                                : '';
                            return {
                                tag: el.tagName.toLowerCase() + cls,
                                x: Math.round(r.x),
                                y: Math.round(r.y),
                                w: Math.round(r.width),
                                h: Math.round(r.height),
                            };
                        }).filter(n => n.w >= 20 && n.h >= 20);
                        const controlRects = Array.from(
                            document.querySelectorAll(
                                'button, input, select, textarea, header, nav, aside, section, [data-pf-component], [role="button"], li, tr'
                            )
                        ).slice(0, 120).map(el => {
                            const r = el.getBoundingClientRect();
                            const cls = (typeof el.className === 'string' && el.className.trim())
                                ? '.' + el.className.trim().split(/\\s+/)[0]
                                : '';
                            const idAttr = el.id ? '#' + el.id : '';
                            const txt = (el.value || el.innerText || el.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ').slice(0, 24);
                            return {
                                tag: el.tagName.toLowerCase() + idAttr + cls,
                                text: txt,
                                x: Math.round(r.x),
                                y: Math.round(r.y),
                                w: Math.round(r.width),
                                h: Math.round(r.height),
                            };
                        }).filter(n => n.w >= 20 && n.h >= 18);
                        return {
                            scrollWidth: Math.max(docEl.scrollWidth, document.body ? document.body.scrollWidth : 0),
                            scrollHeight: Math.max(docEl.scrollHeight, document.body ? document.body.scrollHeight : 0),
                            brokenImgs,
                            invisibleTextures,
                            layoutIssues,
                            offscreen,
                            controls,
                            textLen,
                            tracked,
                            layoutNodes,
                            controlRects,
                        };
                    }"""
                )

                out_png.parent.mkdir(parents=True, exist_ok=True)
                await page.screenshot(path=str(out_png), full_page=False)
                if layer_measurement is not None:
                    graph,measured=layer_measurement
                    if graph is not None:
                        try:
                            from app.layers.layer_compiler import capture
                            measured.extend(await asyncio.wait_for(capture(page,graph),timeout=3))
                        except Exception:
                            import logging
                            logging.getLogger(__name__).warning("Layer measurements unavailable")
                await context.close()
                await browser.close()
                browser = None
        except Exception as exc:
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass
            return RenderAuditResult(
                available=False,
                error=f"无头浏览器渲染失败，自动降级: {sanitize_text(str(exc), 200)}",
                viewport_w=viewport_w,
                viewport_h=viewport_h,
                missing_texture_hashes=missing_hashes,
            )

    sw = int(dom_stats.get("scrollWidth") or 0)
    sh = int(dom_stats.get("scrollHeight") or 0)
    return RenderAuditResult(
        available=True,
        render_ms=int((time.monotonic() - t0) * 1000),
        viewport_w=viewport_w,
        viewport_h=viewport_h,
        scroll_width=sw,
        scroll_height=sh,
        overflow_x=sw > viewport_w + 4,
        overflow_y=sh > viewport_h + 4,
        broken_images=int(dom_stats.get("brokenImgs") or 0),
        console_errors=console_errors,
        missing_texture_hashes=missing_hashes,
        invisible_texture_count=int(dom_stats.get("invisibleTextures") or 0),
        offscreen_control_count=int(dom_stats.get("offscreen") or 0),
        control_count=int(dom_stats.get("controls") or 0),
        visible_text_len=int(dom_stats.get("textLen") or 0),
        layout_issues=list(dom_stats.get("layoutIssues") or []),
        rendered_elements=list(dom_stats.get("layoutNodes") or dom_stats.get("tracked") or []),
        dom_control_rects=list(dom_stats.get("controlRects") or []),
        out_png=str(out_png),
    )


# ---------------------------------------------------------------------------
# 3. Tier 2: Deterministic Pixel-Level Fidelity & 6x4 Grid Diff Heatmap
# ---------------------------------------------------------------------------
@dataclass
class PixelFidelityResult:
    available: bool = True
    pixel_score: float = 0.0
    ssim_score: float = 0.0
    color_sim: float = 0.0
    edge_sim: float = 0.0
    mae_rgb: float = 255.0
    worst_zones: list[dict[str, Any]] = field(default_factory=list)
    diff_png: Optional[str] = None
    content_box: Optional[list[int]] = None
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "pixel_score": round(self.pixel_score, 1),
            "ssim_score": round(self.ssim_score, 1),
            "color_sim": round(self.color_sim, 1),
            "edge_sim": round(self.edge_sim, 1),
            "mae_rgb": round(self.mae_rgb, 2),
            "worst_zones": self.worst_zones,
            "diff_png": self.diff_png,
            "content_box": self.content_box,
            "error": self.error,
        }


def _box_mean_2d(arr: np.ndarray, k: int = 9) -> np.ndarray:
    """Fast O(N) 2D box filter via float64 summed-area table (zero catastrophic cancellation)."""
    arr64 = np.asarray(arr, dtype=np.float64)
    pad = k // 2
    padded = np.pad(arr64, ((pad, pad), (pad, pad)), mode="edge")
    cs = np.cumsum(np.cumsum(padded, axis=0), axis=1)
    cs = np.pad(cs, ((1, 0), (1, 0)), mode="constant", constant_values=0.0)
    h, w = arr64.shape
    total = cs[k : k + h, k : k + w] - cs[0:h, k : k + w] - cs[k : k + h, 0:w] + cs[0:h, 0:w]
    return total / float(k * k)


def _compute_ssim_map(gray1: np.ndarray, gray2: np.ndarray) -> np.ndarray:
    # Add standard sRGB display viewing-flare floor (+16) so visually indistinguishable
    # pure-black differences (#000000 vs #040404) do not trigger the mu=0 singularity,
    # while keeping full sensitivity to real structural and luminance mismatches.
    g1 = np.asarray(gray1, dtype=np.float64) + 16.0
    g2 = np.asarray(gray2, dtype=np.float64) + 16.0
    c1 = (0.01 * 271.0) ** 2
    c2 = (0.03 * 271.0) ** 2
    mu1 = _box_mean_2d(g1, 9)
    mu2 = _box_mean_2d(g2, 9)
    mu1_sq = mu1 * mu1
    mu2_sq = mu2 * mu2
    mu1_mu2 = mu1 * mu2
    sigma1_sq = np.maximum(0.0, _box_mean_2d(g1 * g1, 9) - mu1_sq)
    sigma2_sq = np.maximum(0.0, _box_mean_2d(g2 * g2, 9) - mu2_sq)
    sigma12 = _box_mean_2d(g1 * g2, 9) - mu1_mu2
    num = (2.0 * mu1_mu2 + c1) * (2.0 * sigma12 + c2)
    den = (mu1_sq + mu2_sq + c1) * (sigma1_sq + sigma2_sq + c2)
    return np.clip(num / np.maximum(den, 1e-9), 0.0, 1.0)


def _sobel_mag(gray: np.ndarray) -> np.ndarray:
    gx = (
        -gray[:-2, :-2] + gray[:-2, 2:]
        - 2.0 * gray[1:-1, :-2] + 2.0 * gray[1:-1, 2:]
        - gray[2:, :-2] + gray[2:, 2:]
    )
    gy = (
        -gray[:-2, :-2] - 2.0 * gray[:-2, 1:-1] - gray[:-2, 2:]
        + gray[2:, :-2] + 2.0 * gray[2:, 1:-1] + gray[2:, 2:]
    )
    return np.hypot(gx, gy)


def _estimate_zone_shift_px(
    e_ref: np.ndarray,
    e_ren: np.ndarray,
    *,
    scale_x: float,
    scale_y: float,
    max_shift_eval: int = 24,
) -> Optional[dict[str, int]]:
    """
    Estimate the dominant signed pixel shift needed to align `e_ren` onto `e_ref`
    using 2D FFT cross-correlation on Sobel edge maps.
    Positive `move_x_px` means rendered content is too far LEFT (shift RIGHT by +move_x_px).
    Positive `move_y_px` means rendered content is too far UP (shift DOWN by +move_y_px).
    """
    h, w = e_ref.shape
    if h < 32 or w < 32:
        return None
    r0 = e_ref.astype(np.float64) - float(e_ref.mean())
    t0 = e_ren.astype(np.float64) - float(e_ren.mean())
    r_std = float(r0.std())
    t_std = float(t0.std())
    if r_std < 1e-4 or t_std < 1e-4:
        return None
    cc = np.fft.ifft2(np.fft.fft2(r0) * np.conj(np.fft.fft2(t0))).real
    # Restrict search window to realistic UI offsets [-max_shift_eval, +max_shift_eval]
    ms_y = min(max_shift_eval, h // 4)
    ms_x = min(max_shift_eval, w // 4)
    best_val = -1e18
    best_sy, best_sx = 0, 0
    zero_val = float(cc[0, 0])
    for sy in range(-ms_y, ms_y + 1):
        row = cc[sy % h]
        for sx in range(-ms_x, ms_x + 1):
            v = float(row[sx % w])
            if v > best_val:
                best_val = v
                best_sy, best_sx = sy, sx
    # Only report shift when peak is meaningfully sharper than unshifted correlation
    if (best_sx == 0 and best_sy == 0) or best_val <= max(zero_val * 1.15, 0.0):
        return None
    mx = int(round(best_sx * scale_x))
    my = int(round(best_sy * scale_y))
    if abs(mx) < 3 and abs(my) < 3:
        return None
    return {"move_x_px": mx, "move_y_px": my}


def compute_pixel_fidelity(
    ref_png: Path,
    rendered_png: Path,
    diff_out_png: Optional[Path] = None,
    *,
    viewport_w: int = 1920,
    viewport_h: int = 1200,
    grid_cols: int = 6,
    grid_rows: int = 4,
    content_box: Optional[list[int]] = None,
) -> PixelFidelityResult:
    """
    Compare reference PNG vs rendered PNG deterministically using SSIM, perceptual RGB similarity,
    and blurred structural edge alignment, plus 6x4 zone diagnostics and a visual Diff Heatmap.
    """
    try:
        with Image.open(ref_png) as im_ref, Image.open(rendered_png) as im_ren:
            ref_rgb = im_ref.convert("RGB")
            ren_rgb = im_ren.convert("RGB")
            canvas_size = (viewport_w, viewport_h)
            left = top = 0
            if ren_rgb.size != canvas_size:
                ren_rgb = ren_rgb.resize(canvas_size, Image.Resampling.LANCZOS)
            if ref_rgb.size != canvas_size:
                # The offline checker supplies the original PNG, not the mounted copy.
                sw, sh = ref_rgb.size
                scale = min(viewport_w / sw, viewport_h / sh)
                cw, ch = max(1, round(sw*scale)), max(1, round(sh*scale))
                left, top = (viewport_w-cw)//2, (viewport_h-ch)//2
                content_box = [left, top, left+cw, top+ch]
                ref_rgb = ref_rgb.resize((cw, ch), Image.Resampling.LANCZOS)
            if content_box:
                left, top, right, bottom = content_box
                if not (0 <= left < right <= viewport_w and 0 <= top < bottom <= viewport_h):
                    raise ValueError("invalid canvas content box")
                if ref_rgb.size == canvas_size:
                    ref_rgb = ref_rgb.crop(content_box)
                ren_rgb = ren_rgb.crop(content_box)
                viewport_w, viewport_h = right-left, bottom-top

            # Evaluate at 960x600 (exact 1/2 scale) for ~4x speed while preserving all UI geometry
            ew, eh = max(320, viewport_w // 2), max(200, viewport_h // 2)
            ref_eval = ref_rgb.resize((ew, eh), Image.Resampling.BILINEAR)
            ren_eval = ren_rgb.resize((ew, eh), Image.Resampling.BILINEAR)

            a_ref = np.asarray(ref_eval, dtype=np.float32)
            a_ren = np.asarray(ren_eval, dtype=np.float32)
    except Exception as exc:
        return PixelFidelityResult(available=False, error=f"像素对比失败: {exc}")

    # 1. Color MAE similarity
    abs_diff = np.abs(a_ref - a_ren)
    mae_rgb = float(abs_diff.mean())
    color_sim = float(np.clip(100.0 * (1.0 - mae_rgb / 255.0), 0.0, 100.0))

    # 2. Luminance SSIM
    g_ref = 0.299 * a_ref[:, :, 0] + 0.587 * a_ref[:, :, 1] + 0.114 * a_ref[:, :, 2]
    g_ren = 0.299 * a_ren[:, :, 0] + 0.587 * a_ren[:, :, 1] + 0.114 * a_ren[:, :, 2]
    ssim_map = _compute_ssim_map(g_ref, g_ren)
    ssim_score = float(np.clip(ssim_map.mean() * 100.0, 0.0, 100.0))

    # 3. Structural Edge Similarity (tolerates ~2px subpixel font anti-aliasing via box smoothing)
    e_ref = _box_mean_2d(_sobel_mag(g_ref), 5)
    e_ren = _box_mean_2d(_sobel_mag(g_ren), 5)
    e_ref_norm = e_ref / (float(np.percentile(e_ref, 99)) + 1e-5)
    e_ren_norm = e_ren / (float(np.percentile(e_ren, 99)) + 1e-5)
    e_ref_c = np.clip(e_ref_norm, 0.0, 1.0)
    e_ren_c = np.clip(e_ren_norm, 0.0, 1.0)
    num = float((2.0 * e_ref_c * e_ren_c).sum() + 1e-3)
    den = float((e_ref_c * e_ref_c + e_ren_c * e_ren_c).sum() + 1e-3)
    edge_sim = float(np.clip(100.0 * (num / den), 0.0, 100.0))

    pixel_score = float(np.clip(0.45 * ssim_score + 0.35 * color_sim + 0.20 * edge_sim, 0.0, 100.0))

    # 4. 6x4 Zone Grid Audit
    zones: list[dict[str, Any]] = []
    cell_w = ew // grid_cols
    cell_h = eh // grid_rows
    full_cw = viewport_w // grid_cols
    full_ch = viewport_h // grid_rows
    for r in range(grid_rows):
        for c in range(grid_cols):
            y0, y1 = r * cell_h, (r + 1) * cell_h if r < grid_rows - 1 else eh
            x0, x1 = c * cell_w, (c + 1) * cell_w if c < grid_cols - 1 else ew
            z_diff = abs_diff[y0:y1, x0:x1]
            z_mae = float(z_diff.mean())
            z_color = float(np.clip(100.0 * (1.0 - z_mae / 255.0), 0.0, 100.0))
            z_ssim = float(np.clip(ssim_map[y0:y1, x0:x1].mean() * 100.0, 0.0, 100.0))
            z_score = round(0.55 * z_ssim + 0.45 * z_color, 1)
            ref_mean = a_ref[y0:y1, x0:x1].reshape(-1, 3).mean(axis=0)
            ren_mean = a_ren[y0:y1, x0:x1].reshape(-1, 3).mean(axis=0)
            zones.append(
                {
                    "zone": f"R{r + 1}C{c + 1}",
                    "rect_px": [
                        c * full_cw,
                        r * full_ch,
                        viewport_w if c == grid_cols - 1 else (c + 1) * full_cw,
                        viewport_h if r == grid_rows - 1 else (r + 1) * full_ch,
                    ],
                    "score": z_score,
                    "mae_rgb": round(z_mae, 1),
                    "ref_hex": _rgb_to_hex(ref_mean),
                    "ren_hex": _rgb_to_hex(ren_mean),
                }
            )

    zones.sort(key=lambda z: z["score"])
    worst_zones = [z for z in zones[:6] if z["score"] < 96.0]

    # Estimate exact signed pixel shift (move_x_px, move_y_px) for each worst zone via 2D FFT
    e_ref_raw = _sobel_mag(g_ref)
    e_ren_raw = _sobel_mag(g_ren)
    inv_sx = viewport_w / float(ew)
    inv_sy = viewport_h / float(eh)
    for z in worst_zones:
        rx1, ry1, rx2, ry2 = z["rect_px"]
        ex0 = max(0, min(e_ref_raw.shape[1] - 1, int(rx1 / inv_sx)))
        ey0 = max(0, min(e_ref_raw.shape[0] - 1, int(ry1 / inv_sy)))
        ex1 = max(ex0 + 1, min(e_ref_raw.shape[1], int(rx2 / inv_sx)))
        ey1 = max(ey0 + 1, min(e_ref_raw.shape[0], int(ry2 / inv_sy)))
        shift = _estimate_zone_shift_px(
            e_ref_raw[ey0:ey1, ex0:ex1],
            e_ren_raw[ey0:ey1, ex0:ex1],
            scale_x=inv_sx,
            scale_y=inv_sy,
        )
        if shift:
            z["suggested_shift_px"] = shift

    # 5. Generate Directional Two-Color Diff Overlay PNG:
    #    CYAN (0, 235, 255) = Target Reference feature missing here (move/expand TOWARD cyan)
    #    RED-ORANGE (255, 58, 48) = Rendered feature misplaced here (move/shrink AWAY from red)
    diff_path_str: Optional[str] = None
    if diff_out_png is not None:
        try:
            px_err = abs_diff.mean(axis=2)  # (eh, ew)
            mask = np.clip((px_err - 14.0) / 56.0, 0.0, 0.90)
            # Local foreground salience relative to a 25px neighborhood (invariant to dark/light themes)
            bg_ref = _box_mean_2d(g_ref, 25)
            bg_ren = _box_mean_2d(g_ren, 25)
            sal_ref = np.abs(g_ref - bg_ref)
            sal_ren = np.abs(g_ren - bg_ren)
            is_target_only = sal_ref >= (sal_ren - 2.0)

            # Dimmed rendered base so Red/Cyan alignment vectors pop clearly
            base = a_ren * 0.72 + 28.0
            overlay = base.copy()
            # Cyan for target-only pixels
            c_mask = mask * is_target_only.astype(np.float32)
            # Red-orange for rendered-only pixels
            r_mask = mask * (~is_target_only).astype(np.float32)

            overlay[:, :, 0] = overlay[:, :, 0] * (1.0 - c_mask - r_mask) + 0.0 * c_mask + 255.0 * r_mask
            overlay[:, :, 1] = overlay[:, :, 1] * (1.0 - c_mask - r_mask) + 235.0 * c_mask + 58.0 * r_mask
            overlay[:, :, 2] = overlay[:, :, 2] * (1.0 - c_mask - r_mask) + 255.0 * c_mask + 48.0 * r_mask

            diff_im = Image.fromarray(np.clip(overlay, 0, 255).astype(np.uint8), mode="RGB")
            draw = ImageDraw.Draw(diff_im)
            scale_x = ew / float(viewport_w)
            scale_y = eh / float(viewport_h)
            for z in worst_zones[:4]:
                rx1, ry1, rx2, ry2 = z["rect_px"]
                bx1, by1 = int(rx1 * scale_x), int(ry1 * scale_y)
                bx2, by2 = int(rx2 * scale_x) - 1, int(ry2 * scale_y) - 1
                draw.rectangle((bx1, by1, bx2, by2), outline=(255, 200, 40), width=2)
                sh = z.get("suggested_shift_px")
                lbl = f"{z['zone']} {z['score']}%"
                if sh:
                    lbl += f" dx:{sh['move_x_px']:+d} dy:{sh['move_y_px']:+d}"
                box_w = min(bx2 - bx1 - 4, max(110, len(lbl) * 7 + 10))
                draw.rectangle((bx1 + 2, by1 + 2, bx1 + 2 + box_w, by1 + 20), fill=(15, 23, 42))
                draw.text((bx1 + 6, by1 + 4), lbl, fill=(255, 220, 80))
            # Subtle 200px edge coordinate ticks on diff heatmap for exact px offset reading
            for gx in range(200, viewport_w, 200):
                px = int(round(gx * scale_x))
                draw.line([(px, 0), (px, 8)], fill=(56, 232, 255), width=1)
                draw.text((px - 10, 9), str(gx), fill=(56, 232, 255))
            for gy in range(200, viewport_h, 200):
                py = int(round(gy * scale_y))
                draw.line([(0, py), (8, py)], fill=(56, 232, 255), width=1)
                draw.text((10, py - 5), str(gy), fill=(56, 232, 255))
            # Compact legend in bottom-left corner
            draw.rectangle((8, eh - 24, 388, eh - 4), fill=(15, 23, 42))
            draw.text((14, eh - 20), "CYAN=Target(Move Toward) | RED=Rendered(Move Away)", fill=(226, 232, 240))
            diff_out_png.parent.mkdir(parents=True, exist_ok=True)
            if content_box and (viewport_w, viewport_h) != canvas_size:
                full = Image.new("RGB", canvas_size)
                full.paste(diff_im.resize((viewport_w, viewport_h)), (left, top))
                diff_im = full
            diff_im.save(diff_out_png, format="PNG", compress_level=6)
            diff_path_str = str(diff_out_png)
        except Exception as exc:
            logger.warning("Failed to write diff heatmap PNG: %s", exc)

    for zone in worst_zones:
        x0, y0, x1, y1 = zone["rect_px"]
        zone["rect_px"] = [x0 + left, y0 + top, x1 + left, y1 + top]
    return PixelFidelityResult(
        available=True,
        content_box=content_box,
        pixel_score=pixel_score,
        ssim_score=ssim_score,
        color_sim=color_sim,
        edge_sim=edge_sim,
        mae_rgb=mae_rgb,
        worst_zones=worst_zones,
        diff_png=diff_path_str,
    )


# ---------------------------------------------------------------------------
# 4. Tier 3: Independent Visual Critic (Dual-Protocol Anthropic & OpenAI)
# ---------------------------------------------------------------------------
@dataclass
class VisualCritiqueResult:
    available: bool = True
    fidelity_score: float = 0.0  # 0-100 from VLM critic
    overall_score: float = 0.0   # unified 0-100 combining pixel_score + critic + hard-gate cap
    layout_score: float = 0.0
    color_score: float = 0.0
    text_score: float = 0.0
    asset_score: float = 0.0
    converged: bool = False
    summary: str = ""
    issues: list[dict[str, str]] = field(default_factory=list)
    latency_ms: int = 0
    error: str = ""

    usage: UsageStats = field(default_factory=UsageStats)

    def high_issue_count(self) -> int:
        return sum(1 for it in self.issues if str(it.get("severity") or "").lower() == "high")

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "fidelity_score": round(self.fidelity_score, 1),
            "overall_score": round(self.overall_score, 1),
            "layout_score": round(self.layout_score, 1),
            "color_score": round(self.color_score, 1),
            "text_score": round(self.text_score, 1),
            "asset_score": round(self.asset_score, 1),
            "converged": self.converged,
            "summary": self.summary,
            "issues": self.issues,
            "latency_ms": self.latency_ms,
            "error": self.error,
        }


def _encode_png_capped(path: Path, max_edge: int = _CRITIC_MAX_EDGE, *, crop=None) -> str:
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        if crop:
            rgb = rgb.crop(crop)
        w, h = rgb.size
        if max(w, h) > max_edge:
            scale = max_edge / float(max(w, h))
            rgb = rgb.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="PNG", compress_level=6)
        return base64.b64encode(buf.getvalue()).decode("ascii")


_CRITIC_SYSTEM_PROMPT = """你是一位极其严苛、客观的企业级前端高保真视觉质检员（Visual QA Critic）。
你不会看到任何源代码，你的唯一任务是并排对比：
- 图 1：目标设计稿原图（唯一视觉真理）
- 图 2：HTML 在目标视口下的真实浏览器渲染截图
- 图 3（如有）：红-青双色有向差异图（青色 CYAN = 目标原稿在此处有元素/边缘，红橙色 RED = 当前渲染偏到了此处，黄框标注最差网格区及建议平移 px）

请结合系统提供的客观 DOM 硬指标与像素量化指标，严格从 4 个维度打分（0–100 整数，必须诚实客观、不放水，真正 1:1 高度一致才给 90+）：
1. layout_score：分区结构、元素位置、对齐、间距与比例还原度
2. color_score：背景色/渐变、卡片底色、边框、文字色、光影与高亮态还原度
3. text_score：全部中文/英文/数字文案完整性、字号字重层级、有无换行截断或多余编造内容
4. asset_score：影像/插画/图标/Logo 等视觉资产是否保真呈现（未裂图、未变形、未乱重画）

只输出严格合法的 JSON 对象（不要输出任何解释或 Markdown 之外文字）。
重要语法红线：JSON 字符串值内部严禁出现未转义的英文双引号 "（引用按钮文案请用中文引号「」，引用 HTML/CSS 属性请用单引号 ' 或反引号 `），确保 100% 可被 json.loads 直接解析：
{
  "fidelity_score": 86,
  "layout_score": 88,
  "color_score": 85,
  "text_score": 87,
  "asset_score": 84,
  "converged": false,
  "summary": "一句简明中文总评（<=80字）",
  "issues": [
    {
      "region": "具体区域与坐标提示（如 顶部栏 R1C2）",
      "severity": "high|medium|low",
      "defect": "matte_edge|missing_layer|text_overlap|other",
      "detail": "渲染图与原稿的具体视觉偏差（精确到颜色/尺寸/位置/缺漏文案）",
      "fix_hint": "可直接指导 CSS/HTML 定点 Edit 的具体修改建议"
    }
  ]
}
逐区核对图片边缘、透明渐隐、局部虚化、光效、倒影、遮挡、文字和相邻图标。
对照原稿确认的矩形底边或方形光晕用 matte_edge，明显缺失的重要图层或特效用 missing_layer，文字重叠或图标压字用 text_overlap。这三种必须标 high 且 converged=false。不要把设计本身的矩形边框或正常遮挡误报。
最多列出影响最大的 4 个独立问题，按严重程度排序。同一根因造成多处偏差只报一次。
以目标视口的全局像素坐标描述当前与目标可见边界。区分素材本体的缩放、旋转、镜像、偏移、透明度、前后层级和父容器裁剪。
优先调整已有图片，禁止建议用重画替代现有素材。看不清的参数不要猜。"""


def _parse_json_object_resilient(raw_txt: str) -> dict[str, Any]:
    """Parse a JSON object from LLM output, tolerating code fences, prose wrappers, and trailing commas."""
    cleaned = strip_json_fences(raw_txt or "").strip()
    candidates = [cleaned]
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        sub = cleaned[start : end + 1]
        if sub != cleaned:
            candidates.append(sub)
    last_exc: Optional[Exception] = None
    for cand in candidates:
        for attempt in (cand, re.sub(r",\s*([}\]])", r"\1", cand)):
            try:
                obj = json.loads(attempt)
                if isinstance(obj, dict):
                    return obj
            except Exception as exc:
                last_exc = exc
    if last_exc is not None:
        raise last_exc
    raise ValueError("Visual critic 未返回 JSON 对象")


async def _repair_critic_json_once(
    *,
    endpoint: str,
    headers: dict[str, str],
    model_id: str,
    use_openai: bool,
    broken_text: str,
    parse_error: str,
) -> dict[str, Any]:
    """Lightweight text-only 1-shot JSON syntax repair when a model emits unescaped quotes."""
    repair_prompt = (
        f"上一段视觉质检 JSON 存在语法错误（{parse_error}，通常是字符串内混入了未转义的英文双引号）。\n"
        "请将其修复为 100% 严格合法的 JSON 对象（保留原字段与语义，把字符串内部的双引号改为中文引号「」或单引号 '），"
        "只输出纯 JSON 对象，不要输出任何额外解释：\n\n"
        + broken_text[:6000]
    )
    if use_openai:
        repair_body: dict[str, Any] = {
            "model": model_id,
            "max_tokens": 8192,
            "temperature": 0.0,
            "messages": [{"role": "user", "content": repair_prompt}],
        }
    else:
        repair_body = {
            "model": model_id,
            "max_tokens": 8192,
            "temperature": 0.0,
            "messages": [{"role": "user", "content": repair_prompt}],
        }
    resp = await _post_gateway_messages(endpoint, headers, repair_body)
    if resp.status_code >= 400:
        raise ValueError(f"JSON repair HTTP {resp.status_code}")
    fixed_txt = extract_chat_completion_text(resp.json()) if use_openai else extract_anthropic_text(resp.json())
    return _parse_json_object_resilient(fixed_txt)


def combine_scores_with_hard_gate(
    *,
    pixel: PixelFidelityResult,
    audit: RenderAuditResult,
    critic_fidelity: Optional[float],
    critic_converged: bool,
    issues: list[dict[str, str]],
    target_score: int = DEFAULT_FIDELITY_TARGET,
) -> tuple[float, bool]:
    """
    Combine deterministic pixel score + VLM visual critic score + strict hard-constraint gate.
    Returns (overall_score_0_to_100, converged).
    """
    if critic_fidelity is not None and pixel.available:
        overall = 0.45 * pixel.pixel_score + 0.55 * float(critic_fidelity)
    elif critic_fidelity is not None:
        overall = float(critic_fidelity)
    elif pixel.available:
        overall = pixel.pixel_score
    else:
        overall = 0.0

    overall = round(max(0.0, min(100.0, overall)), 1)
    high_cnt = sum(1 for it in issues if str(it.get("severity") or "").lower() == "high")
    hard_ok = audit.hard_constraints_ok

    if not hard_ok:
        overall = min(overall, 75.0)
        return overall, False

    converged = bool(
        hard_ok
        and pixel.available
        and overall >= float(target_score)
        and high_cnt == 0
        and critic_fidelity is not None
        and critic_converged
    )
    return overall, converged


async def run_visual_critic(
    *,
    reference_png: Path,
    rendered_png: Path,
    audit: RenderAuditResult,
    pixel: PixelFidelityResult,
    gateway_base_url: str,
    api_key: str,
    model_id: str,
    protocol: str = "anthropic",
    target_score: int = DEFAULT_FIDELITY_TARGET,
    diff_png: Optional[Path] = None,
) -> VisualCritiqueResult:
    """
    Run an independent single-shot VLM visual QA review comparing reference PNG vs rendered PNG
    (+ optional diff heatmap). Supports both Anthropic `/v1/messages` and OpenAI `/v1/chat/completions`.
    Smoothly degrades (`available=False`) without breaking commit on gateway/parse errors.
    """
    if not gateway_base_url or not api_key or not model_id:
        overall, conv = combine_scores_with_hard_gate(
            pixel=pixel, audit=audit, critic_fidelity=None, critic_converged=True, issues=[], target_score=target_score
        )
        return VisualCritiqueResult(
            available=False,
            overall_score=overall,
            converged=conv,
            error="未配置视觉质检模型或密钥，仅使用确定性像素/DOM 量化门禁",
        )

    t0 = time.monotonic()
    try:
        box = pixel.content_box
        crop = box if box and box != [0, 0, audit.viewport_w, audit.viewport_h] else None
        b64_ref = _encode_png_capped(reference_png, crop=crop)
        b64_ren = _encode_png_capped(rendered_png, crop=crop)
        b64_diff = _encode_png_capped(diff_png, crop=crop) if (diff_png and diff_png.is_file()) else None
    except Exception as exc:
        overall, conv = combine_scores_with_hard_gate(
            pixel=pixel, audit=audit, critic_fidelity=None, critic_converged=True, issues=[], target_score=target_score
        )
        return VisualCritiqueResult(
            available=False,
            overall_score=overall,
            converged=conv,
            error=f"读取对比图片失败: {exc}",
        )

    metrics_summary = {
        "target_viewport": f"{audit.viewport_w}x{audit.viewport_h}",
        "target_pass_score": target_score,
        "hard_constraints": audit.to_dict(),
        "pixel_metrics": {
            "pixel_score": round(pixel.pixel_score, 1),
            "ssim_score": round(pixel.ssim_score, 1),
            "color_sim": round(pixel.color_sim, 1),
            "edge_sim": round(pixel.edge_sim, 1),
            "worst_zones": pixel.worst_zones[:5],
        }
        if pixel.available
        else {},
    }
    user_text = (
        "请严格对比图 1（目标设计稿原图）与图 2（当前浏览器真实渲染图）"
        + ("，并参考图 3（双色差异图与标注的最差网格区）" if b64_diff else "")
        + "。\n客观渲染与像素量化数据如下：\n"
        + json.dumps(metrics_summary, ensure_ascii=False, indent=2)
        + f"\n达标红线：综合保真度 >= {target_score} 且无 hard_errors / high 严重级偏差。请严格返回 JSON。"
    )

    if crop:
        user_text += f"\n图像仅展示画布内容区 {crop}（左、上、右、下），不评价补边，问题坐标须加回偏移 ({crop[0]}, {crop[1]})。"
    use_openai = is_openai_chat(protocol)
    endpoint = normalize_messages_endpoint(gateway_base_url, protocol)

    if use_openai:
        headers = {"Authorization": f"Bearer {api_key}", "content-type": "application/json"}
        u_content: list[dict[str, Any]] = [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_ref}", "detail": "high"}},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_ren}", "detail": "high"}},
        ]
        if b64_diff:
            u_content.append(
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_diff}", "detail": "high"}}
            )
        u_content.append({"type": "text", "text": user_text})
        body: dict[str, Any] = {
            "model": model_id,
            "max_tokens": 16384,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": _CRITIC_SYSTEM_PROMPT},
                {"role": "user", "content": u_content},
            ],
        }
    else:
        headers = {
            "x-api-key": api_key,
            "Authorization": f"Bearer {api_key}",
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        u_content = [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64_ref}},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64_ren}},
        ]
        if b64_diff:
            u_content.append(
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64_diff}}
            )
        u_content.append({"type": "text", "text": user_text})
        body = {
            "model": model_id,
            "max_tokens": 16384,
            "temperature": 0.1,
            "system": _CRITIC_SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": u_content}],
        }

    usage = UsageStats()
    try:
        try:
            resp = await _post_gateway_messages(endpoint, headers, body)
        except (TimeoutError, httpx.TimeoutException):
            if not resolve_model_profile(model_id).retry_without_thinking:
                raise
            resp = await _post_gateway_messages(endpoint, headers, dict(body,thinking={"type":"disabled"}))
        if resp.status_code >= 400:
            raise ValueError(f"HTTP {resp.status_code}: {gateway_error(resp, 220)}")
        payload = resp.json()
        counts = payload.get("usage")
        if isinstance(counts, dict):
            usage = UsageStats(
                input_tokens=counts.get("input_tokens", counts.get("prompt_tokens")),
                output_tokens=counts.get("output_tokens", counts.get("completion_tokens")),
                cached_input_tokens=counts.get("cache_read_input_tokens"),
            )
        raw_txt = extract_chat_completion_text(payload) if use_openai else extract_anthropic_text(payload)
        try:
            parsed = _parse_json_object_resilient(raw_txt)
            dim_hits = sum(1 for k in ("layout_score", "color_score", "text_score", "asset_score") if k in parsed)
            if "fidelity_score" not in parsed and dim_hits < 2:
                raise ValueError("Visual critic JSON 缺少核心评分字段")
        except Exception as parse_exc:
            logger.info("Visual critic JSON parse failed (%s); attempting 1-shot text repair", parse_exc)
            parsed = await _repair_critic_json_once(
                endpoint=endpoint,
                headers=headers,
                model_id=model_id,
                use_openai=use_openai,
                broken_text=raw_txt,
                parse_error=str(parse_exc),
            )
            dim_hits = sum(1 for k in ("layout_score", "color_score", "text_score", "asset_score") if k in parsed)
            if "fidelity_score" not in parsed and dim_hits < 2:
                raise ValueError("修复后的 Visual critic JSON 仍缺少核心评分字段") from parse_exc
    except Exception as exc:
        overall, conv = combine_scores_with_hard_gate(
            pixel=pixel, audit=audit, critic_fidelity=None, critic_converged=True, issues=[], target_score=target_score
        )
        return VisualCritiqueResult(
            available=False,
            overall_score=overall,
            converged=conv,
            latency_ms=int((time.monotonic() - t0) * 1000),
            usage=usage,
            error=f"视觉质检调用降级: {sanitize_text(str(exc), 200)}",
        )

    def _pct(key: str, default: float) -> float:
        val = parsed.get(key, default)
        try:
            f = float(val)
            # Tolerate 1..10 scale if a model ignores 0..100 instruction
            if 0.0 < f <= 10.0 and key.endswith("_score"):
                f *= 10.0
            return round(max(0.0, min(100.0, f)), 1)
        except (TypeError, ValueError):
            return default

    raw_issues = parsed.get("issues") or []
    clean_issues: list[dict[str, str]] = []
    if isinstance(raw_issues, list):
        for item in raw_issues[:6]:
            if not isinstance(item, dict):
                continue
            sev = str(item.get("severity") or "medium").strip().lower()
            if item.get("defect") in ("matte_edge", "missing_layer", "text_overlap"):
                sev = "high"
            if sev not in ("high", "medium", "low"):
                sev = "medium"
            clean_issues.append(
                {
                    "region": sanitize_text(str(item.get("region") or "页面局部"), 80),
                    "severity": sev,
                    "detail": sanitize_text(str(item.get("detail") or ""), 240),
                    "fix_hint": sanitize_text(str(item.get("fix_hint") or ""), 240),
                }
            )

    layout_s = _pct("layout_score", 70.0)
    color_s = _pct("color_score", 70.0)
    text_s = _pct("text_score", 70.0)
    asset_s = _pct("asset_score", 70.0)
    default_fid = round((layout_s + color_s + text_s + asset_s) / 4.0, 1)
    fidelity_s = _pct("fidelity_score", default_fid)
    critic_conv = parsed.get("converged") is True

    overall, converged = combine_scores_with_hard_gate(
        pixel=pixel,
        audit=audit,
        critic_fidelity=fidelity_s,
        critic_converged=critic_conv,
        issues=clean_issues,
        target_score=target_score,
    )

    return VisualCritiqueResult(
        available=True,
        usage=usage,
        fidelity_score=fidelity_s,
        overall_score=overall,
        layout_score=layout_s,
        color_score=color_s,
        text_score=text_s,
        asset_score=asset_s,
        converged=converged,
        summary=sanitize_text(str(parsed.get("summary") or ""), 200),
        issues=clean_issues,
        latency_ms=int((time.monotonic() - t0) * 1000),
    )


# ---------------------------------------------------------------------------
# 5. Surgical RSI Refinement Prompt Builder & Lexicographic y_best Ranking
# ---------------------------------------------------------------------------
def candidate_rank_key(
    *,
    validation_ok: bool,
    audit: Optional[RenderAuditResult],
    pixel: Optional[PixelFidelityResult],
    critique: Optional[VisualCritiqueResult],
    round_idx: int,
) -> tuple[int, int, float, float, int, int]:
    """
    Lexicographic y_best comparator:
    1. PF-003 HTML validation pass
    2. Evidence level (0 failed/unverified, 1 DOM, 2 pixels, 3 independent review, 4 reviewed convergence)
    3. Unified overall fidelity score (0-100)
    4. Deterministic pixel score (0-100)
    5. Fewer high-severity issues
    6. Prefer newer round on exact tie
    """
    hard_ok = int(bool(audit and audit.hard_constraints_ok))
    if hard_ok and pixel and pixel.available:
        hard_ok = 2
        if critique and critique.available:
            hard_ok = 4 if critique.converged else 3
    overall = critique.overall_score if critique is not None else (pixel.pixel_score if (pixel and pixel.available) else 0.0)
    if not hard_ok:
        overall = min(overall, 75.0)
    pix = pixel.pixel_score if (pixel and pixel.available) else 0.0
    neg_high = -(critique.high_issue_count() if critique is not None else 0)
    return (1 if validation_ok else 0, hard_ok, round(overall, 1), round(pix, 1), neg_high, round_idx)


def build_rsi_refine_prompt(
    *,
    round_idx: int,
    rendered_rel_path: str,
    diff_rel_path: Optional[str],
    audit: Optional[RenderAuditResult],
    pixel: Optional[PixelFidelityResult],
    critique: Optional[VisualCritiqueResult],
    validation_errors: Optional[list[str]] = None,
    viewport_w: int = 1920,
    viewport_h: int = 1200,
    target_score: int = DEFAULT_FIDELITY_TARGET,
    cv_mismatches: Optional[list[dict[str, Any]]] = None,
    zoom_strips: Optional[list[dict[str, Any]]] = None,
) -> str:
    """Build a crisp, surgical Edit-only refinement prompt for V0 RSI round >= 2."""
    lines: list[str] = [
        f"【V0 高保真视觉精修 · 第 {round_idx} 轮（目标：综合保真度 >= {target_score}%，视口严格锁定 {viewport_w}×{viewport_h}）】",
        "1. 请先使用 `Read` 工具并排查看以下视觉对比材料：",
        "   - 目标设计稿原图：`.context/elements/reference_design.png`",
        f"   - 上一轮真实渲染截图：`{rendered_rel_path}`",
    ]
    if diff_rel_path:
        lines.append(
            f"   - 红-青双色有向差异图（**青色 CYAN = 目标原稿正确位置，请向青色方向移动/扩展；红橙色 RED = 当前渲染偏离位置，请从红色方向收回**）：`{diff_rel_path}`"
        )
    if zoom_strips:
        lines.append("   - **1:1 原像素局部放大镜对比图（必看！无缩放模糊，上=原稿 / 中=当前渲染 / 下=红青差异）**：")
        for zs in zoom_strips[:2]:
            lines.append(f"     * `{zs['rel_path']}` — {zs['title']} (框 {zs['rect_px']})")

    if validation_errors:
        lines.append("\n【必修项 A：PF-003 静态校验错误（必须 100% 清零）】")
        for err in validation_errors:
            lines.append(f"- {err}")

    if audit and audit.available:
        hard_errs = audit.hard_error_list()
        if hard_errs:
            lines.append("\n【必修项 B：确定性渲染硬约束未通过（必须 100% 清零）】")
            for err in hard_errs:
                lines.append(f"- {err}")
            if audit.layout_issues:
                lines.append("浏览器实测异常节点（box 为全局 x,y,w,h，parentOrigin 为定位父级原点，"
                             "localOffset 为局部偏移）。优先核查父子重复偏移，修正最小公共父级。"
                             "有意出血的图案用局部容器裁剪，禁止隐藏或删除内容来过检。")
                lines.append(json.dumps(audit.layout_issues, ensure_ascii=False))
        if audit.rendered_elements:
            probe_bits = []
            for n in audit.rendered_elements[:14]:
                lbl = n.get("tag") or n.get("comp") or n.get("role") or "el"
                probe_bits.append(f"`{lbl}`[{n.get('x')},{n.get('y')},{n.get('w')}×{n.get('h')}]")
            if probe_bits:
                lines.append(
                    "\n【当前 DOM 实际渲染坐标探针 (x, y, w×h px，请直接对照标尺图算差值调整 CSS)】\n"
                    + " | ".join(probe_bits)
                )

    if pixel and pixel.available:
        lines.append(
            f"\n【像素量化诊断】当前像素综合分={pixel.pixel_score:.1f}% "
            f"(SSIM={pixel.ssim_score:.1f}%, 色彩={pixel.color_sim:.1f}%, 结构边缘={pixel.edge_sim:.1f}%)"
        )
        if pixel.worst_zones:
            lines.append("误差最大的网格区域（按优先级从差到好，请严格结合红-青有向差异图与下方 FFT 像素位移测量做精准调整）：")
            for z in pixel.worst_zones[:5]:
                rx1, ry1, rx2, ry2 = z["rect_px"]
                shift_note = ""
                sh = z.get("suggested_shift_px")
                if isinstance(sh, dict):
                    mx = int(sh.get("move_x_px") or 0)
                    my = int(sh.get("move_y_px") or 0)
                    dirs = []
                    if mx != 0:
                        dirs.append(f"{'向右' if mx > 0 else '向左'} {abs(mx)}px")
                    if my != 0:
                        dirs.append(f"{'向下' if my > 0 else '向上'} {abs(my)}px")
                    if dirs:
                        shift_note = f" | **FFT 位移建议：将渲染内容{'、'.join(dirs)}对齐目标原稿**"
                lines.append(
                    f"- {z['zone']} [{rx1}..{rx2}px, {ry1}..{ry2}px]: 相似度 {z['score']}% "
                    f"| 原稿均色 `{z['ref_hex']}` vs 当前渲染均色 `{z['ren_hex']}` (ΔRGB={z['mae_rgb']}){shift_note}"
                )

    if cv_mismatches:
        lines.append(
            "\n【Playwright 实际 DOM vs 原稿 CV 框精确像素对账表（误差 >= 3px 的真实控件，请直接按 Δ 数值改 CSS）】"
        )
        for m in cv_mismatches[:14]:
            d = m["delta"]
            cur = m["cur"]
            tgt = m["target"]
            bits = []
            if d["dx"]:
                bits.append(f"left {d['dx']:+d}px")
            if d["dy"]:
                bits.append(f"top {d['dy']:+d}px")
            if d["dw"]:
                bits.append(f"width {d['dw']:+d}px")
            if d["dh"]:
                bits.append(f"height {d['dh']:+d}px")
            fill_hint = f" 目标底色 `{m['target_fill']}`" if m.get("target_fill") else ""
            lines.append(
                f"- `{m['label']}` [{m.get('region','')}]: 当前 [{cur[0]},{cur[1]},{cur[2]}×{cur[3]}] → "
                f"原稿目标 [{tgt[0]},{tgt[1]},{tgt[2]}×{tgt[3]}] | **修改量：{', '.join(bits)}**{fill_hint}"
            )

    if critique and critique.available:
        lines.append(
            f"\n【独立视觉质检报告】综合保真度={critique.overall_score:.1f}% "
            f"(视觉评审={critique.fidelity_score:.0f} | 布局={critique.layout_score:.0f}, "
            f"色彩={critique.color_score:.0f}, 文案={critique.text_score:.0f}, 资产={critique.asset_score:.0f})"
        )
        if critique.summary:
            lines.append(f"总评：{critique.summary}")
        if critique.issues:
            lines.append("请优先逐条修复以下视觉差异：")
            for idx, it in enumerate(critique.issues, start=1):
                lines.append(
                    f"{idx}. [{it['severity'].upper()}] {it['region']}：{it['detail']} → 建议修改：{it['fix_hint']}"
                )

    lines.extend(
        [
            "\n【精修施工铁律】",
            f"- 保持画布严格锁定 `{viewport_w}×{viewport_h}`（`overflow: hidden`，严禁出现滚动条或内容裁切）。",
            "- **严禁整文件推倒重写**！请使用 `Read` 查看现有 `styles.css` / `index.html`（必要时可对照 `.context/elements/reference_ruler.png` 的 200px 标尺读出精确像素坐标），仅用 `Edit` 针对上述偏差区域做精准局部修改，保留已经高度对齐的部分。",
            "- **按 CSS 区块合并修改**：请将同一区域的多次样式微调合并到单次 `Edit` 中完成，确保在一轮内把所有 HIGH 与 MEDIUM 级偏差（含 HTML 冗余/重叠节点清理、行高与外边距对齐、字体字重校正）全部修完。",
            "- 所有 `[贴图]` 必须保留 `<img src=\"./assets/<hash>.<ext>\" data-pf-role=\"texture\">` 原样嵌入；所有交互控件保持真实语义化 `<button>` / `<input>` 及 `data-pf-component` / `data-pf-logic`。",
            "- 严格离线零外链，严禁引用 `.context/` 路径。完成定点修复后立刻输出 2 句简短中文总结并结束本轮。",
        ]
    )
    return "\n".join(lines)
