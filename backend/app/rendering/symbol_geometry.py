"""Locate cross glyphs around predicted centers of small absolute controls."""

import cv2
import numpy as np


def locate_cross(gray, x, y, size):
    # Ignore small text strokes and accept only strong, isolated diagonals.
    h, w = gray.shape
    radius = round(size * 0.85)
    a, b = max(0, round(x) - radius), max(0, round(y) - radius)
    region = gray[b : min(h, round(y) + radius), a : min(w, round(x) + radius)]
    if min(region.shape) < 16:
        return
    best = 0.64
    result = None
    for side in range(max(9, round(size * 0.21)), min(37, round(size * 0.55), min(region.shape) - 3), 2):
        mask = np.zeros((side + 6, side + 6), np.uint8)
        if min(region.shape) < len(mask):
            continue
        for i, j in [(3, side + 2), (side + 2, 3)]:
            cv2.line(mask, (3, i), (side + 2, j), 255, max(1, side // 10), lineType=cv2.LINE_AA)
        corr = cv2.matchTemplate(region, mask, cv2.TM_CCOEFF_NORMED)
        _, score, _, (u, v) = cv2.minMaxLoc(abs(corr))
        left, top = a + u + len(mask) // 2, b + v + len(mask) // 2
        score -= 0.12 * np.hypot(left - x, top - y) / size
        if score > best:
            best = score
            result = (left, top, side)
    return result


def locate_chevron(gray, cx, cy, size, direction):
    """Check a small neighborhood for two diagonal strokes meeting at the tip."""
    radius = round(size * 0.87)
    l, t = max(0, round(cx) - radius), max(0, round(cy) - radius)
    if cx < 0 or cy < 0 or cx >= gray.shape[1] or cy >= gray.shape[0]:
        return
    region = gray[t : round(cy) + radius, l : round(cx) + radius]
    best, center = 0.70, None
    for half in range(max(5, round(size * 0.13)), min(25, round(size * 0.38)) + 1):
        shape = np.zeros((2 * half + 9, half + 9), np.uint8)
        if any(a > b for a, b in zip(shape.shape, region.shape)):
            continue
        points = np.array([[4, 4], [4 + half, 4 + half], [4, 4 + 2 * half]], dtype=np.int32)
        cv2.polylines(shape, [points], False, 255, max(1, round(half / 6)), cv2.LINE_AA)
        if direction < 0:
            shape = shape[:, ::-1]
        corr = cv2.matchTemplate(region, shape, cv2.TM_CCOEFF_NORMED)
        _, value, _, (x, y) = cv2.minMaxLoc(abs(corr))
        u, v = l + x + 4 + half / 2, t + y + 4 + half
        value -= 0.14 * np.hypot(u - cx, v - cy) / size
        if value > best:
            best, center = value, (u, v)
    return center


def _ring(gray, cx, cy, size):
    """Find a complete circular contrast boundary around a confirmed glyph."""
    angles = np.arange(48) * (2 * np.pi / 48)
    dx, dy = np.cos(angles), np.sin(angles)
    radii = np.arange(round(0.37 * size), round(0.70 * size) + 1)
    offsets = np.arange(-4, 5)
    x, y, r = np.meshgrid(round(cx) + offsets, round(cy) + offsets, radii)
    valid = (x >= r + 3) & (x + r + 3 < gray.shape[1]) & (y >= r + 3) & (y + r + 3 < gray.shape[0])
    if not valid.any():
        return
    x, y, r = (a[valid][:, None] for a in (x, y, r))

    def sample(delta):
        i = np.rint(y + (r + delta) * dy).astype(int)
        j = np.rint(x + (r + delta) * dx).astype(int)
        return gray[i, j].astype(np.float32)

    diff = sample(-2) - sample(2)
    polarity = np.sign(np.median(diff, axis=1, keepdims=True))
    support = (diff * polarity > 8).mean(axis=1)
    strength = np.clip((sample(-1) - sample(1)) * polarity, 0, 30).mean(axis=1)
    best = (strength * support).argmax()
    if support[best] >= 0.86 and strength[best] >= 7:
        return int(x[best, 0]), int(y[best, 0]), int(2 * r[best, 0])


def _place(ref, node, box, tx, ty):
    x, y, w, h, _, _, ox, oy = box
    props = {}
    if node.get("circle"):
        ring = _ring(ref, tx, ty, w)
        if ring:
            tx, ty, side = ring
            if abs(side - w) >= 3:
                props.update(width=f"{side}px", height=f"{side}px")
                w = h = side
    props.update(left=f"{round(ox + tx - x - w/2)}px", top=f"{round(oy + ty - y - h/2)}px")
    return props


def _arrow_position(ref, node):
    x, y, w, h, px, py, ox, oy = node["chevron"]
    cx, cy = x + w / 2, y + h / 2
    if locate_chevron(ref, cx, cy, w, node["direction"]):
        return
    hits = set()
    for dx, dy in {(px, 0), (0, py), (px, py)}:
        if max(abs(dx), abs(dy)) < w:
            continue
        found = locate_chevron(ref, cx - dx, cy - dy, w, node["direction"])
        if found:
            hits.add(found)
    if len(hits) == 1:
        tx, ty = hits.pop()
        return _place(ref, node, node["chevron"], tx, ty)


def controls(ref, nodes, rendered=None):
    rules = {}
    for node in nodes:
        if 'symbol' in node and rendered is not None:
            x,y,w,h,px,py,_,_=node['symbol']
            cx,cy=x+w/2,y+h/2
            if max(abs(px),abs(py))<w or min(cx,cy)<0 or cx>=ref.shape[1] or cy>=ref.shape[0]:
                continue
            # Check the actual browser glyph. SVG and pseudo-elements have no textContent.
            hit=locate_cross(rendered,cx,cy,w)
            if hit and np.hypot(hit[0]-cx,hit[1]-cy)<w*.16:
                node={**node,'cross':node['symbol']}
            else:
                dirs=[]
                for sign in (-1,1):
                    hit=locate_chevron(rendered,cx,cy,w,sign)
                    if hit and np.hypot(hit[0]-cx,hit[1]-cy)<w*.2:
                        dirs.append(sign)
                if len(dirs)!=1:
                    continue
                node={**node,'chevron':node['symbol'],'direction':dirs[0]}
        if "chevron" in node:
            props = _arrow_position(ref, node)
            if props:
                rules[node["sel"]] = props
            continue
        if "cross" not in node:
            continue
        x, y, w, h, px, py, ox, oy = node["cross"]
        current = locate_cross(ref, x + w / 2, y + h / 2, w)
        if current and node.get("circle"):
            props = _place(ref, node, node["cross"], *current[:2])
            if "width" in props:
                rules[node["sel"]] = props
        if current or max(abs(px), abs(py)) < w:
            continue
        hits=set()
        for dx,dy in {(px,0),(0,py),(px,py)}:
            if max(abs(dx),abs(dy))<w:
                continue
            target=locate_cross(ref,x+w/2-dx,y+h/2-dy,w)
            if target:
                hits.add(target)
        if len(hits)!=1:
            continue
        cx,cy,side=hits.pop()
        rules[node["sel"]] = _place(ref, node, node["cross"], cx, cy)
    return rules


def ornament(ref, rendered, lines):
    """A small, highly saturated symmetric mark next to a heading. Reject letters and lines."""
    for _, x, y, w, h, *_ in lines:
        if h < 32 or w < 2 * h or x < 1.25 * h or y < h // 3:
            continue
        a, b = x - round(1.22 * h), y - h // 3
        box = ref[b : y + h, a : x - 3]
        if not box.size:
            continue
        delta = abs(box.astype("float32") - np.median(box, axis=(0, 1)))
        mask = (delta.max(2) > 70).astype("uint8")
        for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            l, t, bw, bh = cv2.boundingRect(c)
            if not (
                0.32 * h < bw < 0.9 * h
                and 0.86 < bw / bh < 1.15
                and 0.22 < cv2.contourArea(c) / (bw * bh) < 0.7
            ):
                continue
            if min(l, t, box.shape[1] - l - bw, box.shape[0] - t - bh) < 2:
                continue
            shape = mask[t : t + bh, l : l + bw]
            if any(
                cv2.matchTemplate(shape, q, cv2.TM_CCORR_NORMED)[0, 0] < 0.82
                for q in (shape[::-1], shape[:, ::-1])
            ):
                continue
            if shape[bh // 2, bw // 2] == 0:
                continue
            poly = cv2.approxPolyDP(c, 0.035 * bw, True).reshape(-1, 2)
            if not 6 <= len(poly) <= 14:
                continue
            rgb = np.median(box[t : t + bh, l : l + bw][shape != 0], axis=0).astype(int)
            if np.ptp(rgb) < 65:
                continue
            actual = rendered[b : y + h, a : x - 3].astype(float)
            if (abs(actual - np.median(actual, axis=(0, 1))).max(2) > 70).sum() > shape.sum() * 0.22:
                continue
            points = ",".join(f"{u-l}px {v-t}px" for u, v in poly)
            return {
                "body::before": {
                    "position": "fixed",
                    "content": '""',
                    "pointer-events": "none",
                    "z-index": "2147483645",
                    "left": f"{a+l}px",
                    "top": f"{b+t}px",
                    "width": f"{bw}px",
                    "height": f"{bh}px",
                    "background": "#%02x%02x%02x" % tuple(rgb),
                    "clip-path": f"polygon({points})",
                }
            }
    return {}
