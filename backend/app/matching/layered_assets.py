"""Match translucent card faces separately from protruding decorations."""

import re

import cv2
import numpy as np
from PIL import Image


def template(image):
    im = image.convert("RGBA")
    im.thumbnail((320, 320))
    data = np.asarray(im)
    a = data[:, :, 3]
    if min(a.shape) < 30 or np.mean(a < 250) < 0.04:
        return
    y = np.flatnonzero((a > 100).mean(1) > 0.5)
    x = np.flatnonzero((a > 100).mean(0) > 0.5)
    if len(x) < 0.6 * im.width or len(y) < 0.55 * im.height:
        return
    face = data[y[0] : y[-1] + 1, x[0] : x[-1] + 1]
    h, w = face.shape[:2]
    if (face[:, :, 3] > 100).mean() < 0.88:
        return
    return (
        w / h,
        (x[0] / w, y[0] / h, im.width / w, im.height / h),
        cv2.resize(face, (48, 32), interpolation=cv2.INTER_AREA).astype(float),
    )


def matches(ref, frames, templates):
    height, width = ref.shape[:2]
    for label, x, y, w, h, *_ in frames:
        patch = cv2.resize(ref[y : y + h, x : x + w], (48, 32), interpolation=cv2.INTER_AREA)
        margin = ref[y + h // 4 : y + 3 * h // 4, max(0, x - 6) : x - 1]
        if x < 6 or not margin.size:
            continue
        bg = np.median(margin, axis=(0, 1))
        observed = patch[1:-1, 2:-2].astype(float) - bg
        ranked = []
        for key, (ratio, bounds, rgba) in templates.items():
            if abs(w / h / ratio - 1) > 0.16:
                continue
            # Estimate dimming from the face, trimming overlaid labels and badges.
            expected = ((rgba[:, :, :3] - bg) * rgba[:, :, 3:] / 255)[1:-1, 2:-2]
            opacity = np.clip(
                np.median((observed * expected).sum(2) / np.maximum(1, (expected**2).sum(2))), 0.38, 1
            )
            error = abs(observed - expected * opacity).mean(2)
            loss = np.sort(error.ravel())[: int(0.88 * error.size)].mean()
            contrast = np.std(expected, axis=(0, 1)).mean()
            a, b, c, d = bounds
            box = [round(x - a * w), round(y - b * h), round(c * w), round(d * h)]
            if min(box) >= 0 and box[0] + box[2] <= width and box[1] + box[3] <= height:
                ranked.append(
                    (round(float(loss), 2), key, box, round(float(opacity), 2), round(float(contrast), 1))
                )
        if ranked:
            yield [x, y, w, h], sorted(ranked, key=lambda r: r[0])


def confident(ref, frames, templates):
    hits = []
    for face, ranked in matches(ref, frames, templates):
        loss, key, box, alpha, contrast = ranked[0]
        if contrast < 10 or loss > min(10, 0.45 * contrast):
            continue
        if len(ranked) > 1 and ranked[1][0] - loss < 4:
            continue
        hits.append((face, key, box, alpha))
    for face, key, box, alpha in hits:
        x, y, w, h = face
        if any(
            abs(b + h2 - y - h) < 0.15 * h and 0.55 < w2 / w < 1.8 and 0.8 * min(w, w2) < abs(a - x) < 3 * w
            for (a, b, w2, h2), *_ in hits
        ):
            yield face, key, box, alpha


def _stronger_face(ref, face, templates, chosen, previous):
    """Replace an automatic suggestion only when two comparable faces can be scored."""
    if previous not in templates or chosen not in templates:
        return False
    if not 0.86 < templates[previous][0] / templates[chosen][0] < 1.16:
        return False
    candidates = {k: templates[k] for k in (previous, chosen)}
    for _, ranked in matches(ref, [["", *face]], candidates):
        if len(ranked) != 2:
            return False
        best, second = ranked
        return (
            best[1] == chosen
            and best[0] <= 6
            and second[0] - best[0] >= 10
            and best[4] >= 10
            and best[3] >= 0.65
            and second[4] >= 10
        )
    return False


def _align_ordered_repeats(items, assets, ranked_faces):
    """Match an already suggested row one-to-one, without adding or removing layers.

    A shared offset or coordinate scale can make every nearest-neighbour
    assignment wrong. Require multiple independent visual matches plus
    consistent spacing and equal cardinality, including any occluded end.
    """
    groups = {}
    for face, ranked in ranked_faces:
        if len(ranked) < 2:
            continue
        loss, key, box, alpha, contrast = ranked[0]
        margin = ranked[1][0] - loss
        if key not in assets or margin < 2 or loss > max(12, contrast * .55):
            continue
        good = alpha >= .45 and loss < max(4, contrast * .42) and margin >= 3
        groups.setdefault(key, []).append((box, good))
    for key, group in groups.items():
        if len(group) < 3 or sum(int(good) for _,good in group) < max(2, len(group)-1):
            continue
        bound = [it for it in items if it.get('rect') and it.get('element_kind') == 'texture'
                 and it.get('matched_element_id') == assets[key].get('id')]
        if len(bound) != len(group):
            continue
        bound.sort(key=lambda t:t['rect']['x'])
        target = np.array(sorted((list(box) for box,_ in group),key=lambda b:b[0]),dtype=float)
        current = np.array([[t['rect'][k] for k in ('x','y','w','h')] for t in bound],dtype=float)
        if np.min(target[:,2:]) < 10 or np.min(current[:,2:]) < 5:
            continue
        size = np.median(target[:,2:],axis=0)
        ratios = current[:,2:]/target[:,2:]
        if ratios.min() < .60 or ratios.max() > 1.55:
            continue
        if any(np.ptp(a[:,1]+a[:,3]) > size[1]*.2 for a in (current,target)):
            continue
        start = current[:,:2] + current[:,2:]/2
        end = target[:,:2] + target[:,2:]/2
        if np.any(np.max(np.abs(end-start),axis=0) > size * [1.1,.86]):
            continue
        gaps = np.diff(start[:,0])
        if np.min(gaps) < size[0]*.62 or np.max(gaps) > size[0]*2.2:
            continue
        scales = np.diff(end[:,0])/gaps
        if min(scales) < .70 or max(scales) > 1.48 or np.ptp(scales) > .24:
            continue
        for it,box in zip(bound,target.astype(int).tolist()):
            it.update(rect=dict(zip(('x','y','w','h'),box)),base_width=box[2],base_height=box[3])


def align_instances(ref, frames, templates, assets, items, hits):
    """Resolve competing automatic suggestions within a row, preserving unique assets."""
    if len(hits) < 2:
        return
    candidates = [(key, box) for _, key, box, _ in hits]
    # Low-contrast faces are too ambiguous to introduce new assets. Only use
    # them to place an existing suggestion supported by another nearby instance.
    ranked_faces = list(matches(ref, frames, templates))
    _align_ordered_repeats(items, assets, ranked_faces)
    for face, ranked in ranked_faces:
        loss, key, box, alpha, contrast = ranked[0]
        if contrast >= 10 or loss > 4 or alpha < 0.6 or len(ranked) < 2 or ranked[1][0] - loss < 3:
            continue
        if any(tuple(face) == tuple(hit[0]) for hit in hits):
            continue
        candidates.append((key, box))
    by_id = {str(assets[key]["id"]): key for key, _ in candidates}
    assigned = set()
    occupied = []
    choices = []
    for i, item in enumerate(items):
        r = item.get("rect")
        key = by_id.get(str(item.get("matched_element_id")))
        if not key or not r or item.get("element_kind") != "texture":
            continue
        for j, (other, box) in enumerate(candidates):
            x, y, w, h = box
            if key != other or not (0.65 * w <= r["w"] <= 1.5 * w and 0.6 * h <= r["h"] <= 1.45 * h):
                continue
            if not any(
                k == key and 0.65 * w < abs(b[0] - x) < 3 * w and abs(b[1] + b[3] - y - h) < 0.18 * h
                for k, b in candidates
            ):
                continue
            dx = abs(r["x"] + r["w"] / 2 - x - w / 2) / w
            dy = abs(r["y"] + r["h"] - y - h) / h
            if dx <= 0.65 and dy <= 0.38:
                choices.append((dx + dy, i, j))
    used = set()
    for _, i, j in sorted(choices):
        if i in assigned or j in used:
            continue
        key, box = candidates[j]
        r = dict(zip(("x", "y", "w", "h"), box))
        items[i].update(rect=r, base_width=box[2], base_height=box[3])
        assigned.add(i)
        occupied.append((key, box))
        used.add(j)
    if not occupied:
        return
    from app.matching.asset_discovery import _overlaps

    def redundant(i, item):
        if i in assigned or item.get("element_kind") != "texture" or not item.get("rect"):
            return False
        key = by_id.get(str(item.get("matched_element_id")))
        if not key or not any(k == key for k, _ in occupied):
            return False
        r = item["rect"]
        for k, (x, y, w, h) in occupied:
            if not (0.65 * w <= r["w"] <= 1.45 * w and 0.65 * h <= r["h"] <= 1.45 * h):
                continue
            if not _overlaps(r, dict(x=x, y=y, w=w, h=h)):
                continue
            if k == key or any(k == a and [x, y, w, h] == b for _, a, b, _ in hits):
                return True
        return False

    items[:] = [it for i, it in enumerate(items) if not redundant(i, it)]


def repeated_faces(ranked_faces, anchors):
    """Low-contrast surfaces require two aligned matches and an independently
    identified texture in the same row. Never synthesize a new grid or label."""
    if len(anchors) < 2:
        return
    votes = []
    for face, ranked in ranked_faces:
        if len(ranked)<2:
            continue
        loss,key,box,opacity,contrast = ranked[0]
        if not 1.5<contrast<10 or loss>10.5 or ranked[1][0]-loss<2:
            continue
        x,y,w,h = face
        if not any(k!=key and abs(f[1]+f[3]-y-h)<.2*h
                   and .5 < w/f[2] < 1.7 and abs(f[0]-x)<5*w for f,k,_,_ in anchors):
            continue
        votes.append((face,key,box,opacity,loss<=4 and opacity>=.6))
    for face,key,box,opacity,good in votes:
        x,y,w,h=face
        peers=[t for t in votes if t[1]==key and abs(t[0][1]-y)<.2*h and
               abs(t[0][1]+t[0][3]-y-h)<.2*h and .8<t[0][2]/w<1.2 and
               abs(t[0][0]-x)<5*w]
        places=sorted(set(t[0][0] for t in peers))
        if len(places)<3 or sum(t[-1] for t in peers)<2:
            continue
        steps=np.diff(places)
        if steps.min()<.84*w or steps.max()>1.46*w or steps.max()-steps.min()>.22*w:
            continue
        if good or (x in (places[0], places[-1]) and
                    all(t[-1] for t in peers if t[0][0] not in (places[0],places[-1]))):
            yield face,key,box,opacity


def supplement_layers(ref, items, catalog, limit):
    from app.storage import get_nas_element_image_variant_path
    from app.rendering.card_geometry import cards
    from app.rendering.text_geometry import read_lines
    from app.matching.asset_discovery import _overlaps

    if ref.shape[0] * ref.shape[1] > 5_000_000:
        return
    templates, assets, decorated = {}, {}, {}
    for el in catalog[:60]:
        digest = el.get("image_hash")
        if not el.get("id") or el.get("element_kind") not in (None, "texture") or el.get("file_ext") == "svg":
            continue
        if not isinstance(digest, str) or digest in templates or not re.fullmatch("[a-fA-F0-9]{64}", digest):
            continue
        try:
            with Image.open(get_nas_element_image_variant_path(digest, "thumb")) as im:
                obj = template(im)
                if obj and obj[1][2] > 1.12 and obj[1][3] > 1.12 and len(decorated) < 6:
                    decorated[digest] = im.copy()
        except (OSError, ValueError, cv2.error):
            continue
        if obj:
            templates[digest], assets[digest] = obj, el
    # Never infer extra instances from a neighbouring decoration or a raised shape.
    # Only evaluate faces backed by matching pixel evidence.
    if not templates:
        return
    lines = read_lines(Image.fromarray(ref))
    frames = cards(ref, lines)
    hits = [(face, k, b, None) for face, k, b, _ in confident(ref, frames, templates)]
    ranked_faces=list(matches(ref,frames,templates))
    hits.extend((face,k,b,None) for face,k,b,a in repeated_faces(ranked_faces,tuple(hits))
                if not any(old[0]==face for old in hits))
    estimates={(tuple(face),ranked[0][1]): ranked[0] for face,ranked in ranked_faces}
    align_instances(ref, frames, templates, assets, items, hits)
    for face, key, box, extra in hits:
        r = dict(zip(("x", "y", "w", "h"), box))
        overlap = [it for it in items if it.get("rect") and _overlaps(it["rect"], r)]
        if len(overlap) > 1 or (not overlap and len(items) >= limit):
            continue
        el = assets[key]
        if overlap:
            old = overlap[0]
            prior = old.get("matched_element_id")
            if old.get("element_kind") != "texture":
                # Only an untyped, automatically matched source may be reclassified.
                # A declared control, or a private selection, stays editable as selected.
                if not prior or prior != el.get("id") or el.get("element_kind") is not None:
                    continue
            if prior is not None and str(prior) != str(el["id"]):
                previous = next((k for k, entry in assets.items() if str(entry["id"]) == str(prior)), None)
                # A low-contrast repeated item can be confused with the unique, much
                # larger variant. Require agreement of two peers and the unique hit.
                peers=sum(1 for f,k,b,_ in hits if k==key and f!=face and
                          abs(f[1]+f[3]-face[1]-face[3])<face[3]*.12)
                distinct=any(k==previous and b[2]>box[2]*1.5 and
                             abs(b[0]-box[0])>box[2] for _,k,b,_ in hits)
                # A flat, low-contrast placeholder often occupies a face that has a
                # distinctive visible gradient. Compare the two in the same window.
                consensus=False
                if previous in templates and key in templates and peers>=1:
                    comparison=next(matches(ref,[["",*face]],{key:templates[key],previous:templates[previous]}),None)
                    if comparison and len(comparison[1])==2:
                        winner,loser=comparison[1]
                        consensus=(winner[1]==key and winner[4]>=10 and winner[0]<7 and
                                   winner[3]>.72 and loser[0]-winner[0]>9)
                        # A dimmed instance must have two bright siblings of the
                        # same size. Never infer it from position alone.
                        if (winner[1]==key and winner[4]>=15 and winner[0]<=10
                                and loser[0]-winner[0]>=6 and loser[4]<10):
                            related=[f for f,k,_,_ in hits if k==key and f!=face
                                     and abs(f[1]-face[1])<face[3]*.13
                                     and .9<f[2]/face[2]<1.1 and .9<f[3]/face[3]<1.1
                                     and abs(f[0]-face[0])<3.5*face[2]]
                            consensus |= sum(1 for f in related
                                              if (m:=estimates.get((tuple(f),key)))
                                              and m[0]<7 and m[3]>.72)>=2
                if not (peers>=2 and distinct) and not consensus and not _stronger_face(ref, face, templates, key, previous):
                    continue
            if old["rect"]["w"] > 1.35 * r["w"] or old["rect"]["h"] > 1.35 * r["h"]:
                continue
        else:
            old = {"temp_id": f"cmp_layer_{r['x']}_{r['y']}"}
            items.append(old)
        old.update(
            rect=r,
            base_width=r["w"],
            base_height=r["h"],
            element_kind="texture",
            name=(el.get("name") or "透明卡面")[:60],
            category=(el.get("category") or "设计稿拆解")[:48],
            appearance_desc=(el.get("appearance_desc") or "保留透明叠层，文字独立排布")[:600],
            interaction_desc="",
            effect_desc=(el.get("effect_desc") or "可复用透明底图。保留原有露出边缘，标题和交互控件独立绘制在前层，不要把文字烘焙在图片中。")[:600],
            matched_element_id=str(el["id"]),
            matched_element_kind="texture",
            match_confidence="high",
            match_reason="同排卡面渐变与透明合成一致，外框包含上方装饰",
        )

        estimate=estimates.get((tuple(face),key))
        if estimate and estimate[0]<=10.5:
            fx,fy,fw,fh=face
            alpha=estimate[3]
            old['effect_desc']=(f"实测卡面在画布 ({fx},{fy})，尺寸 {fw}×{fh}。"
                f"贴图按外框摆放，估算初始 opacity:{alpha:.2f}，只作用于底图，文字和交互独立。"
                "保留透明边距，不用重复的背景或额外装饰覆盖。"+old['effect_desc'])[:600]



def face_composition(ref, samples):
    """Only remove a redundant fill when the asset alone explains the face."""
    rules = {}
    for sample in samples:
        x, y, w, h = sample["face"]
        pixels = np.asarray(sample["pixels"], dtype=float).reshape(32, 48, 4)
        if np.mean(pixels[:, :, 3] > 100) < 0.88:
            continue
        obj = (w / h, (0, 0, 1, 1), pixels)
        for _, ranked in matches(ref, [["", x, y, w, h]], {sample["sel"]: obj}):
            loss, sel, _, alpha, contrast = ranked[0]
            if contrast < 10 or loss > min(11, 0.45 * contrast) or alpha <= 0.39:
                continue
            if abs(alpha - sample["opacity"]) >= 0.08:
                rules[sel] = {"opacity": str(alpha)}
            for under in sample["under"]:
                rules.setdefault(under, {})["background"] = "none"
    return rules
