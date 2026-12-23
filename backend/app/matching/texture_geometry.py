"""Image-only checks for suggested texture matches, before user confirmation."""

from __future__ import annotations

import numpy as np
from PIL import Image


def _edge_match(ref, asset, rect):
    """Match distinctive edges across scale, ignoring transparent margins."""
    import cv2

    x, y, w, h = (rect[k] for k in ("x", "y", "w", "h"))
    if min(w, h) < 72 or max(w, h) > max(ref.shape[:2]) * 0.65:
        return None
    ratio = asset.width / asset.height
    fit = min(w, h * ratio)
    if fit < 64 or not 0.33 < ratio < 3:
        return None
    # Bounded local search only. Ignore any candidate cut off by the viewport.
    mx, my = min(260, int(w * 0.62)), min(260, int(h * 0.62))
    x0, y0 = max(0, x - mx), max(0, y - my)
    crop = ref[y0 : y + h + my, x0 : x + w + mx]

    def detail(gray):
        blur = cv2.GaussianBlur(gray, (0, 0), 2.5)
        return gray.astype(np.float32) - blur

    region = detail(
        cv2.resize(cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY), None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    )
    thumb = asset.copy()
    thumb.thumbnail((480, 480))
    a = np.array(thumb.convert("RGBA"))
    gray = cv2.cvtColor(a[:, :, :3], cv2.COLOR_RGB2GRAY)
    gray = np.where(a[:, :, 3] > 220, gray, 80).astype(np.uint8)
    best = None
    for width in np.unique(np.round(fit * np.geomspace(0.68, 1.83, 32) * 0.5).astype(int)):
        height = round(width / ratio)
        if width > region.shape[1] or height > region.shape[0] or min(width, height) < 25:
            continue
        patch = detail(cv2.resize(gray, (width, height), interpolation=cv2.INTER_AREA))
        if patch.std() < 5:
            continue
        response = cv2.matchTemplate(region, patch, cv2.TM_CCOEFF_NORMED)
        _, confidence, _, (i, j) = cv2.minMaxLoc(response)
        if confidence < 0.57 or (best and confidence < best[0]):
            continue
        bx, by = x0 + 2 * i, y0 + 2 * j
        if abs(bx + width - x - w / 2) > w * 0.4 or abs(by + height - y - h / 2) > h * 0.4:
            continue
        if bx + 2 * width > ref.shape[1] or by + 2 * height > ref.shape[0]:
            continue
        best = (confidence, dict(x=bx, y=by, w=int(2 * width), h=int(2 * height)))
    return best


def refine_texture(ref: np.ndarray, asset: Image.Image, rect: dict) -> tuple[dict, bool]:
    """Return an estimated full image box and whether the suggested match is plausible."""
    left, top, w, h = (rect[k] for k in ("x", "y", "w", "h"))
    if min(w, h) < 32:
        return rect, True
    area = ref[top : top + h, left : left + w]
    if area.shape[:2] != (h, w):
        return rect, True
    a = np.array(asset.convert("RGBA").resize((96, 96), Image.Resampling.LANCZOS))
    opaque = a[:, :, 3] >= 245
    border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    black = opaque.all() and np.percentile(border[:, :3], 90) < 8
    if opaque.all() and not black:
        # Avoid matching a different photograph solely by its subject. Leave mild
        # differences and small icons alone. Rejected matches use the original crop.
        if w * h >= 0.08 * ref.shape[0] * ref.shape[1]:
            target = np.asarray(Image.fromarray(area).resize((96, 96)), dtype=float)
            source = a[:, :, :3].astype(float)
            center = np.s_[10:-10, 10:-10]
            x, y = target[center], source[center]
            mismatch = np.abs(x - y).mean()
            if mismatch > 60 and max(x.std(), y.std()) > 30 and min(x.std(), y.std()) < 15:
                return rect, False
            if min(x.std(), y.std()) > 15 and mismatch > 34:
                if np.corrcoef(x.ravel(), y.ravel())[0, 1] < 0.6:
                    return rect, False
        return rect, True
    # A very wide proposal can include adjacent decoration. Require
    # independent edge evidence before shrinking to a smaller shared motif.
    if black and max(w / h, h / w) > 1.6 * max(asset.width / asset.height, asset.height / asset.width):
        match = _edge_match(ref, asset, rect)
        if match is not None:
            return match[1], True
    if black:
        bg = np.median(np.concatenate([area[0], area[-1], area[:, 0], area[:, -1]]), axis=0)
        a[:, :, :3] = 255 - (255 - a[:, :, :3]) * (1 - bg / 255.0)
    elif opaque.mean() < 0.12 or opaque.mean() > 0.88:
        return rect, True
    y, x = np.where(opaque)
    sample = np.linspace(0, len(x) - 1, 320).astype(int)
    x, y = x[sample], y[sample]
    rgb = a[y, x, :3].astype(np.float32)
    if rgb.std(axis=0).mean() < 18:
        return rect, True
    u, v = (x + 0.5) / 96 - 0.5, (y + 0.5) / 96 - 0.5
    ratio = asset.height / asset.width
    cx, cy = left + w / 2, top + h / 2
    contain = min(w, h / ratio)

    def score(xx, yy, ss):
        i = np.floor(xx[:, None] + ss[:, None] * u).astype(int)
        j = np.floor(yy[:, None] + ss[:, None] * ratio * v).astype(int)
        valid = (i >= 0) & (j >= 0) & (i < ref.shape[1]) & (j < ref.shape[0])
        diff = np.abs(ref[j.clip(0, ref.shape[0] - 1), i.clip(0, ref.shape[1] - 1)] - rgb).mean(axis=2)
        return np.where(valid, diff, 255).mean(axis=1)

    def search(xs, ys, sizes):
        grid = np.array(np.meshgrid(xs, ys, sizes)).reshape(3, -1)
        losses = np.concatenate([score(*chunk) for chunk in np.array_split(grid, 24, axis=1)])
        k = losses.argmin()
        return *grid[:, k], losses[k]

    initial = score(np.array([cx]), np.array([cy]), np.array([contain]))[0]
    offset = np.linspace(-0.28, 0.28, 21) * max(w, h)
    xx, yy, size, err = search(
        cx + offset, cy + offset, np.linspace(0.65 * contain, 1.8 * max(w, h / ratio), 27)
    )
    for step in (3, 1):
        delta = np.arange(-5, 6) * step
        xx, yy, size, err = search(xx + delta, yy + delta, size + delta)
    x0, y0, nw, nh = map(round, (xx - size / 2, yy - size * ratio / 2, size, size * ratio))
    if (
        min(x0, y0) < 0
        or x0 + nw > ref.shape[1]
        or y0 + nh > ref.shape[0]
        or not 0.55 * w <= nw <= 1.85 * w
        or not 0.55 * h <= nh <= 1.85 * h
        or err > 24
        or err > initial * 0.75
    ):
        return rect, True
    return dict(x=x0, y=y0, w=nw, h=nh), True


def snap_photo(ref: np.ndarray, rect: dict) -> dict:
    """Locate straight photo edges near the proposal, leaving weak edges unchanged."""
    x, y, w, h = (rect[k] for k in ("x", "y", "w", "h"))
    if not 0.08 <= w * h / (ref.shape[0] * ref.shape[1]) <= 0.48:
        return rect

    def edge(a, center, radius, direction):
        lo, hi = max(0, center - radius - 1), min(len(a), center + radius)
        if hi - lo < 2:
            return center
        delta = np.diff(a[lo:hi].astype(np.int16), axis=0)
        change = np.max(np.abs(delta), axis=2)
        # Texture may contain strong gradients everywhere. Require consistent
        # contrast direction across a proposed straight boundary.
        coherent = np.abs(delta.mean(axis=1)).max(axis=1) / np.maximum(1, change.mean(axis=1))
        support = (change > 15).mean(axis=1)
        # Distance breaks ties between nested borders. Suppress thin lines like
        # scroll indicators by comparing colors on both sides of the edge.
        idx = np.arange(len(support)) + lo + 1
        sides = np.abs(a[np.maximum(idx - 10, 0)].astype(np.int16) - a[np.minimum(idx + 9, len(a) - 1)])
        wide = (sides.max(axis=2) > 15).mean(axis=1)
        strength = np.minimum(change.mean(axis=1) / 100, 1)
        # Prefer the inner edge of a nested frame if both are plausible.
        candidates = np.where((support > 0.62) & (wide > 0.55) & (coherent > 0.45))[0]
        if len(candidates) == 0:
            return center
        scores = support + wide * 0.4 + strength * 0.16 - np.abs(idx - center) * 0.006
        top = candidates[scores[candidates] >= scores[candidates].max() - 0.28]
        peak = top[-1] if direction > 0 else top[0]
        near = candidates[np.abs(idx[candidates] - idx[peak]) <= 3]
        peak = near[scores[near].argmax()]
        return int(lo + peak + 1) if support[peak] > 0.62 else center

    rows = ref[:, x + w // 8 : x + w - w // 8]
    cols = ref[y + h // 8 : y + h - h // 8].transpose(1, 0, 2)
    x1, x2 = (edge(cols, pos, min(60, w // 10), d) for pos, d in ((x, 1), (x + w, -1)))
    y1, y2 = (edge(rows, pos, min(60, h // 10), d) for pos, d in ((y, 1), (y + h, -1)))
    return dict(x=x1, y=y1, w=x2 - x1, h=y2 - y1)
