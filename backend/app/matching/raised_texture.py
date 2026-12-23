"""Recover decorated cards with asymmetric transparent margins in repeated rows."""

import cv2
import numpy as np

from app.matching.layered_assets import template


def fit(ref, raw, frame):
    _, x, y, w, h, *_ = frame
    dest = ref
    _, (ax, ay, rw, rh), _ = template(raw)
    im = raw.convert("RGBA")
    im.thumbnail((320, 320))
    src = np.asarray(im).astype("float32")
    bg = np.median(dest[y : y + h, max(0, x - 12) : x - 4], axis=(0, 1)).astype("float32")
    tex = src[:, :, :3] * src[:, :, 3:] / 255 + bg * (1 - src[:, :, 3:] / 255)

    def feature(a):
        g = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY)
        return cv2.GaussianBlur(g, (3, 3), 0) - cv2.GaussianBlur(g, (0, 0), 4)

    out = []
    for r in (0.84, 0.89, 0.94, 0.99, 1.04, 1.09):
        W = round(r * w * rw)
        H = round(W * im.height / im.width)
        l = max(0, round(x + w / 2 - W / 2 - w * 0.18))
        t = max(0, round(y + h - H - h * 0.08))
        a = dest[t : y + h + round(h * 0.08), l : x + w // 2 + W // 2 + round(0.18 * w)].astype("float32")
        if a.shape[1] < W or a.shape[0] < H:
            continue
        b = feature(cv2.resize(tex, (W, H), interpolation=cv2.INTER_LINEAR))
        v = cv2.matchTemplate(feature(a), b, cv2.TM_CCOEFF_NORMED)
        _, score, _, (xx, yy) = cv2.minMaxLoc(v)
        out.append((round(score, 3), [xx + l, yy + t, W, H]))
    return sorted(out, reverse=True)[:2]


def raised(ref, frames, candidates):
    for frame in frames:
        _, x, y, w, h, *_ = frame
        if x < 14 or y < 2 * h or h < 50:
            continue
        neighbors = [r[3] for r in frames if abs(r[2] + r[4] - y - h) < h * 0.12 and abs(r[1] - x) < 4 * w]
        if len(neighbors) < 3 or not 1.18 * np.median(neighbors) < w < 1.8 * np.median(neighbors):
            continue
        # Find a continuous band of thin vertical highlights above the face.
        strip = ref[y - 2 * h : y, x : x + w].astype(np.float32)
        band = (strip - cv2.GaussianBlur(strip, (21, 1), 4)).max(2)
        support = (band > 8).mean(1)
        active = np.flatnonzero(np.convolve(support, np.ones(9) / 9, "same") > 0.07)
        if not len(active) or active[-1] < 1.85 * h:
            continue
        run = np.split(active, np.flatnonzero(np.diff(active) > 4) + 1)[-1]
        if len(run) < 0.26 * h:
            continue
        hits = []
        for key, im in candidates.items():
            for score, box in fit(ref, im, frame)[:1]:
                l, t, bw, bh = box
                if (
                    score > 0.225
                    and l >= 0
                    and t >= 0
                    and l + bw <= ref.shape[1]
                    and t + bh <= ref.shape[0]
                    and abs(t + bh - y - h) < h * 0.06
                    and abs(l + bw / 2 - x - w / 2) < 0.12 * w
                ):
                    hits.append((score, key, box))
        hits.sort(reverse=True)
        if hits and (len(hits) == 1 or hits[0][0] - hits[1][0] > 0.04):
            score, key, box = hits[0]
            extra = None
            top = int(y - 2 * h + run[0])
            bottom = int(box[1] + box[3] * 0.28)
            if bottom - top > h * 0.6:
                extra = (x, top, w, bottom - top)
            yield [x, y, w, h], key, box, extra


def add_trail(items, lines, extra, limit):
    if not extra or len(items) >= limit:
        return
    x, y, w, h = extra
    if any(x < a + c and a < x + w and y < b + d and b < y + h for _, a, b, c, d, *_ in lines):
        return
    for it in items:
        r = it.get("rect")
        if not r:
            continue
        dx = min(x + w, r["x"] + r["w"]) - max(x, r["x"])
        dy = min(y + h, r["y"] + r["h"]) - max(y, r["y"])
        if dx > 0 and dy > 0 and (it.get("element_kind") == "control" or dx * dy > 0.4 * w * h):
            return
    items.append(
        dict(
            temp_id=f"cmp_trail_{x}_{y}",
            name="竖向光束",
            category="设计稿拆解",
            appearance_desc="连续细光线，置于卡面后方，沿用原图坐标",
            interaction_desc="",
            effect_desc="四边羽化，原色显示",
            element_kind="texture",
            base_width=w,
            base_height=h,
            rect=dict(x=x, y=y, w=w, h=h),
            matched_element_id=None,
            matched_element_kind=None,
            match_confidence=None,
            match_reason=None,
        )
    )
