"""Find missed visual assets in an unconfirmed design. No access to page metadata."""
import logging
import re
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image

from app.storage import get_nas_element_image_variant_path

log = logging.getLogger(__name__)


def _features(gray):
    detector = cv2.SIFT_create(3000, contrastThreshold=0.025)
    points, desc = detector.detectAndCompute(gray, None)
    return np.array([pt.pt for pt in points], np.float32), desc


@lru_cache(maxsize=32)
def _template(path, modified):
    with Image.open(path) as im:
        im.thumbnail((560, 560))
        rgba = np.asarray(im.convert("RGBA"))
    gray = cv2.cvtColor(rgba, cv2.COLOR_RGBA2GRAY)
    gray[rgba[:, :, 3] < 200] = 40
    return gray.shape, *_features(gray)


def _locate(shape, scene, template):
    """Accept only distinctive, spatially distributed, near-axis-aligned correspondences."""
    (h, w), u, v = template
    k, d = scene
    if v is None or d is None or len(v) < 12:
        return None
    good = [m for m, n in cv2.BFMatcher().knnMatch(d, v, k=2) if m.distance < .76 * n.distance]
    if len(good) < 12:
        return None
    x = np.float32([u[m.trainIdx] for m in good])
    y = np.float32([k[m.queryIdx] for m in good])
    matrix, mask = cv2.estimateAffinePartial2D(x, y, ransacReprojThreshold=2)
    if matrix is None or mask.sum() < 12:
        return None
    scale, skew = matrix[0, :2]
    if scale <= 0 or abs(skew) > .012 * scale:
        return None
    keep = mask.ravel().astype(bool)
    src, dst = x[keep], y[keep]
    unique = np.unique(src.round(), axis=0)
    if len(unique) < 9 or np.any(np.ptp(unique, axis=0) < np.array([w, h]) * .28):
        return None
    # Refit without rotation. SIFT keypoints use integer pixel centers.
    offset = np.median(dst + .5 - (src + .5) * scale, axis=0)
    bx, by = map(round, offset)
    bw, bh = round(w * scale), round(h * scale)
    height, width = shape
    if min(bx, by) < 0 or bx + bw > width or by + bh > height or min(bw, bh) < 40:
        return None
    if bw * bh > width * height * .36:
        return None
    return len(unique), dict(x=bx, y=by, w=bw, h=bh)


def _photos(gray):
    """Closed rectangular frames with continuous-tone interior and few sharp glyphs."""
    height, width = gray.shape
    edge = cv2.Canny(gray, 12, 24)
    closed = cv2.morphologyEx(edge, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(closed, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for c in sorted(contours, key=cv2.contourArea, reverse=True)[:32]:
        x, y, w, h = cv2.boundingRect(c)
        if not .04 <= w * h / (height * width) <= .32 or min(w, h) < 130:
            continue
        if cv2.contourArea(c) < .9 * w * h or min(x, y, width-x-w, height-y-h) < 2:
            continue
        patch = gray[y+8:y+h-8, x+8:x+w-8]
        diff = cv2.absdiff(patch, cv2.GaussianBlur(patch, (13, 13), 3.0))
        # For richly textured photos, allow more high-frequency contrast only
        # when mid-tone variation is consistently dense, unlike glyph edges.
        texture = (diff > 2).mean()
        sharp = (diff > 45).mean()
        dense = texture > .65 and sharp < texture * .15 and (patch > 245).mean() < .10
        if patch.std() < 28 or texture < .12 or (sharp > .009 and not dense):
            continue
        yield dict(x=x, y=y, w=w, h=h)


def _overlaps(a, b):
    def overlap(pos, length):
        return max(0, min(a[pos]+a[length], b[pos]+b[length]) - max(a[pos], b[pos]))

    inter = overlap("x", "w") * overlap("y", "h")
    small, large = sorted((a["w"]*a["h"], b["w"]*b["h"]))
    return inter >= small * .68 and small >= large * .20


def discover(ref, catalog):
    from app.matching.texture_geometry import snap_photo

    gray = cv2.cvtColor(ref, cv2.COLOR_RGB2GRAY)
    if min(gray.shape) < 80 or gray.size > 8_000_000:
        return []
    found = []
    scene = _features(gray) if catalog else None
    for el in catalog[:24]:
        digest = el.get("image_hash")
        if not el.get("id") or el.get("element_kind") != "texture" or el.get("file_ext") == "svg":
            continue
        if not isinstance(digest, str) or not re.fullmatch("[a-fA-F0-9]{64}", digest):
            continue
        try:
            path = get_nas_element_image_variant_path(digest, "display")
            result = _locate(gray.shape, scene, _template(path, path.stat().st_mtime_ns))
        except (OSError, ValueError, cv2.error):
            log.debug("Skipped unavailable texture", exc_info=True)
            continue
        if result:
            count, rect = result
            found.append((count, rect, el))
    found.sort(key=lambda hit: hit[0], reverse=True)
    found.extend((0, snap_photo(ref, r), {}) for r in _photos(gray))
    accepted = []
    for _, rect, el in found:
        if any(_overlaps(rect, other) for other, _ in accepted):
            continue
        accepted.append((rect, el))
    return accepted


def _empty_duplicate(ref, matched, guess):
    """A displaced proposal overlaps a feature match, with no second object in its exposed area."""
    x, y, w, h = (guess[k] for k in ("x", "y", "w", "h"))
    a, b, c, d = (matched[k] for k in ("x", "y", "w", "h"))
    if min(w, h, c, d) < 64 or not (0.65 < w/c < 1.45 and 0.65 < h/d < 1.45):
        return False
    if min(x,y,a,b) < 0 or max(x+w, a+c) > ref.shape[1] or max(y+h, b+d) > ref.shape[0]:
        return False
    overlap = max(0, min(x+w,a+c)-max(x,a)) * max(0, min(y+h,b+d)-max(y,b))
    if overlap < .4 * min(w*h,c*d):
        return False
    # Compare corresponding points in both placements. Ignore pixels where the
    # confirmed image can explain the apparent object in the proposed box.
    patch = cv2.resize(ref[b:b+d, a:a+c], (80,80), interpolation=cv2.INTER_AREA)
    test = cv2.resize(ref[y:y+h, x:x+w], (80,80), interpolation=cv2.INTER_AREA)
    i, j = np.mgrid[:80,:80]
    u, v = x + (j+.5)*w/80, y + (i+.5)*h/80
    exposed = (u<a-2)|(v<b-2)|(u>a+c+2)|(v>b+d+2)
    if exposed.sum() < 600:
        return False
    def spread(img):
        colors = img[exposed]
        return np.max(np.percentile(colors, 95, axis=0)-np.percentile(colors, 5, axis=0))
    return bool(spread(patch)>55 and spread(test)<14)


def supplement(ref, items, catalog, limit):
    """Reconcile automated proposals only. Keep separate instances and controls."""
    try:
        matches = discover(ref, catalog)
    except cv2.error:
        log.warning("Optional visual search skipped", exc_info=True)
        return
    for i, (r, el) in enumerate(matches):
        def same_instance(it):
            box = it.get("rect")
            if not box:
                return False
            if _overlaps(r, box):
                return True
            if (el and str(it.get("matched_element_id")) == str(el["id"])
                    and _empty_duplicate(ref, r, box)):
                return True
            # The model sometimes identifies just one detail of a matched
            # image. Collapse it only for the same asset inside the full box.
            return (bool(el) and str(it.get("matched_element_id")) == str(el["id"])
                    and all(r[k] <= box[k] and box[k]+box[size] <= r[k]+r[size]
                            for k, size in (("x", "w"), ("y", "h"))))

        overlap = [it for it in items if same_instance(it)]
        if any(it.get("element_kind") != "texture" for it in overlap):
            continue
        if not overlap and len(items) >= limit:
            continue
        if not el and (any(it.get("matched_element_id") for it in overlap) or
                       any(it.get("element_kind") == "control" and it.get("rect")
                           and r["x"] <= it["rect"]["x"] < r["x"]+r["w"]
                           and r["y"] <= it["rect"]["y"] < r["y"]+r["h"] for it in items)):
            continue
        proposal = overlap[0].copy() if overlap else {}
        if el or not overlap:
            proposal.update(
                name=(el.get("name") or "独立影像区域")[:60],
                category=(el.get("category") or "设计稿拆解")[:48],
                appearance_desc=(el.get("appearance_desc") or "按原稿区域原尺寸展示")[:600],
                interaction_desc="", effect_desc=(el.get("effect_desc") or "")[:600],
                matched_element_id=str(el["id"]) if el else None,
                matched_element_kind="texture" if el else None,
                match_confidence="high" if el else None,
                match_reason="多点特征与位置一致" if el else None,
            )
        proposal.setdefault("temp_id", f"cmp_visual_{i}_{r['x']}_{r['y']}")
        proposal.update(rect=r, base_width=r["w"], base_height=r["h"], element_kind="texture")
        items[:] = [it for it in items if it not in overlap]
        items.append(proposal)
