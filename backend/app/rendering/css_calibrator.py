"""
Deterministic Playwright Coordinate-Descent CSS Micro-Calibrator (Layer 3 of ProtoForge V0 High-Fidelity Engine).

Runs inside a single headless Chromium session (~4-8s, zero LLM tokens):
1. Automatically discovers semantic CSS selectors overlapping the highest-error visual zones
   (both structural containers/topbar tabs AND repeated list/form/grid item classes).
2. Performs coarse-to-fine coordinate descent over clean, semantic CSS properties
   (left/top or translate, width/height, padding-left, font-size, row gap/height)
   directly against the exact full-frame deterministic pixel fidelity objective
   (`0.45*SSIM + 0.35*Color + 0.20*Edge`), while strictly enforcing zero viewport overflow.
3. Appends only strictly improving, human-readable CSS calibration rules to `styles.css`.
"""
from __future__ import annotations

import io
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image

from app.visual_rsi import (
    _RENDER_SEMAPHORE,
    _box_mean_2d,
    _compute_ssim_map,
    _sobel_mag,
    discover_chromium_executable,
)

logger = logging.getLogger(__name__)

_SAFE_CSS_SEL_RE = re.compile(r"^[a-zA-Z0-9_.\-#:\[\]=\"' >+~()-]{1,120}$")


@dataclass
class MicroCalibrationResult:
    applied: bool = False
    before_pixel_score: float = 0.0
    after_pixel_score: float = 0.0
    gain: float = 0.0
    eval_count: int = 0
    accepted_moves: int = 0
    elapsed_ms: int = 0
    css_block: str = ""
    changes: list[str] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "applied": self.applied,
            "before_pixel_score": round(self.before_pixel_score, 2),
            "after_pixel_score": round(self.after_pixel_score, 2),
            "gain": round(self.gain, 2),
            "eval_count": self.eval_count,
            "accepted_moves": self.accepted_moves,
            "elapsed_ms": self.elapsed_ms,
            "changes": self.changes[:20],
            "error": self.error,
        }


def _prep_reference_eval(ref_png: Path, viewport_w: int, viewport_h: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, int, int]:
    ew, eh = max(320, viewport_w // 2), max(200, viewport_h // 2)
    with Image.open(ref_png) as im:
        rgb = im.convert("RGB")
        if rgb.size != (viewport_w, viewport_h):
            rgb = rgb.resize((viewport_w, viewport_h), Image.Resampling.LANCZOS)
        a_ref = np.asarray(rgb.resize((ew, eh), Image.Resampling.BILINEAR), dtype=np.float32)
    g_ref = 0.299 * a_ref[:, :, 0] + 0.587 * a_ref[:, :, 1] + 0.114 * a_ref[:, :, 2]
    e_ref = _box_mean_2d(_sobel_mag(g_ref), 5)
    e_ref_c = np.clip(e_ref / (float(np.percentile(e_ref, 99)) + 1e-5), 0.0, 1.0)
    return a_ref, g_ref, e_ref_c, ew, eh


def _score_png_bytes(
    png_bytes: bytes,
    a_ref: np.ndarray,
    g_ref: np.ndarray,
    e_ref_c: np.ndarray,
    ew: int,
    eh: int,
) -> float:
    with Image.open(io.BytesIO(png_bytes)) as im:
        a_ren = np.asarray(im.convert("RGB").resize((ew, eh), Image.Resampling.BILINEAR), dtype=np.float32)
    mae_rgb = float(np.abs(a_ref - a_ren).mean())
    color_sim = float(np.clip(100.0 * (1.0 - mae_rgb / 255.0), 0.0, 100.0))

    g_ren = 0.299 * a_ren[:, :, 0] + 0.587 * a_ren[:, :, 1] + 0.114 * a_ren[:, :, 2]
    ssim_score = float(np.clip(_compute_ssim_map(g_ref, g_ren).mean() * 100.0, 0.0, 100.0))

    e_ren = _box_mean_2d(_sobel_mag(g_ren), 5)
    e_ren_c = np.clip(e_ren / (float(np.percentile(e_ren, 99)) + 1e-5), 0.0, 1.0)
    num = float((2.0 * e_ref_c * e_ren_c).sum() + 1e-3)
    den = float((e_ref_c * e_ref_c + e_ren_c * e_ren_c).sum() + 1e-3)
    edge_sim = float(np.clip(100.0 * (num / den), 0.0, 100.0))

    return float(np.clip(0.45 * ssim_score + 0.35 * color_sim + 0.20 * edge_sim, 0.0, 100.0))


def _format_css_block(rule_map: dict[str, dict[str, str]]) -> str:
    if not rule_map:
        return ""
    lines = ["", "/* === ProtoForge V0 Micro-Calibration (Deterministic Pixel Alignment) === */"]
    for sel, props in rule_map.items():
        if not props or not _SAFE_CSS_SEL_RE.match(sel):
            continue
        decls = "; ".join(f"{k}: {v} !important" for k, v in props.items())
        lines.append(f"{sel} {{ {decls}; }}")
    return "\n".join(lines) + "\n"


async def run_css_micro_calibration(
    *,
    inlined_html: str,
    ref_png: Path,
    worst_zones: list[dict[str, Any]],
    viewport_w: int = 1920,
    viewport_h: int = 1200,
    max_evals: int = 75,
    max_seconds: float = 22.0,
) -> MicroCalibrationResult:
    """
    Run a bounded, strictly monotonic coordinate-descent CSS calibration inside headless Chromium.
    Never modifies files on disk directly; returns `css_block` to append to `styles.css` if gain > 0.
    """
    try:
        from playwright.async_api import async_playwright
    except Exception as exc:
        return MicroCalibrationResult(error=f"Playwright 不可用: {exc}")

    if not ref_png.is_file():
        return MicroCalibrationResult(error="参考图不存在")

    t0 = time.monotonic()
    a_ref, g_ref, e_ref_c, ew, eh = _prep_reference_eval(ref_png, viewport_w, viewport_h)
    zone_rects = [z["rect_px"] for z in (worst_zones or [])[:6] if isinstance(z, dict) and "rect_px" in z]
    chrome_bin = discover_chromium_executable()

    rule_map: dict[str, dict[str, str]] = {}
    changes: list[str] = []
    verified_css = ""
    eval_count = 0
    accepted_moves = 0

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
                    java_script_enabled=False,
                )
                page = await context.new_page()
                await page.route("**/*", lambda route: route.abort())
                await page.set_content(inlined_html, wait_until="load", timeout=20000)
                await page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
                await page.wait_for_timeout(120)

                # Inject a dedicated dynamic <style id="pf-micro-cal"> tag for instant zero-reload testing
                await page.evaluate(
                    """() => {
                        const s = document.createElement('style');
                        s.id = 'pf-micro-cal';
                        document.head.appendChild(s);
                    }"""
                )

                async def _eval_current(cand_map: dict[str, dict[str, str]]) -> tuple[float, bool]:
                    nonlocal eval_count
                    css_txt = verified_css + _format_css_block(cand_map)
                    ok_bounds = await page.evaluate(
                        """([css, vw, vh]) => {
                            const st = document.getElementById('pf-micro-cal');
                            if (st) st.textContent = css;
                            const d = document.documentElement;
                            const b = document.body;
                            const sw = Math.max(d.scrollWidth, b ? b.scrollWidth : 0);
                            const sh = Math.max(d.scrollHeight, b ? b.scrollHeight : 0);
                            return sw <= vw + 4 && sh <= vh + 4;
                        }""",
                        [css_txt, viewport_w, viewport_h],
                    )
                    if not ok_bounds:
                        return -1.0, False
                    png_bytes = await page.screenshot(full_page=False, type="png")
                    eval_count += 1
                    return _score_png_bytes(png_bytes, a_ref, g_ref, e_ref_c, ew, eh), True

                base_score, base_ok = await _eval_current({})
                if not base_ok or base_score <= 0:
                    await context.close()
                    await browser.close()
                    return MicroCalibrationResult(error="初始页面存在溢出，跳过微调")

                cur_score = base_score
                # Recheck the best candidate even when a refinement introduced
                # a new mix-blend-mode or an overlarge navigation background.
                # An accepted change is still sent through the normal independent
                # reviewer and rollback logic in the run manager.
                remaining=max_seconds-(time.monotonic()-t0)
                if remaining>2 and max_evals-eval_count>=4:
                    from app.interaction.verify_effects import verify_effects
                    import base64
                    session=await page.context.new_cdp_session(page)

                    async def capture():
                        nonlocal eval_count
                        frame=await session.send('Page.captureScreenshot',{'format':'png','optimizeForSpeed':True})
                        eval_count+=1
                        return base64.b64decode(frame['data'])

                    try:
                        with Image.open(ref_png) as source:
                            target=np.asarray(source.convert('RGB').resize((viewport_w,viewport_h)))
                        css,diagnostics=await verify_effects(page,target,capture,seconds=min(4.,remaining*.6),
                                                             max_frames=max_evals-eval_count-2)
                        if css:
                            verified_css=css
                            adjusted,ok=await _eval_current({})
                            if not ok or adjusted<=cur_score+.005:
                                verified_css=''
                                await _eval_current({})
                            else:
                                cur_score=adjusted
                                for finding in diagnostics:
                                    if finding['kept']:
                                        accepted_moves+=1
                                        changes.append('合成复检 '+finding['kind']+' '+str(finding['box']))
                    except Exception:
                        verified_css=''
                        await _eval_current({})
                        logger.warning("Optional layer checks unavailable",exc_info=True)
                    finally:
                        await session.detach()


                # Discover high-leverage calibration targets:
                # 1. Repeated class groups (list rows, form rows, folder cards, pills) -> 1 rule fixes many items!
                # 2. Unique structural containers & topbar items overlapping the worst zones.
                targets = await page.evaluate(
                    """([zones, vw, vh]) => {
                        const overlapsZone = (r) => {
                            if (!zones || zones.length === 0) return true;
                            for (const [x1, y1, x2, y2] of zones) {
                                const ix = Math.max(0, Math.min(r.right, x2) - Math.max(r.left, x1));
                                const iy = Math.max(0, Math.min(r.bottom, y2) - Math.max(r.top, y1));
                                if (ix * iy > 120) return true;
                            }
                            return false;
                        };
                        const all = Array.from(document.querySelectorAll('*'));
                        const byClass = new Map();
                        for (const el of all) {
                            const tag = el.tagName.toLowerCase();
                            if (['html','head','style','script','meta','title','svg','path','g','circle','rect','line','polyline','polygon'].includes(tag)) continue;
                            if (typeof el.className !== 'string' || !el.className.trim()) continue;
                            const cls = el.className.trim().split(/\\s+/)[0];
                            if (!/^[a-zA-Z_-][a-zA-Z0-9_-]{1,40}$/.test(cls)) continue;
                            const r = el.getBoundingClientRect();
                            if (r.width < 24 || r.height < 16 || (r.width >= vw - 10 && r.height >= vh - 10)) continue;
                            if (!byClass.has(cls)) byClass.set(cls, []);
                            byClass.get(cls).push({ el, r });
                        }

                        const repeated = [];
                        const singles = [];
                        for (const [cls, items] of byClass.entries()) {
                            const hitItems = items.filter(it => overlapsZone(it.r));
                            if (hitItems.length === 0) continue;
                            const sample = hitItems[0].el;
                            const cs = getComputedStyle(sample);
                            const baseInfo = {
                                selector: '.' + cls,
                                count: items.length,
                                hitCount: hitItems.length,
                                pos: cs.position,
                                left: parseFloat(cs.left),
                                top: parseFloat(cs.top),
                                width: Math.round(hitItems[0].r.width),
                                height: Math.round(hitItems[0].r.height),
                                padLeft: parseFloat(cs.paddingLeft) || 0,
                                fontSize: parseFloat(cs.fontSize) || 14,
                                gap: parseFloat(cs.gap) || parseFloat(cs.rowGap) || 0,
                                transform: cs.transform === 'none' ? '' : cs.transform,
                                hasText: (sample.innerText || '').trim().length > 0,
                                area: Math.round(hitItems[0].r.width * hitItems[0].r.height),
                            };
                            if (items.length >= 3 && items.length <= 24) {
                                repeated.push(baseInfo);
                            } else if (items.length === 1 && baseInfo.area >= 900) {
                                singles.push(baseInfo);
                            }
                        }
                        // Sort repeated by hitCount*width (rows/cards first), singles by overlap priority
                        repeated.sort((a, b) => (b.hitCount * b.width) - (a.hitCount * a.width));
                        singles.sort((a, b) => {
                            // Prefer topbar tabs, cards, form containers (medium-large boxes) over giant wrappers
                            const score = (x) => (x.area < 450000 ? 1000000 : 0) + Math.min(x.area, 300000);
                            return score(b) - score(a);
                        });
                        return {
                            repeated: repeated.slice(0, 6),
                            singles: singles.slice(0, 10),
                        };
                    }""",
                    [zone_rects, viewport_w, viewport_h],
                )

                def _clone_rules() -> dict[str, dict[str, str]]:
                    return {k: dict(v) for k, v in rule_map.items()}

                async def _try_prop_search(
                    sel: str,
                    prop: str,
                    base_val: float,
                    unit: str,
                    steps: list[float],
                    min_val: float = -2000.0,
                ) -> bool:
                    nonlocal cur_score, accepted_moves
                    best_local_val = base_val
                    best_local_score = cur_score
                    improved = False
                    for delta in steps:
                        if eval_count >= max_evals or (time.monotonic() - t0) >= max_seconds:
                            break
                        cand_val = round(base_val + delta, 2)
                        if cand_val < min_val:
                            continue
                        cmap = _clone_rules()
                        cmap.setdefault(sel, {})[prop] = f"{cand_val}{unit}"
                        sc, ok = await _eval_current(cmap)
                        if ok and sc > best_local_score + 0.04:
                            best_local_score = sc
                            best_local_val = cand_val
                            improved = True
                    if improved:
                        rule_map.setdefault(sel, {})[prop] = f"{best_local_val}{unit}"
                        changes.append(f"{sel} {{ {prop}: {best_local_val}{unit} }} (+{best_local_score - cur_score:.2f}%)")
                        cur_score = best_local_score
                        accepted_moves += 1
                    return improved

                async def _try_translate_search(sel: str, existing_tf: str) -> None:
                    nonlocal cur_score, accepted_moves
                    if existing_tf:
                        return  # Avoid clobbering existing scale/rotate transforms
                    cur_dx, cur_dy = 0, 0
                    for axis, deltas in (("x", [-6, -3, 3, 6]), ("y", [-6, -3, 3, 6])):
                        best_d = cur_dx if axis == "x" else cur_dy
                        best_sc = cur_score
                        for d in deltas:
                            if eval_count >= max_evals or (time.monotonic() - t0) >= max_seconds:
                                break
                            tx = d if axis == "x" else cur_dx
                            ty = d if axis == "y" else cur_dy
                            cmap = _clone_rules()
                            cmap.setdefault(sel, {})["transform"] = f"translate({tx}px, {ty}px)"
                            sc, ok = await _eval_current(cmap)
                            if ok and sc > best_sc + 0.04:
                                best_sc = sc
                                best_d = d
                        if best_sc > cur_score + 0.04:
                            if axis == "x":
                                cur_dx = best_d
                            else:
                                cur_dy = best_d
                            rule_map.setdefault(sel, {})["transform"] = f"translate({cur_dx}px, {cur_dy}px)"
                            changes.append(f"{sel} {{ transform: translate({cur_dx}px, {cur_dy}px) }} (+{best_sc - cur_score:.2f}%)")
                            cur_score = best_sc
                            accepted_moves += 1

                    # Fine +/-1px polish if coarse moved
                    if cur_dx != 0 or cur_dy != 0:
                        for axis in ("x", "y"):
                            base_d = cur_dx if axis == "x" else cur_dy
                            best_d = base_d
                            best_sc = cur_score
                            for step in (-1, 1):
                                if eval_count >= max_evals or (time.monotonic() - t0) >= max_seconds:
                                    break
                                tx = (base_d + step) if axis == "x" else cur_dx
                                ty = (base_d + step) if axis == "y" else cur_dy
                                cmap = _clone_rules()
                                cmap.setdefault(sel, {})["transform"] = f"translate({tx}px, {ty}px)"
                                sc, ok = await _eval_current(cmap)
                                if ok and sc > best_sc + 0.03:
                                    best_sc = sc
                                    best_d = base_d + step
                            if best_sc > cur_score + 0.03:
                                if axis == "x":
                                    cur_dx = best_d
                                else:
                                    cur_dy = best_d
                                rule_map.setdefault(sel, {})["transform"] = f"translate({cur_dx}px, {cur_dy}px)"
                                changes.append(f"{sel} {{ transform: translate({cur_dx}px, {cur_dy}px) }} (+{best_sc - cur_score:.2f}%)")
                                cur_score = best_sc
                                accepted_moves += 1

                # Phase A: Optimize repeated row/card/pill classes (highest ROI: 1 edit aligns 4-12 items!)
                for item in targets.get("repeated") or []:
                    if eval_count >= max_evals or (time.monotonic() - t0) >= max_seconds:
                        break
                    sel = item["selector"]
                    if item["hasText"] and item["padLeft"] >= 0:
                        await _try_prop_search(sel, "padding-left", float(item["padLeft"]), "px", [-4, -2, 2, 4, 6], min_val=0.0)
                    if item["hasText"] and 10 <= item["fontSize"] <= 28:
                        await _try_prop_search(sel, "font-size", float(item["fontSize"]), "px", [-1.0, -0.5, 0.5, 1.0, 1.5], min_val=9.0)
                    if item["pos"] != "absolute":
                        await _try_translate_search(sel, item["transform"])

                # Phase B: Optimize unique containers & topbar tabs overlapping worst zones
                for item in targets.get("singles") or []:
                    if eval_count >= max_evals or (time.monotonic() - t0) >= max_seconds:
                        break
                    sel = item["selector"]
                    if item["pos"] == "absolute" and item["left"] is not None and not np.isnan(item["left"]):
                        moved_x = await _try_prop_search(sel, "left", float(item["left"]), "px", [-8, -4, -2, 2, 4, 8], min_val=-20.0)
                        if moved_x:
                            cur_l = float(rule_map[sel]["left"].replace("px", ""))
                            await _try_prop_search(sel, "left", cur_l, "px", [-1, 1], min_val=-20.0)
                        if item["top"] is not None and not np.isnan(item["top"]):
                            moved_y = await _try_prop_search(sel, "top", float(item["top"]), "px", [-6, -3, -1, 1, 3, 6], min_val=-20.0)
                            if moved_y:
                                cur_t = float(rule_map[sel]["top"].replace("px", ""))
                                await _try_prop_search(sel, "top", cur_t, "px", [-1, 1], min_val=-20.0)
                    else:
                        await _try_translate_search(sel, item["transform"])

                await context.close()
                await browser.close()
                browser = None
        except Exception as exc:
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass
            return MicroCalibrationResult(
                elapsed_ms=int((time.monotonic() - t0) * 1000),
                error=f"CSS 微调异常: {exc}",
            )

    gain = round(cur_score - base_score, 2)
    css_block = verified_css + _format_css_block(rule_map) if gain > 0.05 and (verified_css or rule_map) else ""
    return MicroCalibrationResult(
        applied=bool(css_block),
        before_pixel_score=base_score,
        after_pixel_score=cur_score,
        gain=gain,
        eval_count=eval_count,
        accepted_moves=accepted_moves,
        elapsed_ms=int((time.monotonic() - t0) * 1000),
        css_block=css_block,
        changes=changes,
    )
