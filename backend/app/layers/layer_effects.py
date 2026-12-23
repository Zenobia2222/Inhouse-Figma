"""Recover simple layer masks by comparing two renders with the same DOM."""

import cv2
import numpy as np


def _profile(target, drawn, delta, valid, axis):
    bands = np.array_split(np.arange(len(delta)), 12)
    samples = []
    numerator = ((target - drawn + delta) * delta).sum(2)
    power = np.maximum((delta**2).sum(2), 1)
    for ids in bands:
        v = valid[ids]
        if v.sum() < max(30, 0.12 * v.size):
            continue
        a = (numerator[ids] / power[ids])[v]
        samples.append((ids.mean() / len(delta), np.median(a), np.median(abs(a - np.median(a)))))
    if len(samples) < 8 or np.median([s[2] for s in samples]) > 0.14:
        return
    x, y, _ = np.array(samples).T
    slope, start = np.polyfit(x, y, 1)
    end = start + slope
    if (
        abs(slope) < 0.24
        or min(start, end) < -0.05
        or max(start, end) > 1.15
        or max(start, end) < 0.72
        or np.mean(abs(start + x * slope - y)) > 0.065
    ):
        return
    ramp = np.clip(start + np.arange(len(delta)) * slope / len(delta), 0, 1)
    guess = drawn + (ramp[:, None, None] - 1) * delta
    old = np.mean(abs(target - drawn)[valid])
    new = np.mean(abs(target - guess)[valid])
    if new < 0.64 * old and old - new > 5:
        a, b = np.clip([start, end], 0, 1)
        return {"mask-image": f"linear-gradient({axis}deg,rgba(0,0,0,{a:.3f}),rgba(0,0,0,{b:.3f}))"}


def _instance_opacity(goal, view, delta, valid, opacity):
    """Fit the contribution of one texture after compositing, not of its text or parent."""
    if not 0 < opacity <= 1:
        return
    # Sample alternating spatial blocks and require agreement on held-out blocks.
    y, x = np.nonzero(valid)
    fit = ((x // 12 + y // 12) % 2) == 0
    if min(fit.sum(), (~fit).sum()) < 120:
        return
    change = delta[y, x]
    error = goal[y, x] - view[y, x]
    ratios = 1 + (error * change).sum(1) / np.maximum(1, (change**2).sum(1))
    ratio = float(np.median(ratios[fit]))
    alpha = opacity * ratio
    if not 0.32 <= alpha <= 1 or abs(ratio - 1) < 0.09:
        return
    test = ~fit
    if np.median(abs(ratios[test] - ratio)) > 0.14:
        return
    before = np.mean(abs(error[test]))
    after = np.mean(abs(error[test] - (ratio - 1) * change[test]))
    if after < before * 0.65 and before - after > 5:
        return {"opacity": f"{alpha:.3f}"}


def _blur_band(ref, drawn, active):
    # Only blur where structured edges disappear but their low-frequency colors agree.
    h, w = active.shape
    if min(h, w) < 155:
        return
    before = np.mean(abs(ref - drawn), 2)
    sigma = min(9, max(3, min(w, h) / 50))
    after = np.mean(abs(ref - cv2.GaussianBlur(drawn, (0, 0), sigma)), 2)
    scores = []
    for ids in np.array_split(np.arange(h), 20):
        v = active[ids]
        if v.mean() < 0.13:
            continue
        old, new = before[ids][v].mean(), after[ids][v].mean()
        if new < old * 0.69 and old - new > 6 and new < 20:
            scores.append((int(ids[0]), int(ids[-1]) + 1))
    if not scores:
        return
    a, b = scores[0][0], scores[-1][1]
    if b - a < 0.085 * h or a < h * 0.25 or sum(d - c for c, d in scores) < (b - a) * 0.8:
        return
    if np.mean(before[:a][active[:a]]) > 17:
        return
    return max(0, a - round(4 * sigma)), b, round(sigma, 1)


def effects(ref, drawn, background, nodes, lines, allow_overlay):
    rules = {}
    overlays = []
    textures = [n for n in nodes if n.get("img") and n.get("normal") and "box" in n]
    for n in textures:
        x, y, w, h = n["box"]
        if min(w, h) < 80 or max(w / h, h / w) > 3 or x < 0 or y < 0:
            continue
        # Hiding overlapping images doesn't isolate the top layer.
        valid = np.ones((h, w), bool)
        for other in textures:
            if other is n:
                continue
            l, t, r, b = other["box"]
            valid[max(0, t - y) : max(0, t + b - y), max(0, l - x) : max(0, l + r - x)] = False
        roi = np.s_[y : y + h, x : x + w]
        goal, view, bg = [im[roi].astype(np.float32) for im in (ref, drawn, background)]
        if view.shape[:2] != (h, w):
            continue
        delta = view - bg
        valid &= np.max(abs(delta), axis=2) > 30
        if valid.mean() < 0.12 or np.mean(abs(view - goal)[valid]) < 6:
            continue
        if n.get("fadeOK"):
            for angle in (90, 180):
                args = (goal, view, delta, valid)
                if angle == 90:
                    args = tuple(m.swapaxes(0, 1) for m in args)
                props = _profile(*args, angle)
                if props:
                    rules[n["sel"]] = props
                    break
        if n.get("fadeOK") and n["sel"] not in rules:
            props = _instance_opacity(goal, view, delta, valid, n.get("opacity", 1))
            if props:
                rules[n["sel"]] = props
                continue
        if not allow_overlay or not valid[: h // 3].any():
            continue
        band = _blur_band(goal, view, valid)
        if not band:
            continue
        start, end, radius = band
        if any(
            x < l + tw and x + w > l and y + start < t + th and y + end > t for _, l, t, tw, th, *_ in lines
        ):
            continue
        # A sharp panel edge immediately after a defocused band can hide
        # the remaining portion of an otherwise well-aligned cutout.
        edge = (np.max(abs(np.diff(goal, axis=0)), axis=2) > 8).mean(1)
        for boundary in np.flatnonzero(edge > 0.65) + 1:
            if not end <= boundary <= end + 0.06 * h or boundary > 0.9 * h:
                continue
            below = np.s_[boundary : boundary + max(8, h // 16)]
            upper = np.s_[:start]
            if (
                np.mean(abs(view[upper] - goal[upper])) < np.mean(abs(bg[upper] - goal[upper])) * 0.65
                and np.mean(abs(view[below] - goal[below])) > 18
            ):
                rules[n["sel"]] = {
                    "mask-image": f"linear-gradient(black {boundary-6}px,transparent {boundary+4}px)"
                }
                end = int(boundary)
                break
        else:
            if end > 0.85 * h:
                end = h
                if n.get("fadeOK") and n["sel"] not in rules:
                    rules[n["sel"]] = {"mask-image": "linear-gradient(black 80%,transparent)"}
        if not any(
            x < l + tw and x + w > l and y + start < t + th and y + end > t for _, l, t, tw, th, *_ in lines
        ):
            overlays.append((w * (end - start), x, y + start, w, end - start, radius))
    if overlays:
        _, x, y, w, h, radius = max(overlays)
        rules["body::after"] = {
            "content": '""',
            "position": "fixed",
            "left": f"{x}px",
            "top": f"{y}px",
            "width": f"{w}px",
            "height": f"{h}px",
            "pointer-events": "none",
            "z-index": "2147483646",
            "backdrop-filter": f"blur({radius}px)",
            "mask-image": "linear-gradient(transparent,black 52%,black 97%,transparent)",
        }
    return rules
