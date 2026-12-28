from __future__ import annotations

import re
from typing import Optional

from lxml import html as lxml_html
from pydantic import BaseModel, Field

from .schemas import VisualRoleTarget


class VisualPatchOp(BaseModel):
    pf_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    component_name: Optional[str] = Field(default=None, max_length=120)
    dx: Optional[int] = Field(default=None, ge=-4000, le=4000)
    dy: Optional[int] = Field(default=None, ge=-4000, le=4000)
    width: Optional[int] = Field(default=None, ge=16, le=4096)
    height: Optional[int] = Field(default=None, ge=12, le=4096)
    text: Optional[str] = Field(default=None, max_length=2000)
    reorder_delta: Optional[int] = Field(default=None, ge=-20, le=20)
    role_target: Optional[VisualRoleTarget] = Field(default=None)


class VisualPatchRequest(BaseModel):
    patches: list[VisualPatchOp] = Field(..., min_length=1, max_length=100)
    summary: str = Field(default="", max_length=200)


_TAGGABLE_TAGS = {
    "header", "nav", "main", "aside", "section", "article", "footer",
    "div", "form", "table", "ul", "ol", "li",
    "button", "input", "textarea", "select", "a", "h1", "h2", "h3", "h4", "h5", "h6", "p", "img", "canvas", "svg",
}

_PROTECTED_BLOCK_RE = re.compile(
    r"(<(?:script|style)\b[^>]*>[\s\S]*?</(?:script|style)>)",
    re.IGNORECASE,
)

_OPEN_TAG_RE = re.compile(r"<([a-zA-Z][a-zA-Z0-9]*)(\b[^>]*?)(\s*/?)>")


def inject_pf_ids(raw_html: str) -> str:
    """
    Deterministically inject `data-pf-id="pf_el_N"` onto editable elements inside <body>
    without touching <script> or <style> contents.
    """
    if not raw_html:
        return raw_html

    # Split out <script> and <style> blocks so we NEVER modify JS/CSS code
    parts = _PROTECTED_BLOCK_RE.split(raw_html)
    counter = 0
    in_body = False
    has_body_tag = bool(re.search(r"<body\b", raw_html, re.IGNORECASE))

    # Find highest existing pf_el_N if already partially tagged
    for m in re.finditer(r'data-pf-id=["\']pf_el_(\d+)["\']', raw_html):
        counter = max(counter, int(m.group(1)))

    def _tag_repl(match: re.Match[str]) -> str:
        nonlocal counter, in_body
        tag = match.group(1).lower()
        attrs = match.group(2)
        self_close = match.group(3)
        if tag == "body":
            in_body = True
            return match.group(0)
        if has_body_tag and not in_body:
            return match.group(0)
        has_comp_attr = bool(re.search(r"\bdata-pf-component\s*=", attrs, re.IGNORECASE))
        if tag not in _TAGGABLE_TAGS and not has_comp_attr:
            return match.group(0)
        if re.search(r"\bdata-pf-id\s*=", attrs, re.IGNORECASE):
            return match.group(0)
        counter += 1
        return f'<{match.group(1)}{attrs} data-pf-id="pf_el_{counter}"{self_close}>'

    out_parts: list[str] = []
    for idx, chunk in enumerate(parts):
        if idx % 2 == 1:
            # Protected <script> or <style> block
            out_parts.append(chunk)
        else:
            out_parts.append(_OPEN_TAG_RE.sub(_tag_repl, chunk))
    return "".join(out_parts)


_OVERRIDE_STYLE_RE = re.compile(
    r'<style\s+id=["\']pf-visual-overrides["\'][^>]*>([\s\S]*?)</style>',
    re.IGNORECASE,
)


def _parse_existing_override_rules(css_text: str) -> dict[str, dict[str, str]]:
    """Parse existing `[data-pf-id="..."]` or `[data-pf-component="..."]` blocks so repeated edits merge cleanly."""
    rules: dict[str, dict[str, str]] = {}
    for m in re.finditer(r'(\[data-pf-(?:id|component)="[^"]+"\])\s*\{([^}]*)\}', css_text):
        selector = m.group(1)
        body = m.group(2)
        props: dict[str, str] = {}
        for decl in body.split(";"):
            if ":" in decl:
                k, v = decl.split(":", 1)
                k = k.strip().lower()
                v = v.strip()
                if k and v:
                    props[k] = v
        if props:
            rules[selector] = props
    return rules


_ROLE_BASE_CSS = (
    '[data-pf-role="button"] { cursor: pointer; transition: transform 0.12s ease, filter 0.12s ease; }\n'
    '[data-pf-role="button"]:hover { filter: brightness(1.06); }\n'
    '[data-pf-role="button"]:active { transform: scale(0.98); }\n'
    '[data-pf-role="texture"] { pointer-events: none; user-select: none; }\n'
    '[data-pf-role="textbox"] { box-sizing: border-box; }'
)


def _serialize_override_rules(rules: dict[str, dict[str, str]], include_role_css: bool = False) -> str:
    lines = ["/* ProtoForge Route-B Visual Edit Overrides */"]
    if include_role_css:
        lines.append(_ROLE_BASE_CSS)
    for selector, props in rules.items():
        if not props:
            continue
        decls = " ".join(f"{k}: {v};" for k, v in props.items())
        lines.append(f"{selector} {{ {decls} }}")
    return "\n".join(lines)


def _apply_role_target_lxml(el: lxml_html.HtmlElement, role_target: str) -> lxml_html.HtmlElement:
    """Losslessly convert an lxml element between texture / button / textbox while preserving geometry & origin img."""
    parent = el.getparent()
    tag = (el.tag or "").lower() if isinstance(el.tag, str) else ""

    orig_src = el.attrib.get("data-pf-origin-src") or ""
    orig_alt = el.attrib.get("data-pf-origin-alt") or ""
    orig_text = el.attrib.get("data-pf-origin-text") or ""

    if not orig_src and tag == "img" and el.attrib.get("src"):
        orig_src = el.attrib.get("src", "")
        orig_alt = el.attrib.get("alt", "")

    if not orig_text:
        raw_txt = (el.text_content() or "").strip() if tag != "input" else (el.attrib.get("value") or el.attrib.get("placeholder") or "").strip()
        orig_text = raw_txt or orig_alt

    preserved_attrs: dict[str, str] = {}
    for k in ("id", "class", "style", "data-pf-id", "data-pf-component", "aria-label", "title"):
        if k in el.attrib and el.attrib[k]:
            preserved_attrs[k] = el.attrib[k]
    if orig_src:
        preserved_attrs["data-pf-origin-src"] = orig_src
    if orig_alt:
        preserved_attrs["data-pf-origin-alt"] = orig_alt
    if orig_text:
        preserved_attrs["data-pf-origin-text"] = orig_text[:200]
    preserved_attrs["data-pf-role"] = role_target

    if role_target == "button" and tag not in ("input", "textarea"):
        if orig_src:
            el.attrib["data-pf-origin-src"] = orig_src
        if orig_alt:
            el.attrib["data-pf-origin-alt"] = orig_alt
        if orig_text:
            el.attrib["data-pf-origin-text"] = orig_text[:200]
        el.attrib["data-pf-role"] = "button"
        if tag != "button":
            el.attrib["role"] = "button"
            if "tabindex" not in el.attrib:
                el.attrib["tabindex"] = "0"
        if orig_text and not el.attrib.get("aria-label"):
            el.attrib["aria-label"] = orig_text[:60]
        style_val = el.attrib.get("style", "")
        if "cursor:" not in style_val:
            el.attrib["style"] = f"{style_val.rstrip('; ')}; cursor:pointer;".lstrip("; ")
        return el

    if role_target == "texture" and tag not in ("button", "input", "textarea"):
        el.attrib["data-pf-role"] = "texture"
        if el.attrib.get("role") == "button":
            el.attrib.pop("role", None)
        if el.attrib.get("tabindex") == "0":
            el.attrib.pop("tabindex", None)
        return el

    if role_target == "button":
        new_el = lxml_html.Element("button")
        new_el.attrib["type"] = "button"
        for k, v in preserved_attrs.items():
            new_el.attrib[k] = v
        if orig_src:
            style_val = new_el.attrib.get("style", "")
            if "background:" not in style_val and "background-color:" not in style_val:
                style_val = f"{style_val}; padding:0; border:none; background:transparent; cursor:pointer;".lstrip("; ")
            new_el.attrib["style"] = style_val
            inner_img = lxml_html.Element("img")
            inner_img.attrib["src"] = orig_src
            if orig_alt:
                inner_img.attrib["alt"] = orig_alt
            inner_img.attrib["style"] = "width:100%;height:100%;object-fit:contain;display:block;pointer-events:none;"
            new_el.append(inner_img)
        else:
            if tag not in ("input", "textarea", "img") and len(el) > 0:
                new_el.text = el.text
                for child in list(el):
                    new_el.append(child)
            else:
                new_el.text = orig_text or "按钮"
    elif role_target == "textbox":
        new_el = lxml_html.Element("input")
        new_el.attrib["type"] = "text"
        for k, v in preserved_attrs.items():
            new_el.attrib[k] = v
        new_el.attrib["placeholder"] = (orig_text or orig_alt or "请输入...")[:80]
        if tag == "input" and el.attrib.get("value"):
            new_el.attrib["value"] = el.attrib["value"]
    else:  # texture
        if orig_src:
            new_el = lxml_html.Element("img")
            new_el.attrib["src"] = orig_src
            if orig_alt:
                new_el.attrib["alt"] = orig_alt
            for k, v in preserved_attrs.items():
                new_el.attrib[k] = v
        else:
            new_el = lxml_html.Element("div")
            for k, v in preserved_attrs.items():
                new_el.attrib[k] = v
            if tag not in ("input", "textarea", "img") and len(el) > 0:
                new_el.text = el.text
                for child in list(el):
                    new_el.append(child)
            else:
                new_el.text = orig_text

    new_el.tail = el.tail
    if parent is not None:
        idx = list(parent).index(el)
        parent.remove(el)
        parent.insert(idx, new_el)
    return new_el


def apply_visual_patches(raw_html: str, patches: list[VisualPatchOp]) -> str:
    """
    Surgically apply Route-B visual edits (non-destructive position/resize CSS overrides,
    direct text updates, and Flex/Grid sibling reordering) back into the single-file HTML.
    Protects all <script> blocks verbatim so interactive JS is never corrupted.
    """
    html = inject_pf_ids(raw_html)

    # 1. Extract & merge existing <style id="pf-visual-overrides">
    existing_match = _OVERRIDE_STYLE_RE.search(html)
    rules = _parse_existing_override_rules(existing_match.group(1)) if existing_match else {}

    dom_ops: list[VisualPatchOp] = []
    for op in patches:
        # For dynamically JS-rendered elements (pf_dyn_*), target by [data-pf-component="..."] so CSS persists across reloads
        if op.pf_id.startswith("pf_dyn_") and op.component_name:
            safe_cn = op.component_name.replace("\\", "").replace('"', "").strip()
            selector = f'[data-pf-component="{safe_cn}"]' if safe_cn else f'[data-pf-id="{op.pf_id}"]'
        else:
            selector = f'[data-pf-id="{op.pf_id}"]'
        props = rules.setdefault(selector, {})
        if op.dx is not None or op.dy is not None:
            dx = op.dx or 0
            dy = op.dy or 0
            if dx != 0 or dy != 0:
                props["position"] = "relative !important"
                props["transform"] = f"translate({dx}px, {dy}px) !important"
                props["z-index"] = "10"
            else:
                props.pop("transform", None)
        if op.width is not None:
            props["width"] = f"{op.width}px !important"
            props["max-width"] = "none !important"
        if op.height is not None:
            props["height"] = f"{op.height}px !important"
        if op.text is not None or (op.reorder_delta is not None and op.reorder_delta != 0) or op.role_target is not None:
            dom_ops.append(op)

    # 2. Apply DOM-level text / sibling reorder ops while protecting <script> & <style> blocks
    if dom_ops:
        protected: list[str] = []

        def _stash(m: re.Match[str]) -> str:
            idx = len(protected)
            protected.append(m.group(0))
            return f"<!--PF_PROTECTED_BLOCK_{idx}-->"

        safe_html = _PROTECTED_BLOCK_RE.sub(_stash, html)
        doctype_match = re.match(r"^\s*(<!DOCTYPE[^>]*>)", safe_html, re.IGNORECASE)
        doctype = doctype_match.group(1) if doctype_match else "<!DOCTYPE html>"

        doc = lxml_html.fromstring(safe_html)
        for op in dom_ops:
            nodes = doc.xpath(f'//*[@data-pf-id="{op.pf_id}"]')
            if not nodes:
                continue
            el = nodes[0]
            if op.role_target is not None:
                el = _apply_role_target_lxml(el, op.role_target)
            if op.text is not None:
                # Replace primary text cleanly (preserve child icons if any, else replace text)
                if el.tag == "input":
                    el.attrib["placeholder"] = op.text
                elif len(el) == 0:
                    el.text = op.text
                else:
                    el.text = op.text
            if op.reorder_delta is not None and op.reorder_delta != 0:
                parent = el.getparent()
                if parent is not None:
                    siblings = list(parent)
                    cur_idx = siblings.index(el)
                    new_idx = max(0, min(len(siblings) - 1, cur_idx + op.reorder_delta))
                    if new_idx != cur_idx:
                        parent.remove(el)
                        parent.insert(new_idx, el)

        serialized = lxml_html.tostring(doc, encoding="unicode", method="html")
        if not serialized.lstrip().lower().startswith("<!doctype"):
            serialized = f"{doctype}\n{serialized}"
        for idx, block in enumerate(protected):
            serialized = serialized.replace(f"<!--PF_PROTECTED_BLOCK_{idx}-->", block, 1)
        html = serialized

    # 3. Write updated <style id="pf-visual-overrides"> block right before </head>
    has_role_ops = any(op.role_target is not None for op in patches) or ('data-pf-role="' in html)
    css_body = _serialize_override_rules(rules, include_role_css=has_role_ops)
    style_tag = f'<style id="pf-visual-overrides">\n{css_body}\n</style>'
    if _OVERRIDE_STYLE_RE.search(html):
        html = _OVERRIDE_STYLE_RE.sub(lambda _: style_tag, html, count=1)
    elif re.search(r"</head>", html, re.IGNORECASE):
        html = re.sub(r"</head>", lambda _: f"{style_tag}\n</head>", html, count=1, flags=re.IGNORECASE)
    else:
        html = f"{style_tag}\n{html}"

    return html


_VISUAL_OVERRIDES_STATE_RE = re.compile(
    r"/\*\s*PF_VISUAL_OVERRIDES_JSON_START\s+([\s\S]*?)\s+PF_VISUAL_OVERRIDES_JSON_END\s*\*/"
)


def build_visual_overrides_script(patches: list[VisualPatchOp], existing_js: str = "") -> str:
    """
    Generate or merge a self-contained `visual_overrides.js` for modular multi-screen `src/` projects.
    Preserves modular source isolation (views/*.js, modals/*.js) while applying CSS position/resize
    and DOM text/reorder overrides cleanly at runtime (including dynamically rendered modals).
    """
    import json as _json

    state: dict = {"css": {}, "dom": []}
    if existing_js:
        m = _VISUAL_OVERRIDES_STATE_RE.search(existing_js)
        if m:
            try:
                loaded = _json.loads(m.group(1))
                if isinstance(loaded, dict):
                    state["css"] = dict(loaded.get("css") or {})
                    state["dom"] = list(loaded.get("dom") or [])
            except Exception:
                pass

    css_rules: dict[str, dict[str, str]] = state["css"]
    dom_ops: list[dict] = state["dom"]

    for op in patches:
        if op.pf_id.startswith("pf_dyn_") and op.component_name:
            safe_cn = op.component_name.replace("\\", "").replace('"', "").strip()
            selector = f'[data-pf-component="{safe_cn}"]' if safe_cn else f'[data-pf-id="{op.pf_id}"]'
        else:
            selector = f'[data-pf-id="{op.pf_id}"]'
        props = css_rules.setdefault(selector, {})
        if op.dx is not None or op.dy is not None:
            dx = op.dx or 0
            dy = op.dy or 0
            if dx != 0 or dy != 0:
                props["position"] = "relative !important"
                props["transform"] = f"translate({dx}px, {dy}px) !important"
                props["z-index"] = "10"
            else:
                props.pop("transform", None)
        if op.width is not None:
            props["width"] = f"{op.width}px !important"
            props["max-width"] = "none !important"
        if op.height is not None:
            props["height"] = f"{op.height}px !important"
        if op.text is not None or (op.reorder_delta is not None and op.reorder_delta != 0) or op.role_target is not None:
            dom_ops.append(
                {
                    "selector": selector,
                    "text": op.text,
                    "reorder_delta": op.reorder_delta,
                    "role_target": op.role_target,
                }
            )

    has_role_ops = any(d.get("role_target") for d in dom_ops)
    css_text = _serialize_override_rules(css_rules, include_role_css=has_role_ops)
    state_json = _json.dumps(state, ensure_ascii=False)
    css_json = _json.dumps(css_text, ensure_ascii=False)
    dom_json = _json.dumps(dom_ops, ensure_ascii=False)

    return (
        "/* ProtoForge Modular Visual Overrides (auto-maintained; preserves src/ isolation) */\n"
        f"/* PF_VISUAL_OVERRIDES_JSON_START {state_json} PF_VISUAL_OVERRIDES_JSON_END */\n"
        "(function() {\n"
        "  if (window.__PF_VISUAL_OVERRIDES_INSTALLED__) return;\n"
        "  window.__PF_VISUAL_OVERRIDES_INSTALLED__ = true;\n"
        f"  var CSS_TEXT = {css_json};\n"
        f"  var DOM_OPS = {dom_json};\n"
        "  function applyRoleConversion(el, roleTarget) {\n"
        "    if (!el || !el.parentNode) return el;\n"
        "    var tag = (el.tagName || '').toLowerCase();\n"
        "    var origSrc = el.getAttribute('data-pf-origin-src') || '';\n"
        "    var origAlt = el.getAttribute('data-pf-origin-alt') || '';\n"
        "    var origText = el.getAttribute('data-pf-origin-text') || '';\n"
        "    if (!origSrc && tag === 'img' && el.getAttribute('src')) {\n"
        "      origSrc = el.getAttribute('src') || '';\n"
        "      origAlt = el.getAttribute('alt') || '';\n"
        "    }\n"
        "    if (!origText) {\n"
        "      origText = (tag === 'input' ? (el.value || el.placeholder || '') : (el.innerText || el.textContent || '')).trim() || origAlt;\n"
        "    }\n"
        "    var rect = el.getBoundingClientRect();\n"
        "    var keepAttrs = ['id', 'class', 'style', 'data-pf-id', 'data-pf-component', 'aria-label', 'title'];\n"
        "    var nextEl;\n"
        "    if (roleTarget === 'button') {\n"
        "      nextEl = document.createElement('button');\n"
        "      nextEl.type = 'button';\n"
        "    } else if (roleTarget === 'textbox') {\n"
        "      nextEl = document.createElement('input');\n"
        "      nextEl.type = 'text';\n"
        "    } else {\n"
        "      nextEl = document.createElement(origSrc ? 'img' : 'div');\n"
        "    }\n"
        "    for (var k = 0; k < keepAttrs.length; k++) {\n"
        "      var v = el.getAttribute(keepAttrs[k]);\n"
        "      if (v) nextEl.setAttribute(keepAttrs[k], v);\n"
        "    }\n"
        "    if (origSrc) nextEl.setAttribute('data-pf-origin-src', origSrc);\n"
        "    if (origAlt) nextEl.setAttribute('data-pf-origin-alt', origAlt);\n"
        "    if (origText) nextEl.setAttribute('data-pf-origin-text', origText.slice(0, 200));\n"
        "    nextEl.setAttribute('data-pf-role', roleTarget);\n"
        "    if (rect.width > 0 && !nextEl.style.width) nextEl.style.width = Math.round(rect.width) + 'px';\n"
        "    if (rect.height > 0 && !nextEl.style.height) nextEl.style.height = Math.round(rect.height) + 'px';\n"
        "    if (roleTarget === 'button') {\n"
        "      if (origSrc) {\n"
        "        nextEl.style.padding = '0'; nextEl.style.border = 'none'; nextEl.style.background = 'transparent'; nextEl.style.cursor = 'pointer';\n"
        "        var im = document.createElement('img');\n"
        "        im.src = origSrc; im.alt = origAlt;\n"
        "        im.style.cssText = 'width:100%;height:100%;object-fit:contain;display:block;pointer-events:none;';\n"
        "        nextEl.appendChild(im);\n"
        "      } else {\n"
        "        nextEl.textContent = origText || '按钮';\n"
        "      }\n"
        "    } else if (roleTarget === 'textbox') {\n"
        "      nextEl.placeholder = (origText || origAlt || '请输入...').slice(0, 80);\n"
        "    } else {\n"
        "      if (origSrc) {\n"
        "        nextEl.src = origSrc; nextEl.alt = origAlt;\n"
        "      } else {\n"
        "        nextEl.textContent = origText;\n"
        "      }\n"
        "    }\n"
        "    el.parentNode.replaceChild(nextEl, el);\n"
        "    return nextEl;\n"
        "  }\n"
        "  function applyOverrides() {\n"
        "    var styleEl = document.getElementById('pf-visual-overrides');\n"
        "    if (!styleEl) {\n"
        "      styleEl = document.createElement('style');\n"
        "      styleEl.id = 'pf-visual-overrides';\n"
        "      (document.head || document.documentElement).appendChild(styleEl);\n"
        "    }\n"
        "    if (styleEl.textContent !== CSS_TEXT) styleEl.textContent = CSS_TEXT;\n"
        "    for (var i = 0; i < DOM_OPS.length; i++) {\n"
        "      var op = DOM_OPS[i];\n"
        "      var el = document.querySelector(op.selector);\n"
        "      if (!el) continue;\n"
        "      if (op.role_target && el.getAttribute('data-pf-role-applied') !== String(i)) {\n"
        "        el = applyRoleConversion(el, op.role_target);\n"
        "        if (el) el.setAttribute('data-pf-role-applied', String(i));\n"
        "      }\n"
        "      if (op.text !== null && op.text !== undefined && el && el.getAttribute('data-pf-text-applied') !== String(i)) {\n"
        "        if (el.tagName === 'INPUT') el.placeholder = op.text;\n"
        "        else el.textContent = op.text;\n"
        "        el.setAttribute('data-pf-text-applied', String(i));\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "  if (document.readyState === 'loading') {\n"
        "    document.addEventListener('DOMContentLoaded', applyOverrides);\n"
        "  } else {\n"
        "    applyOverrides();\n"
        "  }\n"
        "  if (typeof MutationObserver !== 'undefined') {\n"
        "    var obs = new MutationObserver(function() { applyOverrides(); });\n"
        "    obs.observe(document.documentElement, { childList: true, subtree: true });\n"
        "  }\n"
        "})();\n"
    )


def ensure_visual_overrides_script_tag(index_html: str) -> str:
    """Ensure `src/index.html` loads `./visual_overrides.js` right before </body>."""
    if re.search(r"visual_overrides\.js", index_html, re.IGNORECASE):
        return index_html
    tag = '<script src="./visual_overrides.js"></script>'
    if re.search(r"</body>", index_html, re.IGNORECASE):
        return re.sub(r"</body>", lambda _: f"  {tag}\n</body>", index_html, count=1, flags=re.IGNORECASE)
    return f"{index_html}\n{tag}\n"
