from __future__ import annotations

import hashlib
import html
import io
import math
import json
import re
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import copy
from typing import Any, Callable

from PIL import Image

from app.storage import (
    atomic_write_bytes,
    get_nas_deconstruct_asset_path,
    get_nas_project_versions_dir,
)

MAX_SKETCH_BYTES = 60 * 1024 * 1024  # 60 MB upload ceiling
MAX_SKETCH_UNCOMPRESSED_BYTES = 180 * 1024 * 1024  # ZIP bomb protection
MAX_SPEC_LAYERS_PER_ARTBOARD = 260
MAX_SPEC_TEXTS_PER_ARTBOARD = 140

_SAFE_ARTBOARD_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")

# Sketch contextSettings.blendMode enum -> CSS mix-blend-mode
_SKETCH_BLEND_MODE_MAP: dict[int, str] = {
    0: "normal",
    1: "darken",
    2: "multiply",
    3: "color-burn",
    4: "lighten",
    5: "screen",
    6: "color-dodge",
    7: "overlay",
    8: "soft-light",
    9: "hard-light",
    10: "difference",
    11: "exclusion",
    12: "hue",
    13: "saturation",
    14: "color",
    15: "luminosity",
}


def get_nas_sketch_dir(user_ldap: str, project_id: str) -> Path:
    d = get_nas_project_versions_dir(user_ldap, project_id).parent / "sketch"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _color_to_hex(color: dict[str, Any] | None) -> tuple[str | None, float]:
    if not isinstance(color, dict):
        return None, 1.0
    r = max(0, min(255, int(round(float(color.get("red", 0)) * 255))))
    g = max(0, min(255, int(round(float(color.get("green", 0)) * 255))))
    b = max(0, min(255, int(round(float(color.get("blue", 0)) * 255))))
    a = round(float(color.get("alpha", 1.0)), 2)
    return f"#{r:02x}{g:02x}{b:02x}", a


def _extract_text_meta(layer: dict[str, Any]) -> tuple[str, int | None, str | None]:
    attr = layer.get("attributedString") or {}
    text = str(attr.get("string") or "").strip()
    font_size: int | None = None
    text_hex: str | None = None

    attrs_list = attr.get("attributes") or []
    if isinstance(attrs_list, list) and attrs_list:
        first_attrs = (attrs_list[0] or {}).get("attributes") or {}
        font_desc = (first_attrs.get("MSAttributedStringFontAttribute") or {}).get("attributes") or {}
        if font_desc.get("size") is not None:
            try:
                font_size = int(round(float(font_desc["size"])))
            except (TypeError, ValueError):
                pass
        color_obj = first_attrs.get("MSAttributedStringColorAttribute")
        if isinstance(color_obj, dict):
            text_hex, _ = _color_to_hex(color_obj)

    if font_size is None or text_hex is None:
        enc = ((layer.get("style") or {}).get("textStyle") or {}).get("encodedAttributes") or {}
        if font_size is None:
            fd = (enc.get("MSAttributedStringFontAttribute") or {}).get("attributes") or {}
            if fd.get("size") is not None:
                try:
                    font_size = int(round(float(fd["size"])))
                except (TypeError, ValueError):
                    pass
        if text_hex is None and isinstance(enc.get("MSAttributedStringColorAttribute"), dict):
            text_hex, _ = _color_to_hex(enc.get("MSAttributedStringColorAttribute"))

    return text, font_size, text_hex


def _summarize_style(layer: dict[str, Any]) -> tuple[str, list[str], int | None]:
    """Return compact style summary string, enabled fill hex colors, and corner radius."""
    bits: list[str] = []
    fill_colors: list[str] = []
    style = layer.get("style") or {}
    radius: int | None = None

    # Corner radius (rectangle)
    if layer.get("_class") == "rectangle":
        fr = layer.get("fixedRadius")
        if fr is not None and float(fr) > 0:
            radius = int(round(float(fr)))
            bits.append(f"r={radius}px")

    # Opacity & blendMode
    cs = style.get("contextSettings") or {}
    op = cs.get("opacity")
    if op is not None and float(op) < 0.99:
        bits.append(f"op={round(float(op), 2)}")
    bm = _SKETCH_BLEND_MODE_MAP.get(int(cs.get("blendMode") or 0), "normal")
    if bm != "normal":
        bits.append(f"blend={bm}")

    # Fills
    for fill in style.get("fills") or []:
        if not isinstance(fill, dict) or not fill.get("isEnabled"):
            continue
        fop = float((fill.get("contextSettings") or {}).get("opacity", 1.0))
        ftype = int(fill.get("fillType") or 0)
        if ftype == 1 and isinstance(fill.get("gradient"), dict):
            stops = (fill["gradient"].get("stops") or [])[:3]
            stop_hexes = []
            for st in stops:
                hx, al = _color_to_hex(st.get("color"))
                if hx:
                    eff_al = round(al * fop, 2)
                    stop_hexes.append(f"{hx}@{eff_al}" if eff_al < 1.0 else hx)
                    fill_colors.append(hx)
            if stop_hexes:
                op_tag = f",op={round(fop, 2)}" if fop < 0.99 else ""
                bits.append(f"grad({'->'.join(stop_hexes)}{op_tag})")
        else:
            hx, al = _color_to_hex(fill.get("color"))
            if hx:
                eff_al = round(al * fop, 2)
                fill_colors.append(hx)
                bits.append(f"bg={hx}@{eff_al}" if eff_al < 1.0 else f"bg={hx}")
        break  # keep primary fill concise

    # Borders
    for border in style.get("borders") or []:
        if not isinstance(border, dict) or not border.get("isEnabled"):
            continue
        hx, al = _color_to_hex(border.get("color"))
        th = round(float(border.get("thickness") or 1), 1)
        if hx:
            bits.append(f"bd={th}px {hx}" + (f"@{al}" if al < 1.0 else ""))
        break

    # Blur (background blur / glassmorphism)
    bl = style.get("blur") or {}
    if isinstance(bl, dict) and bl.get("isEnabled"):
        rad = float(bl.get("radius") or 0)
        if rad > 0 and int(bl.get("type") or 0) == 3:
            bits.append(f"backdrop-blur={round(rad, 1)}px")

    return ", ".join(bits), fill_colors, radius



# ---------------------------------------------------------------------------
# Symbol Master Indexing & Recursive symbolInstance Expansion
# ---------------------------------------------------------------------------

def _collect_symbol_masters(pages: list[tuple[str, dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    """Index all embedded `symbolMaster` definitions across every Sketch page by `symbolID`."""
    masters: dict[str, dict[str, Any]] = {}

    def walk(node: dict[str, Any]) -> None:
        if node.get("_class") == "symbolMaster":
            sid = str(node.get("symbolID") or "").strip()
            if sid:
                masters[sid] = node
        for ch in node.get("layers") or []:
            if isinstance(ch, dict):
                walk(ch)

    for _pname, pdata in pages:
        walk(pdata)
    return masters


def _scale_layer_tree(node: dict[str, Any], sx: float, sy: float) -> None:
    """Proportionally scale a cloned symbol master subtree to match instance dimensions."""
    fr = node.get("frame")
    if isinstance(fr, dict):
        fr["x"] = float(fr.get("x") or 0) * sx
        fr["y"] = float(fr.get("y") or 0) * sy
        fr["width"] = float(fr.get("width") or 0) * sx
        fr["height"] = float(fr.get("height") or 0) * sy
    for ch in node.get("layers") or []:
        if isinstance(ch, dict):
            _scale_layer_tree(ch, sx, sy)


def _apply_symbol_overrides(
    layers: list[dict[str, Any]],
    direct_overrides: dict[tuple[str, str], Any],
    nested_overrides: dict[str, list[dict[str, Any]]],
) -> None:
    """Apply Sketch `overrideValues` (stringValue, image, symbolID, nested) onto cloned master layers."""
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        oid = str(layer.get("do_objectID") or "")
        cls = layer.get("_class")

        if cls == "text" and (oid, "stringValue") in direct_overrides:
            new_text = str(direct_overrides[(oid, "stringValue")] or "")
            attr_str = layer.get("attributedString")
            if not isinstance(attr_str, dict):
                attr_str = {"string": new_text, "attributes": []}
                layer["attributedString"] = attr_str
            else:
                attr_str["string"] = new_text
                attrs = attr_str.get("attributes") or []
                if attrs and isinstance(attrs[0], dict):
                    attrs[0]["location"] = 0
                    attrs[0]["length"] = len(new_text)
                    attr_str["attributes"] = [attrs[0]]

        elif cls == "bitmap" and (oid, "image") in direct_overrides:
            ov_img = direct_overrides[(oid, "image")]
            if isinstance(ov_img, dict) and ov_img.get("_ref"):
                layer["image"] = ov_img

        elif cls == "symbolInstance":
            if (oid, "symbolID") in direct_overrides:
                new_sid = str(direct_overrides[(oid, "symbolID")] or "")
                if not new_sid:
                    layer["isVisible"] = False
                else:
                    layer["symbolID"] = new_sid
            if oid in nested_overrides:
                existing = list(layer.get("overrideValues") or [])
                layer["overrideValues"] = existing + nested_overrides[oid]

        sub = layer.get("layers")
        if isinstance(sub, list) and sub:
            _apply_symbol_overrides(sub, direct_overrides, nested_overrides)


def _expand_symbols(
    node: dict[str, Any],
    masters: dict[str, dict[str, Any]],
    depth: int = 0,
) -> dict[str, Any]:
    """Recursively expand `symbolInstance` nodes into concrete `group` subtrees (max depth 6)."""
    if not isinstance(node, dict):
        return node
    cls = node.get("_class")
    if cls == "symbolInstance" and depth < 6:
        sid = str(node.get("symbolID") or "").strip()
        master = masters.get(sid)
        if not master:
            return node
        inst_fr = node.get("frame") or {}
        m_fr = master.get("frame") or {}
        iw = float(inst_fr.get("width") or 0)
        ih = float(inst_fr.get("height") or 0)
        mw = float(m_fr.get("width") or 0)
        mh = float(m_fr.get("height") or 0)

        cloned_layers = copy.deepcopy(master.get("layers") or [])

        # Parse overrideValues
        direct_ov: dict[tuple[str, str], Any] = {}
        nested_ov: dict[str, list[dict[str, Any]]] = {}
        for ov in node.get("overrideValues") or []:
            if not isinstance(ov, dict):
                continue
            ov_name = str(ov.get("overrideName") or "")
            if "_" not in ov_name:
                continue
            path_part, prop = ov_name.rsplit("_", 1)
            if "/" in path_part:
                head, rest = path_part.split("/", 1)
                nested_ov.setdefault(head, []).append(
                    {"overrideName": f"{rest}_{prop}", "value": ov.get("value")}
                )
            else:
                direct_ov[(path_part, prop)] = ov.get("value")

        if direct_ov or nested_ov:
            _apply_symbol_overrides(cloned_layers, direct_ov, nested_ov)

        if mw > 0.5 and mh > 0.5 and iw > 0.5 and ih > 0.5:
            sx, sy = iw / mw, ih / mh
            if abs(sx - 1.0) > 0.01 or abs(sy - 1.0) > 0.01:
                for ch in cloned_layers:
                    if isinstance(ch, dict):
                        _scale_layer_tree(ch, sx, sy)

        expanded_children = [_expand_symbols(ch, masters, depth + 1) for ch in cloned_layers]
        return {
            "_class": "group",
            "do_objectID": node.get("do_objectID") or "",
            "name": node.get("name") or master.get("name") or "Symbol",
            "isVisible": node.get("isVisible", True),
            "frame": copy.deepcopy(inst_fr),
            "style": copy.deepcopy(node.get("style") or {}),
            "rotation": node.get("rotation", 0),
            "isFlippedHorizontal": node.get("isFlippedHorizontal", False),
            "isFlippedVertical": node.get("isFlippedVertical", False),
            "layers": expanded_children,
        }

    layers = node.get("layers")
    if isinstance(layers, list) and layers:
        new_layers = [_expand_symbols(ch, masters, depth) for ch in layers]
        if any(a is not b for a, b in zip(new_layers, layers)):
            cloned = dict(node)
            cloned["layers"] = new_layers
            return cloned
    return node


# ---------------------------------------------------------------------------
# Complex Vector Auto-Export to Standalone Content-Addressed SVG Assets
# ---------------------------------------------------------------------------

def _count_vector_primitives(node: dict[str, Any]) -> int:
    if node.get("isVisible") is False:
        return 0
    cls = node.get("_class")
    if cls in ("shapePath", "oval", "rectangle"):
        return 1
    if cls in ("shapeGroup", "group"):
        return sum(_count_vector_primitives(ch) for ch in (node.get("layers") or []) if isinstance(ch, dict))
    return 0


def _has_text_or_bitmap(node: dict[str, Any]) -> bool:
    if node.get("isVisible") is False:
        return False
    cls = node.get("_class")
    if cls in ("text", "bitmap"):
        return True
    return any(_has_text_or_bitmap(ch) for ch in (node.get("layers") or []) if isinstance(ch, dict))


def _render_vector_node_to_svg_inner(
    renderer: "_DeterministicSketchRenderer",
    node: dict[str, Any],
    ox: float,
    oy: float,
    defs: list[str],
) -> str:
    """Recursively serialize a pure-vector Sketch subtree into pure SVG elements (no HTML wrappers)."""
    if not node.get("isVisible", True):
        return ""
    cls = node.get("_class")
    fr = node.get("frame") or {}
    x = ox + float(fr.get("x", 0))
    y = oy + float(fr.get("y", 0))
    w = float(fr.get("width", 0))
    h = float(fr.get("height", 0))
    if w <= 0.05 and h <= 0.05 and cls != "group":
        return ""

    st = node.get("style") or {}
    op = float((st.get("contextSettings") or {}).get("opacity", 1.0))
    op_attr = f' opacity="{op:.3f}"' if op < 0.999 else ""

    t_parts: list[str] = []
    rot = float(node.get("rotation", 0) or 0)
    fh = bool(node.get("isFlippedHorizontal"))
    fv = bool(node.get("isFlippedVertical"))
    cx, cy = x + w / 2.0, y + h / 2.0
    if abs(rot) > 0.01 or fh or fv:
        t_parts.append(f"translate({cx:.2f},{cy:.2f})")
        if abs(rot) > 0.01:
            t_parts.append(f"rotate({-rot:.2f})")
        if fh or fv:
            t_parts.append(f"scale({-1 if fh else 1},{-1 if fv else 1})")
        t_parts.append(f"translate({-cx:.2f},{-cy:.2f})")
    tr_attr = f' transform="{" ".join(t_parts)}"' if t_parts else ""

    if cls == "group":
        inner = "".join(
            _render_vector_node_to_svg_inner(renderer, ch, x, y, defs)
            for ch in (node.get("layers") or [])
            if isinstance(ch, dict)
        )
        if not inner:
            return ""
        return f"<g{op_attr}{tr_attr}>{inner}</g>" if (op_attr or tr_attr) else inner

    # Compute fill & stroke attributes
    fill_attr = "none"
    enabled_fills = [f for f in (st.get("fills") or []) if isinstance(f, dict) and f.get("isEnabled")]
    if enabled_fills:
        f = enabled_fills[-1]
        fop = float((f.get("contextSettings") or {}).get("opacity", 1.0))
        if int(f.get("fillType", 0) or 0) == 0:
            fill_attr = _css_rgba(f.get("color"), fop)
        elif int(f.get("fillType", 0) or 0) == 1:
            gid = renderer._next_id()
            defs.append(_gradient_svg_def(gid, f.get("gradient") or {}, fop))
            fill_attr = f"url(#{gid})"

    stroke_attr = "none"
    stroke_w = 0.0
    enabled_borders = [b for b in (st.get("borders") or []) if isinstance(b, dict) and b.get("isEnabled")]
    if enabled_borders:
        b = enabled_borders[-1]
        stroke_w = float(b.get("thickness", 1) or 1)
        bop = float((b.get("contextSettings") or {}).get("opacity", 1.0))
        if int(b.get("fillType", 0) or 0) == 0:
            stroke_attr = _css_rgba(b.get("color"), bop)
        else:
            gid = renderer._next_id()
            defs.append(_gradient_svg_def(gid, b.get("gradient") or {}, bop))
            stroke_attr = f"url(#{gid})"

    stroke_str = (
        f' stroke="{stroke_attr}" stroke-width="{stroke_w:.2f}" stroke-linecap="round" stroke-linejoin="round"'
        if stroke_attr != "none"
        else ""
    )

    if cls == "shapeGroup":
        winding = "evenodd" if st.get("windingRule") == 1 else "nonzero"
        local_root = {
            **node,
            "frame": {"x": x, "y": y, "width": w, "height": h},
            "rotation": 0,
            "isFlippedHorizontal": False,
            "isFlippedVertical": False,
        }
        geom = renderer._collect_shape_elements(local_root, 0.0, 0.0, defs, winding)
        if not geom:
            return ""
        return f'<g fill="{fill_attr}"{stroke_str}{op_attr}{tr_attr}>{geom}</g>'

    if cls == "shapePath":
        winding = "evenodd" if st.get("windingRule") == 1 else "nonzero"
        d = _points_to_svg_path(node.get("points") or [], w, h, bool(node.get("isClosed", True)))
        if not d:
            return ""
        local_tr = f"translate({x:.2f},{y:.2f})"
        full_tr = f'{" ".join(t_parts)} {local_tr}'.strip()
        return f'<path d="{d}" fill="{fill_attr}" fill-rule="{winding}"{stroke_str}{op_attr} transform="{full_tr}"/>'

    if cls == "rectangle":
        rx = float(node.get("fixedRadius") or 0)
        rx_attr = f' rx="{rx:.2f}" ry="{rx:.2f}"' if rx > 0 else ""
        return (
            f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}"{rx_attr} '
            f'fill="{fill_attr}"{stroke_str}{op_attr}{tr_attr}/>'
        )

    if cls == "oval":
        return (
            f'<ellipse cx="{x + w / 2.0:.2f}" cy="{y + h / 2.0:.2f}" rx="{w / 2.0:.2f}" ry="{h / 2.0:.2f}" '
            f'fill="{fill_attr}"{stroke_str}{op_attr}{tr_attr}/>'
        )

    return ""


def _render_standalone_svg(node: dict[str, Any]) -> str | None:
    """Export a complex `shapeGroup` or pure-vector icon `group` into a clean standalone SVG document."""
    fr = node.get("frame") or {}
    w = float(fr.get("width") or 0)
    h = float(fr.get("height") or 0)
    if w <= 0.5 or h <= 0.5:
        return None
    local_node = {
        **node,
        "frame": {"x": 0.0, "y": 0.0, "width": w, "height": h},
    }
    renderer = _DeterministicSketchRenderer({})
    defs: list[str] = []
    body = _render_vector_node_to_svg_inner(renderer, local_node, 0.0, 0.0, defs)
    if not body or not body.strip():
        return None
    pad = 2.0
    defs_html = f"<defs>{''.join(defs)}</defs>" if defs else ""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.2f}" height="{h:.2f}" '
        f'viewBox="{-pad:.1f} {-pad:.1f} {w + 2 * pad:.2f} {h + 2 * pad:.2f}">'
        f"{defs_html}{body}</svg>"
    )

def _compile_artboard_spec(
    artboard: dict[str, Any],
    page_name: str,
    ref_to_asset: dict[str, dict[str, Any]],
    svg_saver: Callable[[str], str] | None = None,
) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    """
    Compile one Sketch artboard into:
      1) summary metadata dict
      2) compact LLM-ready `spec_markdown` (Design Tokens + layout tree + exact texts + bitmap map)
      3) deduplicated `private_assets` list ready to mount into `CreateRun` / `.context/elements/`
    """
    ab_id = str(artboard.get("do_objectID") or "").strip() or hashlib.sha1(
        f"{page_name}:{artboard.get('name')}".encode("utf-8")
    ).hexdigest()[:16]
    ab_id = re.sub(r"[^A-Za-z0-9_\-]", "_", ab_id)[:64]
    ab_name = str(artboard.get("name") or "未命名画板").strip()[:80]
    ab_frame = artboard.get("frame") or {}
    ab_w = max(1, int(round(float(ab_frame.get("width") or 1920))))
    ab_h = max(1, int(round(float(ab_frame.get("height") or 1200))))

    fill_counter: Counter[str] = Counter()
    text_color_counter: Counter[str] = Counter()
    font_sizes: Counter[int] = Counter()
    radii: Counter[int] = Counter()
    tree_lines: list[str] = []
    text_entries: list[tuple[int, int, int, int, int | None, str | None, str]] = []
    bitmap_entries: list[dict[str, Any]] = []
    svg_entries: list[dict[str, Any]] = []
    total_visible_layers = 0

    def walk(node: dict[str, Any], ox: float, oy: float, depth: int) -> None:
        nonlocal total_visible_layers
        if node.get("isVisible") is False:
            return
        cls = str(node.get("_class") or "")
        fr = node.get("frame") or {}
        x = ox + float(fr.get("x") or 0)
        y = oy + float(fr.get("y") or 0)
        w = float(fr.get("width") or 0)
        h = float(fr.get("height") or 0)
        ix, iy, iw, ih = int(round(x)), int(round(y)), max(1, int(round(w))), max(1, int(round(h)))
        name = str(node.get("name") or cls).strip().replace("\n", " ")[:48]
        total_visible_layers += 1

        style_str, fills, radius = _summarize_style(node)
        for hx in fills:
            fill_counter[hx] += 1
        if radius is not None:
            radii[radius] += 1

        if cls == "text":
            txt, fsize, thex = _extract_text_meta(node)
            if fsize:
                font_sizes[fsize] += 1
            if thex:
                text_color_counter[thex] += 1
            # Detect gradient-filled text (Sketch style.fills on text layer -> CSS background-clip: text)
            grad_text_tag = ""
            for tfill in (node.get("style") or {}).get("fills") or []:
                if isinstance(tfill, dict) and tfill.get("isEnabled") and int(tfill.get("fillType") or 0) == 1:
                    stops = ((tfill.get("gradient") or {}).get("stops") or [])[:3]
                    s_hexes = [hx for st in stops for hx, _ in [_color_to_hex(st.get("color"))] if hx]
                    if s_hexes:
                        grad_text_tag = f"[渐变文字:{'->'.join(s_hexes)}]"
                    break
            if txt:
                clean_txt = re.sub(r"\s+", " ", txt)[:120]
                color_spec = grad_text_tag or thex
                text_entries.append((iy, ix, iw, ih, fsize, color_spec, clean_txt))
                if depth <= 3 and len(tree_lines) < MAX_SPEC_LAYERS_PER_ARTBOARD:
                    indent = "  " * (depth - 1)
                    f_meta = f"{fsize}px" if fsize else ""
                    c_meta = color_spec or ""
                    meta = " ".join(p for p in (f_meta, c_meta) if p)
                    tree_lines.append(
                        f"{indent}- [text] ({ix},{iy},{iw}x{ih}) {meta}: \"{clean_txt}\""
                    )
            return

        if cls == "bitmap":
            ref = str((node.get("image") or {}).get("_ref") or "")
            asset = ref_to_asset.get(ref)
            if asset:
                cs = (node.get("style") or {}).get("contextSettings") or {}
                op = round(float(cs.get("opacity", 1.0)), 2)
                bm = _SKETCH_BLEND_MODE_MAP.get(int(cs.get("blendMode") or 0), "normal")
                x_pct = round(max(0.0, min(100.0, (x / ab_w) * 100.0)), 2)
                y_pct = round(max(0.0, min(100.0, (y / ab_h) * 100.0)), 2)
                w_pct = round(max(0.1, min(100.0, (w / ab_w) * 100.0)), 2)
                h_pct = round(max(0.1, min(100.0, (h / ab_h) * 100.0)), 2)
                bitmap_entries.append(
                    {
                        "name": name or asset["name"],
                        "crop_hash": asset["crop_hash"],
                        "export_path": f"./assets/{asset['crop_hash']}.png",
                        "rect": [ix, iy, iw, ih],
                        "bbox_rel": {"x_pct": x_pct, "y_pct": y_pct, "w_pct": w_pct, "h_pct": h_pct},
                        "opacity": op,
                        "blend_mode": bm,
                        "has_alpha": asset["has_alpha"],
                        "orig_width": asset["width"],
                        "orig_height": asset["height"],
                    }
                )
                if depth <= 4 and len(tree_lines) < MAX_SPEC_LAYERS_PER_ARTBOARD:
                    indent = "  " * (depth - 1)
                    bm_note = f", blend={bm}" if bm != "normal" else ""
                    op_note = f", op={op}" if op < 0.99 else ""
                    tree_lines.append(
                        f"{indent}- [bitmap] '{name}' ({ix},{iy},{iw}x{ih}) -> `./assets/{asset['crop_hash']}.png`{bm_note}{op_note}"
                    )
            return

        # Auto-export complex vector shapeGroups & pure-vector icon groups to standalone SVG assets
        if svg_saver is not None and (
            (cls == "shapeGroup" and _count_vector_primitives(node) >= 2 and max(w, h) >= 8)
            or (
                cls == "group"
                and not _has_text_or_bitmap(node)
                and _count_vector_primitives(node) >= 3
                and 12 <= max(w, h) <= 320
            )
        ):
            svg_xml = _render_standalone_svg(node)
            if svg_xml:
                svg_hash = svg_saver(svg_xml)
                prim_cnt = _count_vector_primitives(node)
                x_pct = round(max(0.0, min(100.0, (x / ab_w) * 100.0)), 2)
                y_pct = round(max(0.0, min(100.0, (y / ab_h) * 100.0)), 2)
                w_pct = round(max(0.1, min(100.0, (w / ab_w) * 100.0)), 2)
                h_pct = round(max(0.1, min(100.0, (h / ab_h) * 100.0)), 2)
                svg_entries.append(
                    {
                        "name": name or "矢量图标",
                        "crop_hash": svg_hash,
                        "export_path": f"./assets/{svg_hash}.svg",
                        "rect": [ix, iy, iw, ih],
                        "bbox_rel": {"x_pct": x_pct, "y_pct": y_pct, "w_pct": w_pct, "h_pct": h_pct},
                        "prim_count": prim_cnt,
                    }
                )
                if depth <= 4 and len(tree_lines) < MAX_SPEC_LAYERS_PER_ARTBOARD:
                    indent = "  " * (depth - 1)
                    tree_lines.append(
                        f"{indent}- [svg-icon] '{name}' ({ix},{iy},{iw}x{ih}, {prim_cnt} paths) -> `./assets/{svg_hash}.svg`"
                    )
                return

        children = node.get("layers") or []
        if cls in ("group", "rectangle", "oval", "shapeGroup"):
            if depth <= 3 and len(tree_lines) < MAX_SPEC_LAYERS_PER_ARTBOARD:
                # Skip tiny decorative shapePaths/lines at deeper levels; keep structural groups & cards
                if cls == "group" or iw >= 24 or ih >= 24:
                    indent = "  " * (depth - 1)
                    st_part = f" | {style_str}" if style_str else ""
                    ch_part = f" ({len(children)} sub)" if children else ""
                    tree_lines.append(f"{indent}- [{cls}] '{name}' ({ix},{iy},{iw}x{ih}){st_part}{ch_part}")

        for ch in children:
            if isinstance(ch, dict):
                walk(ch, x, y, depth + 1)

    for top_child in artboard.get("layers") or []:
        if isinstance(top_child, dict):
            walk(top_child, 0.0, 0.0, 1)

    # Sort texts top-to-bottom, left-to-right (bucket y by 12px for natural reading order)
    text_entries.sort(key=lambda t: (t[0] // 12, t[1]))

    # Build deduplicated private_assets list for mounting into CC run
    mounted_assets_map: dict[str, dict[str, Any]] = {}
    for b in bitmap_entries:
        chash = b["crop_hash"]
        if chash in mounted_assets_map:
            continue
        eff = f"mix-blend-mode: {b['blend_mode']}" if b["blend_mode"] != "normal" else ""
        if b["opacity"] < 0.99:
            eff = f"{eff}; opacity: {b['opacity']}".strip("; ")
        mounted_assets_map[chash] = {
            "crop_hash": chash,
            "name": b["name"],
            "category": "Sketch原始资产",
            "appearance_desc": f"Sketch 原图无损解包 ({b['orig_width']}×{b['orig_height']}px"
            + ("，含透明通道RGBA" if b["has_alpha"] else "")
            + ")",
            "effect_desc": eff,
            "interaction_desc": "",
            "base_width": b["rect"][2],
            "base_height": b["rect"][3],
            "bbox_rel": b["bbox_rel"],
        }
    for sv in svg_entries:
        chash = sv["crop_hash"]
        if chash in mounted_assets_map:
            continue
        mounted_assets_map[chash] = {
            "crop_hash": chash,
            "name": sv["name"],
            "category": "Sketch矢量图标",
            "appearance_desc": f"Sketch 原生导出的精确矢量 SVG（{sv['prim_count']} 条路径，{sv['rect'][2]}×{sv['rect'][3]}px）",
            "effect_desc": "",
            "interaction_desc": "",
            "base_width": sv["rect"][2],
            "base_height": sv["rect"][3],
            "bbox_rel": sv["bbox_rel"],
        }

    # Assemble compact Markdown Spec
    md_lines: list[str] = [
        f"# Sketch 画板源码 Spec：「{ab_name}」",
        f"- **所属页面**: `{page_name}` | **基准画板尺寸**: `{ab_w}×{ab_h}px` | **可见图层**: `{total_visible_layers}` | **精确文案**: `{len(text_entries)}` 条 | **无损位图**: `{len(bitmap_entries)}` 处",
        "",
        "## 1. Design Tokens（建议写入 `styles.css` `:root` 变量）",
        "- **高频填充色**: " + (", ".join(f"`{c}`({n})" for c, n in fill_counter.most_common(12)) or "无"),
        "- **高频文字色**: " + (", ".join(f"`{c}`({n})" for c, n in text_color_counter.most_common(8)) or "无"),
        "- **字号阶梯**: " + (", ".join(f"`{s}px`" for s in sorted(font_sizes.keys())) or "无"),
        "- **圆角阶梯**: " + (", ".join(f"`{r}px`" for r in sorted(radii.keys())) or "无"),
        "",
        "## 2. 无损位图资产映射（必须用 `<img src>` 原样嵌入，严禁重画）",
    ]
    if bitmap_entries:
        for idx, b in enumerate(bitmap_entries, start=1):
            rx, ry, rw, rh = b["rect"]
            bm = f" | blend=`{b['blend_mode']}`" if b["blend_mode"] != "normal" else ""
            op = f" | opacity=`{b['opacity']}`" if b["opacity"] < 0.99 else ""
            alpha = " | RGBA透明" if b["has_alpha"] else ""
            md_lines.append(
                f"{idx}. 「{b['name']}」 -> `<img src=\"{b['export_path']}\">` | 画板坐标 `({rx},{ry}) {rw}×{rh}px` "
                f"(`left:{b['bbox_rel']['x_pct']}%, top:{b['bbox_rel']['y_pct']}%, w:{b['bbox_rel']['w_pct']}%, h:{b['bbox_rel']['h_pct']}%`){alpha}{bm}{op}"
            )
    else:
        md_lines.append("- 本画板无独立位图，全部为矢量/容器/文字元素。")

    if svg_entries:
        md_lines.extend(["", '## 2.5 无损矢量图标 SVG 资产映射（必须用 `<img src="./assets/<hash>.svg">` 1:1 复用，严禁手写简化 SVG）'])
        for idx, sv in enumerate(svg_entries, start=1):
            rx, ry, rw, rh = sv["rect"]
            md_lines.append(
                f"{idx}. 「{sv['name']}」({sv['prim_count']} 路径) -> `<img src=\"{sv['export_path']}\">` | 画板坐标 `({rx},{ry}) {rw}×{rh}px` "
                f"(`left:{sv['bbox_rel']['x_pct']}%, top:{sv['bbox_rel']['y_pct']}%, w:{sv['bbox_rel']['w_pct']}%, h:{sv['bbox_rel']['h_pct']}%`)"
            )

    md_lines.extend(["", "## 3. 顶层分区与核心结构树（画板内相对坐标，重建时请转为 Flexbox/Grid 文档流）"])
    md_lines.extend(tree_lines[:MAX_SPEC_LAYERS_PER_ARTBOARD])
    if len(tree_lines) >= MAX_SPEC_LAYERS_PER_ARTBOARD:
        md_lines.append(f"- ...（其余细节层已折叠，完整文案见第 4 节）")

    md_lines.extend(["", "## 4. 100% 精确文案清单（从上到下、从左到右，严禁错字或编造）"])
    for iy, ix, iw, ih, fsize, thex, txt in text_entries[:MAX_SPEC_TEXTS_PER_ARTBOARD]:
        f_part = f"{fsize}px" if fsize else "?"
        c_part = thex or "?"
        md_lines.append(f"- `({ix},{iy})` [{f_part} {c_part}] {txt}")
    if len(text_entries) > MAX_SPEC_TEXTS_PER_ARTBOARD:
        md_lines.append(f"- ...（共 {len(text_entries)} 条，已展示前 {MAX_SPEC_TEXTS_PER_ARTBOARD} 条）")

    spec_md = "\n".join(md_lines)
    summary = {
        "id": ab_id,
        "name": ab_name,
        "page_name": page_name,
        "width": ab_w,
        "height": ab_h,
        "layer_count": total_visible_layers,
        "text_count": len(text_entries),
        "bitmap_count": len(bitmap_entries),
        "spec_chars": len(spec_md),
    }
    return summary, spec_md, list(mounted_assets_map.values())


def import_sketch_for_project(
    user_ldap: str,
    project_id: str,
    filename: str,
    raw_bytes: bytes,
) -> dict[str, Any]:
    """
    Validate and unpack a `.sketch` archive into the project's NAS workspace:
    - Extracts all lossless `images/*` into `deconstruct/crops/<sha256>.png` (preserving RGBA alpha)
    - Compiles every artboard into `sketch/artboards/<id>.md` + `<id>.json`
    - Saves `sketch/index.json` summary for fast UI retrieval
    """
    if not raw_bytes or len(raw_bytes) > MAX_SKETCH_BYTES:
        raise ValueError(f"Sketch 文件为空或超过 {MAX_SKETCH_BYTES // (1024 * 1024)} MB 限制")

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile:
        raise ValueError("不是有效的 .sketch 文件（无法按 ZIP 格式解包）")

    with zf:
        infos = zf.infolist()
        total_uncompressed = sum(info.file_size for info in infos)
        if total_uncompressed > MAX_SKETCH_UNCOMPRESSED_BYTES:
            raise ValueError("Sketch 文件解压体积过大，已拒绝处理")

        names = set(zf.namelist())
        page_files = sorted(n for n in names if n.startswith("pages/") and n.endswith(".json"))
        if not page_files:
            raise ValueError("Sketch 文件缺少 pages/*.json 页面数据")

        # 1. Extract and normalize all bitmap assets under images/
        ref_to_asset: dict[str, dict[str, Any]] = {}
        for img_entry in sorted(n for n in names if n.startswith("images/") and not n.endswith("/")):
            try:
                img_raw = zf.read(img_entry)
                with Image.open(io.BytesIO(img_raw)) as im:
                    im.load()
                    has_alpha = "A" in im.getbands()
                    norm = im.convert("RGBA" if has_alpha else "RGB")
                    w, h = norm.size
                    buf = io.BytesIO()
                    norm.save(buf, format="PNG", optimize=True)
                    png_bytes = buf.getvalue()
            except Exception:
                continue

            crop_hash = hashlib.sha256(png_bytes).hexdigest()
            target_path = get_nas_deconstruct_asset_path(user_ldap, project_id, "crops", crop_hash)
            if not target_path.exists():
                atomic_write_bytes(target_path, png_bytes)

            ref_to_asset[img_entry] = {
                "ref": img_entry,
                "crop_hash": crop_hash,
                "name": Path(img_entry).stem[:32],
                "width": w,
                "height": h,
                "has_alpha": has_alpha,
                "size_bytes": len(png_bytes),
            }

        # 2. Load all pages & index embedded Symbol Masters for recursive expansion
        parsed_pages: list[tuple[str, dict[str, Any]]] = []
        for pf in page_files:
            try:
                pdata = json.loads(zf.read(pf))
            except Exception:
                continue
            parsed_pages.append((str(pdata.get("name") or Path(pf).stem), pdata))
        symbol_masters = _collect_symbol_masters(parsed_pages)

        exported_svg_hashes: set[str] = set()

        def _save_svg_asset(svg_xml: str) -> str:
            svg_bytes = svg_xml.encode("utf-8")
            shash = hashlib.sha256(svg_bytes).hexdigest()
            if shash not in exported_svg_hashes:
                target_svg = get_nas_deconstruct_asset_path(user_ldap, project_id, "crops", shash).with_suffix(".svg")
                if not target_svg.exists():
                    atomic_write_bytes(target_svg, svg_bytes)
                exported_svg_hashes.add(shash)
            return shash

        # 3. Parse & expand all artboards across all pages
        sketch_dir = get_nas_sketch_dir(user_ldap, project_id)
        ab_dir = sketch_dir / "artboards"
        ab_dir.mkdir(parents=True, exist_ok=True)

        artboards_summary: list[dict[str, Any]] = []
        for pname, pdata in parsed_pages:
            for layer in pdata.get("layers") or []:
                if not isinstance(layer, dict) or layer.get("_class") != "artboard":
                    continue
                if symbol_masters:
                    layer = _expand_symbols(layer, symbol_masters, depth=0)
                summary, spec_md, mounted_assets = _compile_artboard_spec(
                    layer, pname, ref_to_asset, svg_saver=_save_svg_asset
                )
                ab_id = summary["id"]
                atomic_write_bytes(ab_dir / f"{ab_id}.md", spec_md.encode("utf-8"))
                atomic_write_bytes(
                    ab_dir / f"{ab_id}.json",
                    json.dumps(
                        {"summary": summary, "private_assets": mounted_assets},
                        ensure_ascii=False,
                        indent=2,
                    ).encode("utf-8"),
                )
                atomic_write_bytes(
                    ab_dir / f"{ab_id}_raw.json",
                    json.dumps(layer, ensure_ascii=False).encode("utf-8"),
                )
                artboards_summary.append(summary)

        if not artboards_summary:
            raise ValueError("该 Sketch 文件中未找到任何画板（Artboard）")

        index_payload = {
            "imported": True,
            "filename": (filename or "design.sketch")[:120],
            "imported_at": datetime.now(timezone.utc).isoformat(),
            "asset_count": len(ref_to_asset),
            "artboards": artboards_summary,
        }
        atomic_write_bytes(
            sketch_dir / "ref_assets.json",
            json.dumps(ref_to_asset, ensure_ascii=False, indent=2).encode("utf-8"),
        )
        atomic_write_bytes(
            sketch_dir / "index.json",
            json.dumps(index_payload, ensure_ascii=False, indent=2).encode("utf-8"),
        )
        return index_payload


def load_project_sketch_index(user_ldap: str, project_id: str) -> dict[str, Any]:
    index_path = get_nas_sketch_dir(user_ldap, project_id) / "index.json"
    if not index_path.exists():
        return {
            "imported": False,
            "filename": None,
            "imported_at": None,
            "asset_count": 0,
            "artboards": [],
        }
    try:
        data = json.loads(index_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {
        "imported": False,
        "filename": None,
        "imported_at": None,
        "asset_count": 0,
        "artboards": [],
    }


def load_sketch_artboard_bundle(
    user_ldap: str,
    project_id: str,
    artboard_id: str,
) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    """Load compiled (summary, spec_markdown, private_assets) for a given artboard_id."""
    aid = (artboard_id or "").strip()
    if not _SAFE_ARTBOARD_ID_RE.match(aid):
        raise ValueError("非法的 Sketch 画板 ID")
    ab_dir = get_nas_sketch_dir(user_ldap, project_id) / "artboards"
    md_path = ab_dir / f"{aid}.md"
    json_path = ab_dir / f"{aid}.json"
    if not md_path.exists() or not json_path.exists():
        raise FileNotFoundError("未找到对应的 Sketch 画板数据，请重新导入 .sketch 文件")
    meta = json.loads(json_path.read_text(encoding="utf-8"))
    return (
        meta.get("summary") or {"id": aid, "name": aid},
        md_path.read_text(encoding="utf-8"),
        meta.get("private_assets") or [],
    )


# ==============================================================================
# Deterministic 1:1 Sketch -> HTML/CSS/SVG Compiler (Zero-LLM V1 Baseline)
# ==============================================================================
_BLEND_MODE_CSS = {
    0: "normal",
    1: "darken",
    2: "multiply",
    3: "color-burn",
    4: "lighten",
    5: "screen",
    6: "color-dodge",
    7: "overlay",
    8: "soft-light",
    9: "hard-light",
    10: "difference",
    11: "exclusion",
    12: "hue",
    13: "saturation",
    14: "color",
    15: "luminosity",
}

_TEXT_ALIGN_CSS = {0: "left", 1: "right", 2: "center", 3: "justify", 4: "left"}


def _css_rgba(color: dict[str, Any] | None, extra_alpha: float = 1.0) -> str:
    if not color:
        return "transparent"
    r = int(round(float(color.get("red", 0)) * 255))
    g = int(round(float(color.get("green", 0)) * 255))
    b = int(round(float(color.get("blue", 0)) * 255))
    a = max(0.0, min(1.0, float(color.get("alpha", 1.0)) * extra_alpha))
    if a >= 0.999:
        return f"#{r:02x}{g:02x}{b:02x}"
    return f"rgba({r},{g},{b},{a:.3f})"


def _parse_sketch_pt(pt_str: str) -> tuple[float, float]:
    nums = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", str(pt_str or ""))
    if len(nums) >= 2:
        return float(nums[0]), float(nums[1])
    return 0.0, 0.0


def _linear_gradient_css(grad: dict[str, Any], extra_alpha: float = 1.0) -> str:
    fx, fy = _parse_sketch_pt(grad.get("from", "{0.5, 0}"))
    tx, ty = _parse_sketch_pt(grad.get("to", "{0.5, 1}"))
    angle = (math.degrees(math.atan2(tx - fx, -(ty - fy)))) % 360.0
    stops = sorted(grad.get("stops") or [], key=lambda s: float(s.get("position", 0)))
    parts = [f"{_css_rgba(s.get('color'), extra_alpha)} {float(s.get('position', 0)) * 100:.1f}%" for s in stops]
    return f"linear-gradient({angle:.1f}deg, {', '.join(parts)})" if parts else "transparent"


def _gradient_svg_def(grad_id: str, grad: dict[str, Any], extra_alpha: float = 1.0) -> str:
    fx, fy = _parse_sketch_pt(grad.get("from", "{0.5, 0}"))
    tx, ty = _parse_sketch_pt(grad.get("to", "{0.5, 1}"))
    stops_xml = []
    for st in sorted(grad.get("stops") or [], key=lambda s: float(s.get("position", 0))):
        pos = float(st.get("position", 0)) * 100.0
        c = st.get("color") or {}
        r = int(round(float(c.get("red", 0)) * 255))
        g = int(round(float(c.get("green", 0)) * 255))
        b = int(round(float(c.get("blue", 0)) * 255))
        a = max(0.0, min(1.0, float(c.get("alpha", 1.0)) * extra_alpha))
        stops_xml.append(
            f'<stop offset="{pos:.1f}%" stop-color="#{r:02x}{g:02x}{b:02x}" stop-opacity="{a:.3f}"/>'
        )
    return (
        f'<linearGradient id="{grad_id}" x1="{fx:.4f}" y1="{fy:.4f}" x2="{tx:.4f}" y2="{ty:.4f}">'
        + "".join(stops_xml)
        + "</linearGradient>"
    )


def _points_to_svg_path(points: list[dict[str, Any]], w: float, h: float, is_closed: bool) -> str:
    if not points:
        return ""
    coords = []
    for p in points:
        px, py = _parse_sketch_pt(p.get("point", "{0,0}"))
        cx1, cy1 = _parse_sketch_pt(p.get("curveFrom", p.get("point", "{0,0}")))
        cx2, cy2 = _parse_sketch_pt(p.get("curveTo", p.get("point", "{0,0}")))
        coords.append({
            "x": px * w,
            "y": py * h,
            "fx": cx1 * w,
            "fy": cy1 * h,
            "tx": cx2 * w,
            "ty": cy2 * h,
            "hcf": bool(p.get("hasCurveFrom")),
            "hct": bool(p.get("hasCurveTo")),
        })
    cmds = [f"M {coords[0]['x']:.2f} {coords[0]['y']:.2f}"]
    n = len(coords)
    seg_count = n if is_closed else n - 1
    for i in range(seg_count):
        cur = coords[i]
        nxt = coords[(i + 1) % n]
        if cur["hcf"] or nxt["hct"]:
            c1x = cur["fx"] if cur["hcf"] else cur["x"]
            c1y = cur["fy"] if cur["hcf"] else cur["y"]
            c2x = nxt["tx"] if nxt["hct"] else nxt["x"]
            c2y = nxt["ty"] if nxt["hct"] else nxt["y"]
            cmds.append(f"C {c1x:.2f} {c1y:.2f}, {c2x:.2f} {c2y:.2f}, {nxt['x']:.2f} {nxt['y']:.2f}")
        else:
            cmds.append(f"L {nxt['x']:.2f} {nxt['y']:.2f}")
    if is_closed:
        cmds.append("Z")
    return " ".join(cmds)


def _rect_radius_css(node: dict[str, Any]) -> str:
    pts = node.get("points") or []
    radii = [float(p.get("cornerRadius", 0) or 0) for p in pts]
    if len(radii) == 4 and any(r > 0 for r in radii):
        if len(set(round(r, 1) for r in radii)) == 1:
            return f"{radii[0]:.1f}px"
        return " ".join(f"{r:.1f}px" for r in radii)
    fr = float(node.get("fixedRadius", 0) or 0)
    return f"{fr:.1f}px" if fr > 0 else "0px"


def _font_family_css(font_name: str) -> str:
    fn = font_name or "PingFangSC-Regular"
    if "PingFang" in fn or "Hiragino" in fn or "Microsoft" in fn or "SourceHan" in fn:
        return "'PingFang SC', 'Microsoft YaHei', 'Hiragino Sans GB', -apple-system, BlinkMacSystemFont, sans-serif"
    return f"'{fn.split('-')[0]}', 'PingFang SC', 'Microsoft YaHei', sans-serif"


def _font_weight_css(font_name: str) -> int:
    lo = (font_name or "").lower()
    if "heavy" in lo or "black" in lo:
        return 800
    if "bold" in lo:
        return 700
    if "semibold" in lo or "demibold" in lo:
        return 600
    if "medium" in lo:
        return 500
    if "light" in lo or "thin" in lo:
        return 300
    return 400


class _DeterministicSketchRenderer:
    def __init__(self, ref_to_asset: dict[str, dict[str, Any]]):
        self.ref_to_asset = ref_to_asset
        self.svg_id_seq = 0
        self.used_hashes: set[str] = set()
        self.warnings: list[str] = []
        self._warned_keys: set[str] = set()

    def _next_id(self) -> str:
        self.svg_id_seq += 1
        return f"skg{self.svg_id_seq}"

    def _transform_css(self, node: dict[str, Any]) -> str:
        parts = []
        rot = float(node.get("rotation", 0) or 0)
        if abs(rot) > 0.01:
            parts.append(f"rotate({-rot:.2f}deg)")
        if node.get("isFlippedHorizontal"):
            parts.append("scaleX(-1)")
        if node.get("isFlippedVertical"):
            parts.append("scaleY(-1)")
        return " ".join(parts)

    def _box_styles(self, node: dict[str, Any]) -> list[str]:
        st = node.get("style") or {}
        css: list[str] = []
        cs = st.get("contextSettings") or {}
        op = float(cs.get("opacity", 1.0))
        if op < 0.999:
            css.append(f"opacity:{op:.3f}")
        bm = int(cs.get("blendMode", 0) or 0)
        if bm in _BLEND_MODE_CSS and bm != 0:
            css.append(f"mix-blend-mode:{_BLEND_MODE_CSS[bm]}")

        enabled_fills = [f for f in (st.get("fills") or []) if f.get("isEnabled")]
        if enabled_fills:
            bg_layers = []
            for f in reversed(enabled_fills):
                fop = float((f.get("contextSettings") or {}).get("opacity", 1.0))
                ft = int(f.get("fillType", 0) or 0)
                if ft == 0:
                    col = _css_rgba(f.get("color"), fop)
                    bg_layers.append(f"linear-gradient({col},{col})")
                elif ft == 1:
                    bg_layers.append(_linear_gradient_css(f.get("gradient") or {}, fop))
            if len(bg_layers) == 1 and int(enabled_fills[0].get("fillType", 0) or 0) == 0:
                fop = float((enabled_fills[0].get("contextSettings") or {}).get("opacity", 1.0))
                css.append(f"background:{_css_rgba(enabled_fills[0].get('color'), fop)}")
            elif bg_layers:
                css.append(f"background:{', '.join(bg_layers)}")

        enabled_borders = [b for b in (st.get("borders") or []) if b.get("isEnabled")]
        if enabled_borders:
            b = enabled_borders[-1]
            thick = float(b.get("thickness", 1) or 1)
            bop = float((b.get("contextSettings") or {}).get("opacity", 1.0))
            if int(b.get("fillType", 0) or 0) == 0:
                bcol = _css_rgba(b.get("color"), bop)
            else:
                stops = (b.get("gradient") or {}).get("stops") or []
                bcol = _css_rgba(stops[0].get("color") if stops else None, bop)
            css.append(f"border:{thick:.1f}px solid {bcol}")

        shadows = [s for s in (st.get("shadows") or []) if s.get("isEnabled")]
        if shadows:
            s_parts = [
                f"{float(s.get('offsetX', 0) or 0):.1f}px {float(s.get('offsetY', 0) or 0):.1f}px "
                f"{float(s.get('blurRadius', 0) or 0):.1f}px {float(s.get('spread', 0) or 0):.1f}px "
                f"{_css_rgba(s.get('color'))}"
                for s in shadows
            ]
            css.append(f"box-shadow:{', '.join(s_parts)}")

        bl = st.get("blur") or {}
        if bl.get("isEnabled"):
            rad = float(bl.get("radius", 0) or 0)
            if rad > 0:
                if int(bl.get("type", 0) or 0) == 3:
                    css.append(f"backdrop-filter:blur({rad:.1f}px)")
                    css.append(f"-webkit-backdrop-filter:blur({rad:.1f}px)")
                else:
                    css.append(f"filter:blur({rad:.1f}px)")

        tr = self._transform_css(node)
        if tr:
            css.append(f"transform:{tr}")
        return css

    def _render_text(self, node: dict[str, Any]) -> str:
        fr = node.get("frame") or {}
        x, y, w, h = float(fr.get("x", 0)), float(fr.get("y", 0)), float(fr.get("width", 0)), float(fr.get("height", 0))
        attr_str = node.get("attributedString") or {}
        full_text = str(attr_str.get("string") or "")
        attrs = attr_str.get("attributes") or []
        st = node.get("style") or {}
        op = float((st.get("contextSettings") or {}).get("opacity", 1.0))

        text_grad_css = ""
        for tfill in st.get("fills") or []:
            if isinstance(tfill, dict) and tfill.get("isEnabled") and int(tfill.get("fillType") or 0) == 1:
                fop = float((tfill.get("contextSettings") or {}).get("opacity", 1.0))
                text_grad_css = _linear_gradient_css(tfill.get("gradient") or {}, fop)
                break

        align = "left"
        if attrs:
            pstyle = (attrs[0].get("attributes") or {}).get("paragraphStyle") or {}
            align = _TEXT_ALIGN_CSS.get(int(pstyle.get("alignment", 0) or 0), "left")

        text_behav = int(node.get("textBehaviour", 0) or 0)
        white_space = "pre" if text_behav == 0 else "pre-wrap"

        spans: list[str] = []
        if attrs:
            for seg in attrs:
                loc = int(seg.get("location", 0) or 0)
                length = int(seg.get("length", len(full_text)) or 0)
                chunk = full_text[loc : loc + length]
                if not chunk:
                    continue
                a = seg.get("attributes") or {}
                fattr = (a.get("MSAttributedStringFontAttribute") or {}).get("attributes") or {}
                fname = str(fattr.get("name") or "PingFangSC-Regular")
                fsize = float(fattr.get("size", 14) or 14)
                fcol = _css_rgba(a.get("MSAttributedStringColorAttribute"))
                pstyle = a.get("paragraphStyle") or {}
                lh = pstyle.get("maximumLineHeight") or pstyle.get("minimumLineHeight")
                kern = a.get("kerning")
                s_css = [
                    f"font-family:{_font_family_css(fname)}",
                    f"font-size:{fsize:.1f}px",
                    f"font-weight:{_font_weight_css(fname)}",
                    f"line-height:{float(lh):.1f}px" if (lh and float(lh) > 0) else f"line-height:{fsize * 1.35:.1f}px",
                ]
                if text_grad_css:
                    s_css.extend([
                        f"background:{text_grad_css}",
                        "-webkit-background-clip:text",
                        "background-clip:text",
                        "-webkit-text-fill-color:transparent",
                        "color:transparent",
                        "display:inline-block",
                    ])
                else:
                    s_css.append(f"color:{fcol}")
                if kern:
                    s_css.append(f"letter-spacing:{float(kern):.2f}px")
                spans.append(f'<span style="{";".join(s_css)}">{html.escape(chunk)}</span>')
        else:
            spans.append(html.escape(full_text))

        box_css = [
            "position:absolute",
            f"left:{x:.2f}px",
            f"top:{y:.2f}px",
            f"min-width:{w:.2f}px",
            f"height:{h:.2f}px",
            f"text-align:{align}",
            f"white-space:{white_space}",
        ]
        if text_behav == 1:
            box_css.append(f"width:{w:.2f}px")
        if op < 0.999:
            box_css.append(f"opacity:{op:.3f}")
        tr = self._transform_css(node)
        if tr:
            box_css.append(f"transform:{tr}")
        name = html.escape(str(node.get("name") or "text"))
        return f'<div class="sk-text" data-pf-component="{name}" style="{";".join(box_css)}">{"".join(spans)}</div>'

    def _collect_shape_elements(
        self, node: dict[str, Any], ox: float, oy: float, defs: list[str], winding: str
    ) -> str:
        if not node.get("isVisible", True):
            return ""
        cls = node.get("_class")
        fr = node.get("frame") or {}
        nx = ox + float(fr.get("x", 0))
        ny = oy + float(fr.get("y", 0))
        nw = float(fr.get("width", 0))
        nh = float(fr.get("height", 0))

        t_parts = []
        rot = float(node.get("rotation", 0) or 0)
        fh = bool(node.get("isFlippedHorizontal"))
        fv = bool(node.get("isFlippedVertical"))
        cx, cy = nx + nw / 2.0, ny + nh / 2.0
        if abs(rot) > 0.01 or fh or fv:
            t_parts.append(f"translate({cx:.2f},{cy:.2f})")
            if abs(rot) > 0.01:
                t_parts.append(f"rotate({-rot:.2f})")
            if fh or fv:
                t_parts.append(f"scale({-1 if fh else 1},{-1 if fv else 1})")
            t_parts.append(f"translate({-cx:.2f},{-cy:.2f})")

        if cls == "shapeGroup":
            subs = [c for c in (node.get("layers") or []) if c.get("isVisible", True)]
            if not subs:
                return ""
            sub_wr = (node.get("style") or {}).get("windingRule")
            eff_winding = "evenodd" if sub_wr == 1 else ("nonzero" if sub_wr == 0 else winding)
            base_els, sub_els = [], []
            for idx, ch in enumerate(subs):
                bop = int(ch.get("booleanOperation", -1) or -1)
                rendered = self._collect_shape_elements(ch, nx, ny, defs, eff_winding)
                if not rendered:
                    continue
                if idx > 0 and bop == 1:
                    sub_els.append(rendered)
                else:
                    base_els.append(rendered)
            inner = "".join(base_els)
            if sub_els:
                mid = self._next_id()
                defs.append(
                    f'<mask id="{mid}" maskUnits="userSpaceOnUse" x="-1000" y="-1000" width="4000" height="4000">'
                    f'<rect x="-1000" y="-1000" width="4000" height="4000" fill="white"/>'
                    f'<g fill="black" stroke="none">{"".join(sub_els)}</g>'
                    f"</mask>"
                )
                inner = f'<g mask="url(#{mid})">{inner}</g>'
            return f'<g transform="{" ".join(t_parts)}">{inner}</g>' if t_parts else inner

        pts = node.get("points") or []
        if pts:
            d = _points_to_svg_path(pts, nw, nh, bool(node.get("isClosed", True)))
            if not d:
                return ""
            loc_t = list(t_parts)
            if abs(nx) > 0.01 or abs(ny) > 0.01:
                loc_t.append(f"translate({nx:.2f},{ny:.2f})")
            t_attr = f' transform="{" ".join(loc_t)}"' if loc_t else ""
            return f'<path d="{d}"{t_attr} fill-rule="{winding}"/>'
        if cls == "oval":
            t_attr = f' transform="{" ".join(t_parts)}"' if t_parts else ""
            return f'<ellipse cx="{cx:.2f}" cy="{cy:.2f}" rx="{nw/2:.2f}" ry="{nh/2:.2f}"{t_attr}/>'
        if cls == "rectangle":
            t_attr = f' transform="{" ".join(t_parts)}"' if t_parts else ""
            rr = float(node.get("fixedRadius", 0) or 0)
            return f'<rect x="{nx:.2f}" y="{ny:.2f}" width="{nw:.2f}" height="{nh:.2f}" rx="{rr:.2f}"{t_attr}/>'
        return ""

    def _render_svg_shape(self, node: dict[str, Any], is_group: bool = False) -> str:
        fr = node.get("frame") or {}
        x, y, w, h = float(fr.get("x", 0)), float(fr.get("y", 0)), float(fr.get("width", 0)), float(fr.get("height", 0))
        if w <= 0.1 and h <= 0.1:
            return ""
        st = node.get("style") or {}
        op = float((st.get("contextSettings") or {}).get("opacity", 1.0))
        winding = "evenodd" if st.get("windingRule") == 1 else "nonzero"

        defs: list[str] = []
        fill_attr = "none"
        enabled_fills = [f for f in (st.get("fills") or []) if f.get("isEnabled")]
        if enabled_fills:
            f = enabled_fills[-1]
            fop = float((f.get("contextSettings") or {}).get("opacity", 1.0))
            if int(f.get("fillType", 0) or 0) == 0:
                fill_attr = _css_rgba(f.get("color"), fop)
            elif int(f.get("fillType", 0) or 0) == 1:
                gid = self._next_id()
                defs.append(_gradient_svg_def(gid, f.get("gradient") or {}, fop))
                fill_attr = f"url(#{gid})"

        stroke_attr = "none"
        stroke_w = 0.0
        enabled_borders = [b for b in (st.get("borders") or []) if b.get("isEnabled")]
        if enabled_borders:
            b = enabled_borders[-1]
            stroke_w = float(b.get("thickness", 1) or 1)
            bop = float((b.get("contextSettings") or {}).get("opacity", 1.0))
            if int(b.get("fillType", 0) or 0) == 0:
                stroke_attr = _css_rgba(b.get("color"), bop)
            else:
                gid = self._next_id()
                defs.append(_gradient_svg_def(gid, b.get("gradient") or {}, bop))
                stroke_attr = f"url(#{gid})"

        pad = math.ceil(stroke_w) if stroke_w > 0 else 0
        vb_w, vb_h = max(1.0, w), max(1.0, h)
        if is_group:
            local_root = {
                **node,
                "frame": {"x": 0, "y": 0, "width": w, "height": h},
                "rotation": 0,
                "isFlippedHorizontal": False,
                "isFlippedVertical": False,
            }
            geom_html = self._collect_shape_elements(local_root, 0.0, 0.0, defs, winding)
        else:
            d = _points_to_svg_path(node.get("points") or [], w, h, bool(node.get("isClosed", True)))
            geom_html = f'<path d="{d}" fill-rule="{winding}"/>' if d else ""
        if not geom_html:
            return ""

        wrap_css = [
            "position:absolute",
            f"left:{x - pad:.2f}px",
            f"top:{y - pad:.2f}px",
            f"width:{vb_w + 2 * pad:.2f}px",
            f"height:{vb_h + 2 * pad:.2f}px",
            "overflow:visible",
        ]
        if op < 0.999:
            wrap_css.append(f"opacity:{op:.3f}")
        tr = self._transform_css(node)
        if tr:
            wrap_css.append(f"transform:{tr}")
        defs_html = f"<defs>{''.join(defs)}</defs>" if defs else ""
        stroke_line = (
            f' stroke="{stroke_attr}" stroke-width="{stroke_w:.2f}" stroke-linecap="round" stroke-linejoin="round"'
            if stroke_attr != "none"
            else ""
        )
        name = html.escape(str(node.get("name") or "shape"))
        return (
            f'<svg class="sk-svg" data-pf-component="{name}" style="{";".join(wrap_css)}" '
            f'viewBox="{-pad} {-pad} {vb_w + 2 * pad:.2f} {vb_h + 2 * pad:.2f}">'
            f'{defs_html}<g fill="{fill_attr}"{stroke_line}>{geom_html}</g></svg>'
        )

    def _render_children(self, layers: list[dict[str, Any]]) -> str:
        out: list[str] = []
        i, n = 0, len(layers)
        while i < n:
            ch = layers[i]
            if not ch.get("isVisible", True):
                i += 1
                continue
            if ch.get("hasClippingMask"):
                mfr = ch.get("frame") or {}
                mx, my = float(mfr.get("x", 0)), float(mfr.get("y", 0))
                mw, mh = float(mfr.get("width", 0)), float(mfr.get("height", 0))
                mrad = "50%" if ch.get("_class") == "oval" else _rect_radius_css(ch)
                clip_css = [
                    "position:absolute",
                    f"left:{mx:.2f}px",
                    f"top:{my:.2f}px",
                    f"width:{mw:.2f}px",
                    f"height:{mh:.2f}px",
                    f"border-radius:{mrad}",
                    "overflow:hidden",
                ] + self._box_styles(ch)
                masked = []
                j = i + 1
                while j < n:
                    sib = layers[j]
                    if sib.get("shouldBreakMaskChain"):
                        break
                    if sib.get("isVisible", True):
                        masked.append(self._render_node(sib))
                    j += 1
                mname = html.escape(str(ch.get("name") or "mask"))
                out.append(
                    f'<div class="sk-mask" data-pf-component="{mname}" style="{";".join(clip_css)}">'
                    f'<div style="position:absolute;left:{-mx:.2f}px;top:{-my:.2f}px;width:0;height:0;">{"".join(masked)}</div></div>'
                )
                i = j
            else:
                out.append(self._render_node(ch))
                i += 1
        return "".join(out)

    def _render_node(self, node: dict[str, Any]) -> str:
        if not node.get("isVisible", True):
            return ""
        cls = node.get("_class")
        fr = node.get("frame") or {}
        x, y, w, h = float(fr.get("x", 0)), float(fr.get("y", 0)), float(fr.get("width", 0)), float(fr.get("height", 0))
        raw_name = str(node.get("name") or cls)
        name = html.escape(raw_name)

        if cls == "text":
            return self._render_text(node)

        if cls == "bitmap":
            ref = str((node.get("image") or {}).get("_ref") or "")
            asset = self.ref_to_asset.get(ref)
            if not asset:
                return ""
            chash = str(asset.get("crop_hash") or "")
            if not chash:
                return ""
            self.used_hashes.add(chash)
            # Detect distorted bitmap (e.g. uncropped full-screen export shoved into tiny header box)
            aw, ah = float(asset.get("width") or 0), float(asset.get("height") or 0)
            if aw >= 800 and w > 0 and h > 0 and ah > 0:
                img_ar = aw / ah
                box_ar = w / h
                ratio_diff = max(img_ar / box_ar, box_ar / img_ar)
                if ratio_diff >= 2.2:
                    wkey = f"{chash}:{int(w)}x{int(h)}"
                    if wkey not in self._warned_keys:
                        self._warned_keys.add(wkey)
                        self.warnings.append(
                            f"检测到疑似导出丢失裁剪的位图「{raw_name[:32]}」（原图 {int(aw)}×{int(ah)} 被放入 {int(w)}×{int(h)} 框），建议后续对话中对照参考 PNG 替换为原生控件"
                        )
            # Use smart top-aligned cover framing for vertical portraits placed in squarer slots
            fit_css = ["object-fit:fill"]
            if aw > 0 and ah > 0 and w > 0 and h > 0:
                img_v_ar = ah / aw
                box_v_ar = h / w
                if img_v_ar >= 1.45 and box_v_ar < img_v_ar * 0.78:
                    fit_css = ["object-fit:cover", "object-position:top center"]
            css = [
                "position:absolute",
                f"left:{x:.2f}px",
                f"top:{y:.2f}px",
                f"width:{w:.2f}px",
                f"height:{h:.2f}px",
                *fit_css,
                "display:block",
            ] + self._box_styles(node)
            return f'<img class="sk-bitmap" data-pf-component="{name}" src="./assets/{chash}.png" alt="{name}" style="{";".join(css)}"/>'

        if cls == "rectangle":
            css = [
                "position:absolute",
                f"left:{x:.2f}px",
                f"top:{y:.2f}px",
                f"width:{w:.2f}px",
                f"height:{h:.2f}px",
                f"border-radius:{_rect_radius_css(node)}",
            ] + self._box_styles(node)
            return f'<div class="sk-rect" data-pf-component="{name}" style="{";".join(css)}"></div>'

        if cls == "oval":
            css = [
                "position:absolute",
                f"left:{x:.2f}px",
                f"top:{y:.2f}px",
                f"width:{w:.2f}px",
                f"height:{h:.2f}px",
                "border-radius:50%",
            ] + self._box_styles(node)
            return f'<div class="sk-oval" data-pf-component="{name}" style="{";".join(css)}"></div>'

        if cls == "shapePath":
            return self._render_svg_shape(node, is_group=False)

        if cls == "shapeGroup":
            return self._render_svg_shape(node, is_group=True)

        if cls == "group":
            css = [
                "position:absolute",
                f"left:{x:.2f}px",
                f"top:{y:.2f}px",
                f"width:{w:.2f}px",
                f"height:{h:.2f}px",
            ] + self._box_styles(node)
            inner = self._render_children(node.get("layers") or [])
            return f'<div class="sk-group" data-pf-component="{name}" style="{";".join(css)}">{inner}</div>'

        return ""

    def compile_artboard_document(self, ab: dict[str, Any]) -> tuple[str, str]:
        ab_name = str(ab.get("name") or "Sketch Artboard")
        fr = ab.get("frame") or {}
        w = max(1, int(round(float(fr.get("width", 1920)))))
        h = max(1, int(round(float(fr.get("height", 1200)))))
        bg = _css_rgba(ab.get("backgroundColor")) if ab.get("hasBackgroundColor", True) else "#000000"
        inner = self._render_children(ab.get("layers") or [])
        doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{html.escape(ab_name)}</title>
<style>
  *, *::before, *::after {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    width: 100%;
    height: 100%;
    background: {bg};
    overflow: hidden;
    font-family: 'PingFang SC', 'Microsoft YaHei', -apple-system, BlinkMacSystemFont, sans-serif;
  }}
  #sk-stage {{
    width: 100vw;
    height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
  }}
  #sk-artboard {{
    position: relative;
    width: {w}px;
    height: {h}px;
    background: {bg};
    overflow: hidden;
    transform-origin: center center;
    flex-shrink: 0;
  }}
</style>
</head>
<body>
  <div id="sk-stage">
    <div id="sk-artboard" data-pf-component="{html.escape(ab_name)}" data-sketch-w="{w}" data-sketch-h="{h}">{inner}</div>
  </div>
<script>
  (function () {{
    var board = document.getElementById('sk-artboard');
    if (!board) return;
    var aw = Number(board.getAttribute('data-sketch-w')) || {w};
    var ah = Number(board.getAttribute('data-sketch-h')) || {h};
    function fit() {{
      var scale = Math.min(window.innerWidth / aw, window.innerHeight / ah);
      board.style.transform = 'scale(' + scale.toFixed(5) + ')';
    }}
    window.addEventListener('resize', fit);
    fit();
  }})();
</script>
</body>
</html>
"""
        return ab_name, doc


def compile_sketch_artboard_html(
    user_ldap: str,
    project_id: str,
    artboard_id: str,
) -> tuple[str, str, list[str], list[str]]:
    """Deterministically compile a parsed Sketch artboard into a 1:1 HTML document.
    Returns (artboard_name, html_text, warnings, used_crop_hashes).
    """
    aid = (artboard_id or "").strip()
    if not _SAFE_ARTBOARD_ID_RE.match(aid):
        raise ValueError("非法的 Sketch 画板 ID")
    sketch_dir = get_nas_sketch_dir(user_ldap, project_id)
    raw_path = sketch_dir / "artboards" / f"{aid}_raw.json"
    ref_path = sketch_dir / "ref_assets.json"
    if not raw_path.exists():
        raise FileNotFoundError("未找到该画板的原始编译数据，请重新导入 .sketch 文件")
    ab_layer = json.loads(raw_path.read_text(encoding="utf-8"))
    ref_to_asset = json.loads(ref_path.read_text(encoding="utf-8")) if ref_path.exists() else {}
    renderer = _DeterministicSketchRenderer(ref_to_asset)
    ab_name, html_doc = renderer.compile_artboard_document(ab_layer)
    return ab_name, html_doc, renderer.warnings, sorted(renderer.used_hashes)


# ---------------------------------------------------------------------------
# AI Reconstruction Prompt Planner (Sketch Spec + Warnings + Optional Ref PNG)
# ---------------------------------------------------------------------------

_SKETCH_PROMPT_PLANNER_SYSTEM = """你是资深医疗/企业级前端架构师与原型设计总监。
你的任务是根据一份 Sketch 画板的精确源码 Spec（含尺寸、配色、渐变、精确文案、无损位图与自动导出的 SVG 图标清单）、可选的视觉参考截图，以及畸变位图检测告警，直接生成一段**可直接粘贴给 AI 编程助手（Claude Code）执行的高保真语义重建 Prompt**。

严格要求：
1. **直接输出 Prompt 正文**，严禁添加任何开场白（如“好的，以下是...”）、结束语或 Markdown 代码块围栏（不要用 ``` 包裹）。
2. 全文严格控制在 **900~1800 字**之间（精炼、高信息密度、可直接执行），分两大板块：
   - **一、视觉与布局铁律（100% 还原原稿）**：
     - 明确基准画板尺寸、整体深浅主题底色与容器形态，要求使用语义化 Flexbox/Grid 布局（严禁整页退化为绝对定位死图）。
     - 按空间分区（顶栏 / 左栏 / 中栏 / 右栏 / 底部操作栏等）拆解核心视觉结构，保留关键色值、渐变文字（如 Spec 标注了 `[渐变文字:...]` 则明确要求 `background-clip: text`）、毛玻璃/半透明卡片、选中态高亮光晕等细节。
     - 若 Spec 含自动导出的 SVG 矢量图标/Logo，明确要求直接用 `<img src="./assets/<hash>.svg">` 1:1 复用；若含竖向人像位图，明确要求 `object-fit: cover; object-position: top center`。
     - 若下方提供了【畸变位图告警】，**必须**专门写一条修正指令：严禁使用拉伸畸变的底层截图位图，改用干净的原生 Flex 控件重构该区域。
     - 强调 100% 照抄原稿精确文案，不编造无关字段。
   - **二、可演示的临床/业务交互（不破坏原始视觉层级）**：
     - 结合画板中真实存在的输入框、下拉选择、胶囊开关、人体部位、手风琴列表、方案卡片与主操作按钮，设计 3~5 条高完成度、可真实点击演示的前端交互闭环（含必填项校验、状态切换反馈或轻量弹窗/抽屉）。
3. 严禁虚构画板中不存在的页面模块，所有字段名与按钮文案必须与 Spec/参考图保持一致。"""


async def draft_sketch_reconstruction_prompt(
    user_ldap: str,
    project_id: str,
    artboard_id: str,
    *,
    api_key: str,
    gateway_base_url: str,
    model_id: str,
    reference_image_hash: str | None = None,
    user_hint: str | None = None,
) -> tuple[str, str, bool, int, list[str]]:
    """Generate a structured high-fidelity CC reconstruction prompt from Sketch Spec (+ optional ref PNG).
    Returns (prompt_text, artboard_name, used_reference_image, latency_ms, warnings).
    """
    import base64
    import time
    import httpx
    from app.deconstruct import (
        VISION_MAX_EDGE,
        _extract_anthropic_text,
        _normalize_messages_endpoint,
        _post_gateway_messages,
    )
    from app.sanitizer import sanitize_text

    ab_meta, spec_md, _mounted_assets = load_sketch_artboard_bundle(user_ldap, project_id, artboard_id)
    ab_name = str(ab_meta.get("name") or "未命名画板")

    compile_warnings: list[str] = []
    try:
        _, _, compile_warnings, _ = compile_sketch_artboard_html(user_ldap, project_id, artboard_id)
    except Exception:
        compile_warnings = []

    user_content: list[dict[str, Any]] = []
    used_ref = False
    if reference_image_hash:
        try:
            ref_path = get_nas_deconstruct_asset_path(user_ldap, project_id, "sources", reference_image_hash)
            if ref_path.exists():
                raw_png = ref_path.read_bytes()
                with Image.open(io.BytesIO(raw_png)) as im:
                    im.load()
                    w, h = im.size
                    if max(w, h) > VISION_MAX_EDGE:
                        scale = VISION_MAX_EDGE / float(max(w, h))
                        resized = im.resize(
                            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                            Image.Resampling.LANCZOS,
                        )
                        vbuf = io.BytesIO()
                        resized.save(vbuf, format="PNG", compress_level=6)
                        raw_png = vbuf.getvalue()
                user_content.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": base64.b64encode(raw_png).decode("ascii"),
                        },
                    }
                )
                used_ref = True
        except Exception:
            used_ref = False

    warn_block = ""
    if compile_warnings:
        warn_block = "\n\n【畸变位图自动检测告警（请在 Prompt 中明确要求用原生控件替换）】\n" + "\n".join(
            f"- {w}" for w in compile_warnings
        )

    hint_block = ""
    clean_hint = sanitize_text(user_hint or "").strip()
    if clean_hint:
        hint_block = f"\n\n【用户额外补充需求（请自然融入重建 Prompt）】\n{clean_hint}"

    ref_note = (
        "上方附带了该画板的视觉参考原图，请结合图像视觉层级与下方 Sketch 源码 Spec 共同规划。"
        if used_ref
        else "本次未附带参考 PNG，请完全基于下方 Sketch 源码 Spec 规划。"
    )
    user_text = (
        f"请为画板「{ab_name}」（{ab_meta.get('width')}×{ab_meta.get('height')}px）生成一段可直接发给 Claude Code 执行的高保真交互重建 Prompt。\n"
        f"{ref_note}"
        f"{warn_block}"
        f"{hint_block}\n\n"
        f"【Sketch 源码精确 Spec】\n{spec_md[:14000]}"
    )
    user_content.append({"type": "text", "text": user_text})

    endpoint = _normalize_messages_endpoint(gateway_base_url)
    headers = {
        "x-api-key": api_key,
        "Authorization": f"Bearer {api_key}",
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    body = {
        "model": model_id,
        "max_tokens": 2800,
        "system": _SKETCH_PROMPT_PLANNER_SYSTEM,
        "messages": [{"role": "user", "content": user_content}],
    }

    t0 = time.monotonic()
    try:
        resp = await _post_gateway_messages(endpoint, headers, body)
    except httpx.TimeoutException:
        raise ValueError("生成重建提示词超时（超过 60 秒），请稍后重试")
    except Exception as exc:
        raise ValueError(f"连接模型网关失败: {sanitize_text(str(exc), 300)}")

    if resp.status_code >= 400:
        raise ValueError(f"模型网关返回错误 HTTP {resp.status_code}: {sanitize_text(resp.text, 300)}")

    raw_text = _extract_anthropic_text(resp.json()).strip()
    if raw_text.startswith("```"):
        raw_text = re.sub(r"^```[a-zA-Z0-9_-]*\n?", "", raw_text)
        raw_text = re.sub(r"\n?```$", "", raw_text).strip()
    if not raw_text:
        raise ValueError("模型未返回有效提示词内容，请重试")

    latency_ms = int((time.monotonic() - t0) * 1000)
    return raw_text[:4800], ab_name, used_ref, latency_ms, compile_warnings
