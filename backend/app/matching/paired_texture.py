"""Detect small paired luminous textures separated by a foreground object."""

import cv2
import numpy as np


def paired_regions(ref, anchors):
    height, width = ref.shape[:2]
    if min(height, width) < 320 or height * width > 5_000_000:
        return
    scale = max(1, round(min(height, width) / 300))
    small = cv2.resize(ref, (width // scale, height // scale), interpolation=cv2.INTER_AREA).astype(
        np.float32
    )
    local = small - cv2.GaussianBlur(small, (0, 0), 6)
    active = local.max(2) > 14
    for x, y, w, h in anchors:
        active[max(0, y // scale) : (y + h) // scale, max(0, x // scale) : (x + w) // scale] = False
    closed = cv2.morphologyEx(active.astype("uint8"), cv2.MORPH_CLOSE, np.ones((4, 7), np.uint8))
    groups = []
    for c in cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        if not (
            1.45 < w / h < 5
            and 0.065 * width < w * scale < 0.27 * width
            and 0.035 * height < h * scale < 0.19 * height
        ):
            continue
        mask = active[y : y + h, x : x + w]
        if not 0.08 < mask.mean() < 0.43:
            continue
        colors = local[y : y + h, x : x + w][mask]
        tone = np.median(colors, axis=0)
        if np.ptp(tone) < 7 or np.percentile(colors, 98) < 35:
            continue
        groups.append((x * scale, y * scale, w * scale, h * scale, tone))
    for l, t, w, h, color in groups:
        for r, b, u, v, other in groups:
            gap = r - l - w
            if not 0.5 * min(w, u) < gap < 4 * max(w, u) or not 0.5 < w / u < 2:
                continue
            if abs(t + h / 2 - b - v / 2) > 0.45 * max(h, v) or abs(color - other).mean() > 18:
                continue
            center = (l + w + r) / 2
            if not any(
                x <= center <= x + aw and y <= t + h / 2 <= y + ah and aw > 0.42 * gap
                for x, y, aw, ah in anchors
            ):
                continue
            pad = round(0.5 * max(h, v))
            y0 = max(0, min(t, b) - pad)
            y1 = min(height, max(t + h, b + v) + pad)
            a, d = max(0, l - pad), min(width, r + u + pad)
            left, right = l + w + pad, r - pad
            for x, y, aw, ah in anchors:
                if y >= y1 or y + ah <= y0:
                    continue
                if x <= center <= x + aw:
                    left = min(left, x)
                    right = max(right, x + aw)
            if (
                left - a < 0.8 * w
                or d - right < 0.8 * u
                or left >= right
                or (d - a) * (y1 - y0) > width * height * 0.16
            ):
                continue
            if any(
                y < y1 and y + ah > y0 and ((x < left and x + aw > a) or (x < d and x + aw > right))
                for x, y, aw, ah in anchors
            ):
                continue
            yield (a, y0, left - a, y1 - y0), (right, y0, d - right, y1 - y0)


def supplement_pairs(ref, items, lines, limit):
    anchors = [
        (max(0, x - h), max(0, y - h // 3), w + 2 * h, h + 2 * (h // 3)) for _, x, y, w, h, *_ in lines
    ]
    for item in items:
        r = item.get("rect")
        if r and (item.get("matched_element_id") or item.get("element_kind") == "control"):
            anchors.append(tuple(r[k] for k in ("x", "y", "w", "h")))
    if not anchors:
        return
    for first, second in paired_regions(ref, anchors):
        x, y, w, h = first
        span = second[0] + second[2] - x
        replaced = []
        for it in items:
            box = it.get("rect")
            if not box:
                continue
            a, b, c, d = (box[k] for k in ("x", "y", "w", "h"))
            if min(y + h, b + d) - max(y, b) < 0.4 * min(h, d):
                continue
            if not any(min(l + u, a + c) - max(l, a) > 0.35 * min(u, c) for l, _, u, _ in (first, second)):
                continue
            if (
                it.get("matched_element_id")
                or it.get("element_kind") != "texture"
                or d > h * 1.6
                or c > 1.4 * span
                or c < w * 0.48
            ):
                break
            replaced.append(it)
        else:
            if len(items) - len(replaced) + 2 > limit:
                return
            items[:] = [i for i in items if i not in replaced]
            for side, (a, b, c, d) in zip(("左", "右"), (first, second)):
                items.append(
                    dict(
                        temp_id=f"cmp_light_{a}_{b}",
                        name=f"{side}侧光纹",
                        category="设计稿拆解",
                        appearance_desc="独立装饰纹理，前景另行排版",
                        interaction_desc="",
                        effect_desc="四边羽化，保留原色，禁止滤色或重复绘制",
                        element_kind="texture",
                        base_width=c,
                        base_height=d,
                        rect=dict(x=a, y=b, w=c, h=d),
                        matched_element_id=None,
                        matched_element_kind=None,
                        match_confidence=None,
                        match_reason=None,
                    )
                )
            return
