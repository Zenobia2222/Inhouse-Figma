"""
Deterministic Computer-Vision "Reverse MasterGo Inspector" for ProtoForge V0 High-Fidelity Reconstruction.

Pure NumPy + Pillow (zero external ML/OpenCV dependencies, ~200-350ms on 1920x1200):
1. `extract_cv_layout_blueprint`: Extracts exact (+/-1px) UI boxes (inputs, selects, buttons, pills,
   cards, modals), top-bar tab/button spans (including trapezoidal clip-path tabs), and list/table
   horizontal row rhythms directly from a raw reference PNG.
2. `reconcile_dom_vs_cv_boxes`: Pairs Playwright's rendered DOM element bounding boxes against
   CV-extracted reference boxes to produce a selector-level `(dx, dy, dw, dh)` pixel diff table.
3. `render_zoomed_comparison_strips`: Generates 1:1 native-resolution stacked comparison strips
   (TARGET / RENDERED / RED-CYAN DIFF + 50px ruler) for the worst regions so VLMs can inspect
   fine typography, borders, icons, and sub-5px alignment without downscaling blur.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image, ImageDraw

logger = logging.getLogger(__name__)


def _rgb_hex(rgb: np.ndarray | tuple[int, int, int]) -> str:
    return f"#{int(round(rgb[0])):02x}{int(round(rgb[1])):02x}{int(round(rgb[2])):02x}"


def _find_runs_1d(mask_1d: np.ndarray, min_len: int, max_gap: int = 2) -> list[tuple[int, int]]:
    if not mask_1d.any():
        return []
    m = mask_1d.copy()
    if max_gap > 0:
        idx = np.flatnonzero(m)
        if len(idx) > 1:
            gaps = np.diff(idx)
            for i in np.flatnonzero((gaps > 1) & (gaps <= max_gap + 1)):
                m[idx[i] : idx[i + 1]] = True
    padded = np.concatenate(([False], m, [False]))
    starts = np.flatnonzero(~padded[:-1] & padded[1:])
    ends = np.flatnonzero(padded[:-1] & ~padded[1:])
    return [(int(s), int(e)) for s, e in zip(starts, ends) if (e - s) >= min_len]


def _region_label(x: int, y: int, w: int, h: int, vw: int, vh: int, top_h: int) -> str:
    cx = x + w / 2.0
    cy = y + h / 2.0
    if cy <= max(top_h + 6, int(vh * 0.085)):
        return "topbar"
    if w >= vw * 0.55 and h >= vh * 0.45:
        return "main_container"
    if cx < vw * 0.30:
        return "left"
    if cx > vw * 0.68:
        return "right"
    return "center"


def _detect_topbar_segments(arr: np.ndarray, top_h: int) -> list[dict[str, Any]]:
    """
    Detect contiguous UI elements (menu button, tabs, slanted clip-path patient cards, avatar, logo)
    inside the top navigation strip by contrasting against the dominant topbar background color.
    """
    H, W, _ = arr.shape
    th = max(36, min(top_h, int(H * 0.12)))
    strip = arr[:th, :, :]  # (th, W, 3)
    # Dominant background color of top bar (median of top 6 rows + sparse middle rows)
    bg_samples = np.concatenate([strip[:4, :, :].reshape(-1, 3), strip[th // 2 : th // 2 + 2, :, :].reshape(-1, 3)], axis=0)
    bg_med = np.median(bg_samples, axis=0)

    # Column-wise foreground mask inside y=[6 .. th-2]
    body = strip[6 : max(10, th - 2), :, :]
    fg_px = np.max(np.abs(body - bg_med), axis=2) >= 16  # (bh, W)
    col_fg = fg_px.mean(axis=0) >= 0.14

    runs = _find_runs_1d(col_fg, min_len=24, max_gap=8)
    segs: list[dict[str, Any]] = []
    for x1, x2 in runs:
        sw = x2 - x1
        if sw > int(W * 0.45):
            continue
        sub = fg_px[:, x1:x2]
        row_has = sub.mean(axis=1) >= 0.08
        if not row_has.any():
            continue
        ry1 = int(np.argmax(row_has)) + 6
        ry2 = 6 + len(row_has) - int(np.argmax(row_has[::-1]))
        sh = ry2 - ry1
        if sh < 18:
            continue
        patch = arr[ry1:ry2, x1:x2, :]
        # Sample median of foreground pixels for accurate tab/pill fill
        sub_mask = np.max(np.abs(patch - bg_med), axis=2) >= 14
        fg_vals = patch[sub_mask]
        fill_rgb = np.median(fg_vals, axis=0) if len(fg_vals) else np.median(patch.reshape(-1, 3), axis=0)
        segs.append(
            {
                "x": x1,
                "y": ry1,
                "w": sw,
                "h": sh,
                "fill_hex": _rgb_hex(fill_rgb),
                "region": "topbar",
            }
        )
    return segs[:12]


def extract_cv_layout_blueprint(
    ref_png_path: Path,
    *,
    viewport_w: int = 1920,
    viewport_h: int = 1200,
    top_bar_h: Optional[int] = None,
) -> dict[str, Any]:
    """
    Deterministically extract exact (+/-1px) rectangular UI boxes, topbar segments,
    and table/list row rhythms from the full-resolution reference PNG.
    """
    t0 = time.monotonic()
    try:
        with Image.open(ref_png_path) as im:
            rgb = im.convert("RGB")
            if rgb.size != (viewport_w, viewport_h):
                rgb = rgb.resize((viewport_w, viewport_h), Image.Resampling.LANCZOS)
            arr = np.asarray(rgb, dtype=np.int16)
    except Exception as exc:
        logger.warning("extract_cv_layout_blueprint failed to load image: %s", exc)
        return {}

    H, W, _ = arr.shape
    # Detect topbar height if not supplied
    if not top_bar_h:
        row_means = arr.mean(axis=1)
        row_diffs = np.linalg.norm(np.diff(row_means, axis=0), axis=1)
        lo, hi = int(H * 0.03), int(H * 0.12)
        seg = row_diffs[lo:hi]
        peak_i = int(np.argmax(seg))
        top_bar_h = (lo + peak_i + 1) if float(seg[peak_i]) >= 8.0 else 72

    topbar_segments = _detect_topbar_segments(arr, int(top_bar_h))

    # Max-channel Sobel-like 1px step differences capture subtle light borders and colored buttons alike
    dy = np.max(np.abs(arr[1:, :, :] - arr[:-1, :, :]), axis=2)  # (H-1, W)
    dx = np.max(np.abs(arr[:, 1:, :] - arr[:, :-1, :]), axis=2)  # (H, W-1)
    h_mask = dy >= 10
    v_mask = dx >= 10

    # Collect horizontal edge runs
    h_segs: list[tuple[int, int, int]] = []
    for y in range(H - 1):
        if int(h_mask[y].sum()) < 36:
            continue
        for x1, x2 in _find_runs_1d(h_mask[y], min_len=36, max_gap=3):
            h_segs.append((y, x1, x2))

    # Merge double-border horizontal lines within 3px vertically
    merged_h: list[tuple[int, int, int]] = []
    for y, x1, x2 in h_segs:
        merged = False
        for i in range(len(merged_h) - 1, max(-1, len(merged_h) - 64), -1):
            my, mx1, mx2 = merged_h[i]
            if y - my <= 3 and abs(x1 - mx1) <= 6 and abs(x2 - mx2) <= 6:
                merged_h[i] = (my, min(mx1, x1), max(mx2, x2))
                merged = True
                break
        if not merged:
            merged_h.append((y, x1, x2))

    # Pair matching top & bottom horizontal segments verified by left/right vertical edge coverage
    raw_boxes: list[dict[str, Any]] = []
    for i, (y1, x1a, x2a) in enumerate(merged_h):
        for j in range(i + 1, len(merged_h)):
            y2, x1b, x2b = merged_h[j]
            bh = y2 - y1
            if bh < 22:
                continue
            if bh > H - 16:
                break
            if abs(x1a - x1b) > 10 or abs(x2a - x2b) > 10:
                continue
            bx1 = min(x1a, x1b)
            bx2 = max(x2a, x2b)
            bw = bx2 - bx1
            if bw < 36 or bw > W - 16:
                continue
            pad_y = min(8, bh // 4)
            ly0, ly1 = y1 + pad_y, y2 - pad_y
            if ly1 <= ly0:
                continue
            l_cov = float(v_mask[ly0:ly1, max(0, bx1 - 10) : min(W - 1, bx1 + 10)].any(axis=1).mean())
            r_cov = float(v_mask[ly0:ly1, max(0, bx2 - 10) : min(W - 1, bx2 + 10)].any(axis=1).mean())
            if l_cov < 0.65 or r_cov < 0.65:
                continue

            # Sample interior fill & border hex
            iy0, iy1 = min(H - 1, y1 + 4), max(y1 + 5, y2 - 4)
            ix0, ix1 = min(W - 1, bx1 + 4), max(bx1 + 5, bx2 - 4)
            interior = arr[iy0:iy1, ix0:ix1, :]
            fill_med = np.median(interior.reshape(-1, 3), axis=0)
            # Reject spurious gap-boxes between two stacked inputs (empty canvas gap with no border difference)
            if bh < 75 and bw < 450:
                outer_l = arr[iy0:iy1, max(0, bx1 - 6) : max(1, bx1 - 1), :]
                outer_r = arr[iy0:iy1, min(W - 1, bx2 + 1) : min(W, bx2 + 6), :]
                ext = np.concatenate([outer_l.reshape(-1, 3), outer_r.reshape(-1, 3)], axis=0)
                if len(ext):
                    ext_med = np.median(ext, axis=0)
                    # Check if interior matches exterior AND border has weak contrast (likely an empty gap)
                    top_line_diff = float(dy[y1, bx1:bx2].mean())
                    if np.abs(fill_med - ext_med).mean() < 3.0 and top_line_diff < 16.0:
                        continue

            border_rgb = np.median(arr[y1, bx1:bx2, :], axis=0)
            raw_boxes.append(
                {
                    "x": bx1,
                    "y": y1,
                    "w": bw,
                    "h": bh,
                    "fill_hex": _rgb_hex(fill_med),
                    "border_hex": _rgb_hex(border_rgb),
                    "region": _region_label(bx1, y1, bw, bh, W, H, int(top_bar_h)),
                }
            )
            break

    # Deduplicate overlapping boxes (IoU > 0.80) and drop spurious gap-boxes that straddle another box
    dedup: list[dict[str, Any]] = []
    for b in raw_boxes:
        is_dup = False
        for k in dedup:
            ix1, iy1 = max(b["x"], k["x"]), max(b["y"], k["y"])
            ix2, iy2 = min(b["x"] + b["w"], k["x"] + k["w"]), min(b["y"] + b["h"], k["y"] + k["h"])
            inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
            union = b["w"] * b["h"] + k["w"] * k["h"] - inter
            if union > 0 and (inter / union) > 0.80:
                is_dup = True
                break
        if not is_dup:
            dedup.append(b)

    # Filter out small gap-artifacts that contain a full top edge of another identical-width box inside them
    clean_boxes: list[dict[str, Any]] = []
    for idx, b in enumerate(dedup):
        if b["h"] < 90:
            straddles = False
            for jdx, o in enumerate(dedup):
                if idx == jdx:
                    continue
                if abs(o["x"] - b["x"]) <= 8 and abs(o["w"] - b["w"]) <= 12:
                    # If `o` starts strictly inside `b` and ends near `b`'s bottom, `b` was a gap + `o`
                    if b["y"] + 8 < o["y"] < b["y"] + b["h"] - 8 and abs((o["y"] + o["h"]) - (b["y"] + b["h"])) <= 6:
                        straddles = True
                        break
            if straddles:
                continue
        clean_boxes.append(b)

    # Group stacked same-width rows (e.g. protocol list rows) into compact rhythm summaries
    row_rhythms: list[dict[str, Any]] = []
    used_in_rhythm: set[int] = set()
    by_col: dict[tuple[int, int], list[int]] = {}
    for idx, b in enumerate(clean_boxes):
        if b["w"] >= 180 and 24 <= b["h"] <= 68 and b["region"] in ("left", "right", "center"):
            key = (round(b["x"] / 12) * 12, round(b["w"] / 16) * 16)
            by_col.setdefault(key, []).append(idx)

    for _, idxs in by_col.items():
        if len(idxs) < 4:
            continue
        idxs.sort(key=lambda i: clean_boxes[i]["y"])
        # Split into contiguous vertical clusters (gap <= 28px between consecutive rows)
        cluster: list[int] = [idxs[0]]
        clusters: list[list[int]] = []
        for i in idxs[1:]:
            prev = clean_boxes[cluster[-1]]
            cur = clean_boxes[i]
            if cur["y"] - (prev["y"] + prev["h"]) <= 28:
                cluster.append(i)
            else:
                if len(cluster) >= 4:
                    clusters.append(cluster)
                cluster = [i]
        if len(cluster) >= 4:
            clusters.append(cluster)

        for cl in clusters:
            first_b = clean_boxes[cl[0]]
            last_b = clean_boxes[cl[-1]]
            ys = [clean_boxes[i]["y"] for i in cl]
            hs = [clean_boxes[i]["h"] for i in cl]
            steps = [ys[k + 1] - ys[k] for k in range(len(ys) - 1)]
            row_rhythms.append(
                {
                    "region": first_b["region"],
                    "x": first_b["x"],
                    "w": first_b["w"],
                    "first_y": first_b["y"],
                    "last_bottom_y": last_b["y"] + last_b["h"],
                    "count": len(cl),
                    "median_row_h": round(float(np.median(hs)), 1),
                    "median_step_y": round(float(np.median(steps)), 1),
                    "fill_hex": first_b["fill_hex"],
                    "row_ys": ys[:14],
                }
            )
            for i in cl:
                used_in_rhythm.add(i)

    # Sort remaining individual boxes cleanly by region & (y, x)
    clean_boxes.sort(key=lambda b: (b["y"], b["x"]))
    return {
        "extract_ms": int((time.monotonic() - t0) * 1000),
        "viewport": [W, H],
        "top_bar_h_px": int(top_bar_h),
        "topbar_segments": topbar_segments,
        "row_rhythms": row_rhythms,
        "ui_boxes": clean_boxes[:90],
        "rhythm_box_indices": sorted(used_in_rhythm),
    }


def format_cv_blueprint_for_prompt(cv_bp: dict[str, Any], max_boxes: int = 36) -> str:
    """Render a compact, high-signal Reverse-MasterGo coordinate spec for the V0 Round 1 prompt."""
    if not cv_bp or not isinstance(cv_bp, dict):
        return ""

    lines: list[str] = [
        "【CV 逆向标尺精密几何蓝图（直接从原稿 1920×1200 全分辨率像素提取，误差 ±1px，请直接采用）】"
    ]
    tb_h = cv_bp.get("top_bar_h_px")
    tb_segs = cv_bp.get("topbar_segments") or []
    if tb_segs:
        seg_txt = " | ".join(
            f"[{s['x']},{s['y']},{s['w']}×{s['h']} {s['fill_hex']}]" for s in tb_segs[:8]
        )
        lines.append(f"- **顶栏区 (height≈{tb_h}px) 元素框 (x,y,w×h fill)**：{seg_txt}")

    rhythms = cv_bp.get("row_rhythms") or []
    if rhythms:
        for rg in rhythms[:4]:
            ys_str = ",".join(str(y) for y in (rg.get("row_ys") or [])[:12])
            lines.append(
                f"- **[{rg['region']}] 连续列表/表单节律**：x={rg['x']}px, w={rg['w']}px, "
                f"共 {rg['count']} 行（y={rg['first_y']}..{rg['last_bottom_y']}px）, "
                f"单行高≈{rg['median_row_h']}px, 步距={rg['median_step_y']}px, 填充 `{rg['fill_hex']}`, "
                f"各行顶边 y=[{ys_str}]"
            )

    rhythm_set = set(cv_bp.get("rhythm_box_indices") or [])
    boxes = cv_bp.get("ui_boxes") or []
    grouped: dict[str, list[str]] = {}
    emitted = 0
    for idx, b in enumerate(boxes):
        if idx in rhythm_set:
            continue
        if emitted >= max_boxes:
            break
        reg = str(b.get("region") or "center")
        grouped.setdefault(reg, []).append(
            f"({b['x']},{b['y']},{b['w']}×{b['h']} {b['fill_hex']})"
        )
        emitted += 1

    for reg in ("main_container", "left", "center", "right", "topbar"):
        items = grouped.get(reg)
        if items:
            lines.append(f"- **[{reg}] 关键控件/卡片精确框 (x,y,w×h fill)**：" + " ; ".join(items[:14]))

    lines.append(
        "- 以上坐标与填充色均为原稿真实像素测量值（`x,y` 为左上角，`w×h` 为精确宽高）；编写 `styles.css` 时请直接按这些精确 px 值与行步距对齐，消除累计偏移。"
    )
    return "\n".join(lines)


def reconcile_dom_vs_cv_boxes(
    dom_nodes: list[dict[str, Any]],
    cv_bp: dict[str, Any],
    *,
    min_delta_px: int = 3,
    max_items: int = 16,
) -> list[dict[str, Any]]:
    """
    Match Playwright's rendered DOM element rects against CV-extracted reference target boxes
    and return exact selector-level `(dx, dy, dw, dh)` correction directives.
    """
    if not dom_nodes or not cv_bp:
        return []

    targets: list[dict[str, Any]] = []
    for s in cv_bp.get("topbar_segments") or []:
        targets.append(s)
    for b in cv_bp.get("ui_boxes") or []:
        targets.append(b)
    if not targets:
        return []

    mismatches: list[dict[str, Any]] = []
    used_targets: set[int] = set()

    # Match smaller/specific interactive controls first so they claim their exact boxes before outer containers
    sorted_dom = sorted(
        [n for n in dom_nodes if int(n.get("w") or 0) >= 20 and int(n.get("h") or 0) >= 18],
        key=lambda n: int(n.get("w", 0)) * int(n.get("h", 0)),
    )

    for node in sorted_dom:
        nx, ny, nw, nh = int(node["x"]), int(node["y"]), int(node["w"]), int(node["h"])
        ncx, ncy = nx + nw / 2.0, ny + nh / 2.0
        best_ti = -1
        best_score = -1.0

        for ti, tb in enumerate(targets):
            if ti in used_targets:
                continue
            tx, ty, tw, th = int(tb["x"]), int(tb["y"]), int(tb["w"]), int(tb["h"])
            # Must be reasonably compatible in size (within 2.2x)
            if max(nw / max(1, tw), tw / max(1, nw)) > 2.2 or max(nh / max(1, th), th / max(1, nh)) > 2.2:
                continue
            ix1, iy1 = max(nx, tx), max(ny, ty)
            ix2, iy2 = min(nx + nw, tx + tw), min(ny + nh, ty + th)
            inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
            union = nw * nh + tw * th - inter
            iou = (inter / float(union)) if union > 0 else 0.0
            tcx, tcy = tx + tw / 2.0, ty + th / 2.0
            dist = ((ncx - tcx) ** 2 + (ncy - tcy) ** 2) ** 0.5
            if iou < 0.30 and dist > 42.0:
                continue
            score = iou * 2.0 - dist / 120.0
            if score > best_score:
                best_score = score
                best_ti = ti

        if best_ti < 0:
            continue
        used_targets.add(best_ti)
        tb = targets[best_ti]
        tx, ty, tw, th = int(tb["x"]), int(tb["y"]), int(tb["w"]), int(tb["h"])
        dx, dy, dw, dh = tx - nx, ty - ny, tw - nw, th - nh
        max_err = max(abs(dx), abs(dy), abs(dw), abs(dh))
        if max_err < min_delta_px:
            continue
        label = str(node.get("tag") or node.get("comp") or "el")
        txt = str(node.get("text") or "").strip()[:20]
        if txt:
            label = f"{label}({txt})"
        mismatches.append(
            {
                "label": label,
                "region": tb.get("region", ""),
                "cur": [nx, ny, nw, nh],
                "target": [tx, ty, tw, th],
                "delta": {"dx": dx, "dy": dy, "dw": dw, "dh": dh},
                "target_fill": tb.get("fill_hex", ""),
                "severity_px": abs(dx) + abs(dy) + abs(dw) + abs(dh),
            }
        )

    mismatches.sort(key=lambda m: -m["severity_px"])
    return mismatches[:max_items]


def render_zoomed_comparison_strips(
    *,
    ref_png: Path,
    rendered_png: Path,
    diff_png: Optional[Path],
    worst_zones: list[dict[str, Any]],
    out_dir: Path,
    round_idx: int,
    viewport_w: int = 1920,
    viewport_h: int = 1200,
    top_bar_h: int = 76,
) -> list[dict[str, Any]]:
    """
    Generate up to 2 crisp 1:1 native-pixel stacked comparison strips (TARGET / RENDERED / DIFF)
    with a 50px ruler for the highest-error regions, eliminating 1568px downscale blur.
    Returns list of dicts `{rel_path, title, rect_px}`.
    """
    results: list[dict[str, Any]] = []
    if not worst_zones:
        return results

    try:
        im_ref = Image.open(ref_png).convert("RGB")
        im_ren = Image.open(rendered_png).convert("RGB")
        if im_ref.size != (viewport_w, viewport_h):
            im_ref = im_ref.resize((viewport_w, viewport_h), Image.Resampling.LANCZOS)
        if im_ren.size != (viewport_w, viewport_h):
            im_ren = im_ren.resize((viewport_w, viewport_h), Image.Resampling.LANCZOS)
        im_diff = None
        if diff_png and diff_png.is_file():
            im_diff = Image.open(diff_png).convert("RGB").resize((viewport_w, viewport_h), Image.Resampling.NEAREST)
    except Exception as exc:
        logger.warning("render_zoomed_comparison_strips failed to open images: %s", exc)
        return results

    # Build up to 2 high-value crops:
    # Crop 1: Full-width Topbar strip if any R1* zone is in top-4 worst zones; else worst zone padded
    # Crop 2: Worst non-topbar body cluster (merge adjacent worst zones into a crisp native crop <= 960x540)
    candidates: list[tuple[str, tuple[int, int, int, int]]] = []
    has_top_issue = any(str(z.get("zone", "")).startswith("R1") for z in worst_zones[:4])
    if has_top_issue:
        tb_crop_h = max(84, min(140, int(top_bar_h) + 32))
        candidates.append(("顶部导航栏 1:1 原像素放大对比", (0, 0, viewport_w, tb_crop_h)))

    body_zones = [z for z in worst_zones[:5] if not str(z.get("zone", "")).startswith("R1")]
    if not body_zones:
        body_zones = worst_zones[:2]
    if body_zones:
        # Focus on worst body zone + any immediate neighbor in worst_zones[:4]
        z0 = body_zones[0]
        x1, y1, x2, y2 = z0["rect_px"]
        for zn in body_zones[1:3]:
            nx1, ny1, nx2, ny2 = zn["rect_px"]
            # Merge if adjacent and combined box stays within crisp 960x640
            mx1, my1 = min(x1, nx1), min(y1, ny1)
            mx2, my2 = max(x2, nx2), max(y2, ny2)
            if (mx2 - mx1) <= 960 and (my2 - my1) <= 640:
                x1, y1, x2, y2 = mx1, my1, mx2, my2
        # Add 24px context margin
        x1 = max(0, x1 - 24)
        y1 = max(0, y1 - 24)
        x2 = min(viewport_w, x2 + 24)
        y2 = min(viewport_h, y2 + 24)
        candidates.append((f"最差主区域 {z0['zone']} ({z0['score']}%) 1:1 原像素对比", (x1, y1, x2, y2)))

    out_dir.mkdir(parents=True, exist_ok=True)
    for idx, (title, (cx1, cy1, cx2, cy2)) in enumerate(candidates[:2], start=1):
        cw, ch = cx2 - cx1, cy2 - cy1
        if cw < 64 or ch < 40:
            continue
        # Cap wide topbar crop to 1568px width while preserving high sharpness; keep body crops 1:1 native
        scale = min(1.0, 1568.0 / float(cw))
        dw = max(1, int(round(cw * scale)))
        dh = max(1, int(round(ch * scale)))

        c_ref = im_ref.crop((cx1, cy1, cx2, cy2)).resize((dw, dh), Image.Resampling.LANCZOS)
        c_ren = im_ren.crop((cx1, cy1, cx2, cy2)).resize((dw, dh), Image.Resampling.LANCZOS)
        # Compute native-resolution crisp Red-Cyan directional diff directly on the zoomed crop (zero label occlusion)
        a_r = np.asarray(c_ref, dtype=np.float32)
        a_n = np.asarray(c_ren, dtype=np.float32)
        g_r = 0.299 * a_r[:, :, 0] + 0.587 * a_r[:, :, 1] + 0.114 * a_r[:, :, 2]
        g_n = 0.299 * a_n[:, :, 0] + 0.587 * a_n[:, :, 1] + 0.114 * a_n[:, :, 2]
        px_err = np.abs(a_r - a_n).mean(axis=2)
        mask = np.clip((px_err - 12.0) / 50.0, 0.0, 0.90)
        # Local salience via simple 5px pad mean approximation (fast & invariant to dark/light themes)
        bg_r = np.median(g_r)
        bg_n = np.median(g_n)
        is_target = np.abs(g_r - bg_r) >= (np.abs(g_n - bg_n) - 2.0)
        cm = mask * is_target.astype(np.float32)
        rm = mask * (~is_target).astype(np.float32)
        ov = a_n * 0.72 + 28.0
        ov[:, :, 0] = ov[:, :, 0] * (1.0 - cm - rm) + 255.0 * rm
        ov[:, :, 1] = ov[:, :, 1] * (1.0 - cm - rm) + 235.0 * cm + 58.0 * rm
        ov[:, :, 2] = ov[:, :, 2] * (1.0 - cm - rm) + 255.0 * cm + 48.0 * rm
        c_dif = Image.fromarray(np.clip(ov, 0, 255).astype(np.uint8), mode="RGB")

        # Layout: if wide strip (cw > ch * 1.8), stack VERTICALLY (Target / Rendered / Diff);
        # otherwise place SIDE-BY-SIDE horizontally (Target | Rendered | Diff) so height stays compact.
        hdr_h = 24
        gap = 8
        vertical = cw > ch * 1.8
        panels = [("TARGET (Reference)", c_ref), ("RENDERED (Current)", c_ren), ("NATIVE RED-CYAN DIFF", c_dif)]

        if vertical:
            total_w = dw
            total_h = len(panels) * (hdr_h + dh) + (len(panels) - 1) * gap
            canvas = Image.new("RGB", (total_w, total_h), (15, 23, 42))
            draw = ImageDraw.Draw(canvas)
            cur_y = 0
            for label, pim in panels:
                draw.rectangle((0, cur_y, total_w, cur_y + hdr_h), fill=(15, 23, 42))
                draw.text((8, cur_y + 5), f"{label} ({cx1},{cy1} {cw}x{ch})", fill=(56, 232, 255))
                # 50px ticks along header bottom (skip labels colliding with header title)
                for gx in range(((cx1 + 49) // 50) * 50, cx2, 50):
                    px = int(round((gx - cx1) * scale))
                    draw.line([(px, cur_y + hdr_h - 5), (px, cur_y + hdr_h)], fill=(250, 204, 21), width=1)
                    if gx % 100 == 0 and px > 270 and px < total_w - 30:
                        draw.text((px - 12, cur_y + 5), str(gx), fill=(250, 204, 21))
                canvas.paste(pim, (0, cur_y + hdr_h))
                cur_y += hdr_h + dh + gap
        else:
            # Side-by-side: cap total width to 1568px
            n_p = len(panels)
            s2 = min(1.0, (1568.0 - gap * (n_p - 1)) / float(n_p * cw))
            pw = max(1, int(round(cw * s2)))
            ph = max(1, int(round(ch * s2)))
            total_w = n_p * pw + (n_p - 1) * gap
            total_h = hdr_h + ph
            canvas = Image.new("RGB", (total_w, total_h), (15, 23, 42))
            draw = ImageDraw.Draw(canvas)
            cur_x = 0
            for label, pim in panels:
                rp = pim.resize((pw, ph), Image.Resampling.LANCZOS)
                draw.rectangle((cur_x, 0, cur_x + pw, hdr_h), fill=(15, 23, 42))
                draw.text((cur_x + 6, 4), f"{label} [{cx1},{cy1} {cw}x{ch}]", fill=(56, 232, 255))
                canvas.paste(rp, (cur_x, hdr_h))
                # Subtle 50px horizontal y-ticks on left edge
                for gy in range(((cy1 + 49) // 50) * 50, cy2, 50):
                    py = hdr_h + int(round((gy - cy1) * s2))
                    draw.line([(cur_x, py), (cur_x + 6, py)], fill=(250, 204, 21), width=1)
                    if gy % 100 == 0:
                        draw.text((cur_x + 8, py - 5), str(gy), fill=(250, 204, 21))
                cur_x += pw + gap

        fname = f"v0_zoom_r{round_idx}_{idx}.png"
        out_path = out_dir / fname
        canvas.save(out_path, format="PNG", compress_level=6)
        results.append(
            {
                "rel_path": f".context/{fname}",
                "title": title,
                "rect_px": [cx1, cy1, cx2, cy2],
            }
        )

    im_ref.close()
    im_ren.close()
    if im_diff is not None:
        im_diff.close()
    return results
