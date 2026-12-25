"""Prepare static source pages without reserializing their markup or declarations."""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


def _delimiters(text: str, delimiters: str):
    """Yield structural punctuation outside comments, strings and function arguments."""
    i = depth = 0
    quote = ""
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if quote:
            if ch == quote:
                quote = ""
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                return
            i = end + 2
            continue
        elif ch in "\"'":
            quote = ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif not depth and ch in delimiters:
            yield i, ch
        i += 1


_TRIVIA = re.compile(r"(?:\s+|/\*.*?\*/)*", re.S)
_ROOT = re.compile(r"(?:html|body|:root)(?![\w-])", re.I)
_GROUP = re.compile(r"@(?:media|supports|container|layer)(?![\w-])", re.I)


def _selector(text: str, scope: str) -> str:
    start = _TRIVIA.match(text).end()
    leading, selector = text[:start], text[start:]
    if not selector or re.match(re.escape(scope) + r"(?![\w-])", selector):
        return text
    root = _ROOT.match(selector)
    if root:
        # html:root, html body and html > body share one section in the host.
        rest = selector[root.end():]
        rest = re.sub(r"^:root(?![\w-])", "", rest, flags=re.I)
        if root[0].lower() != "body":
            for i, _ in _delimiters(rest, " \t\r\n\f>+~"):
                body = re.match(r"(?:\s*>\s*|\s+)body(?![\w-])", rest[i:], re.I)
                if body:
                    rest = rest[:i] + rest[i + body.end():]
                break
        return leading + scope + rest
    if selector.rstrip() == "*":
        return leading + scope + ", " + scope + " " + selector
    return leading + scope + " " + selector


def _selectors(header: str, scope: str) -> str:
    parts = []
    start = 0
    for i, _ in _delimiters(header, ","):
        parts.append(_selector(header[start:i], scope))
        start = i + 1
    parts.append(_selector(header[start:], scope))
    return ",".join(parts)


def scope_css_to_class(css_text: str, scope_class: str) -> str:
    scope = "." + scope_class
    fallback = f"{scope} {{ position: relative; width: 100%; height: 100%; overflow: hidden; }}\n"
    # Copy declaration blocks and opaque at-rules as slices, including nested braces.
    parts = []
    start = opaque_depth = preamble = 0
    in_preamble = True
    for i, ch in _delimiters(css_text, "{};"):
        if opaque_depth:
            if ch == "{":
                opaque_depth += 1
            elif ch == "}":
                opaque_depth -= 1
                if not opaque_depth:
                    parts.append(css_text[start:i + 1])
                    start = i + 1
            continue
        if ch == "{":
            in_preamble = False
            header = css_text[start:i]
            rule = header[_TRIVIA.match(header).end():]
            if not rule.startswith("@"):
                header = _selectors(header, scope)
            parts.extend((header, "{"))
            opaque_depth = 0 if _GROUP.match(rule) else 1
        else:
            if in_preamble:
                preamble = i + 1
            parts.append(css_text[start:i + 1])
        start = i + 1
    parts.append(css_text[start:])
    # Imports and charset must precede qualified rules.
    output = "".join(parts)
    return output[:preamble] + fallback + output[preamble:]


def _local_css(directory: Path, href: str) -> str:
    try:
        url = urlsplit(href)
        path = Path(unquote(url.path))
        if url.scheme or url.netloc or path.anchor or path.suffix.lower() != ".css":
            return ""
        target = (directory / path).resolve()
        if target.is_relative_to(directory) and target.is_file():
            return target.read_text(encoding="utf-8-sig")
    except (ValueError, OSError, RuntimeError):
        pass
    return ""


class _SourceParser(HTMLParser):
    """Use parser offsets to keep original quoting, entities, SVG and whitespace."""

    def __init__(self, source: str, directory: Path):
        super().__init__(convert_charrefs=False)
        self.source = source
        self.directory = directory
        self.lines = [0] + [m.end() for m in re.finditer("\n", source)]
        self.css = []
        self.body_start = 0
        self.body_end = len(source)
        self.removed = []
        self.skip = ""
        self.depth = 0
        self.start = 0
        self.content = 0

    def source_offset(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag == self.skip:
                self.depth += 1
            return
        attr = dict(attrs)
        start = self.source_offset()
        content = start + len(self.get_starttag_text())
        if tag == "body":
            self.body_start = content
        elif tag == "link" and "stylesheet" in (attr.get("rel") or "").lower().split():
            css = _local_css(self.directory, attr.get("href") or "")
            if css:
                self.css.append(css)
                self.removed.append((start, content))
        elif tag in ("script", "style") or (attr.get("id") or "").startswith("__pf_ve_"):
            if tag in {"area", "base", "br", "col", "embed", "hr", "img", "input",
                       "link", "meta", "param", "source", "track", "wbr"}:
                self.removed.append((start, content))
                return
            self.skip, self.depth = tag, 1
            self.start, self.content = start, content

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self.skip == tag:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.skip:
            if tag != self.skip:
                return
            self.depth -= 1
            if self.depth:
                return
            if tag == "style":
                self.css.append(self.source[self.content:self.source_offset()])
            self.removed.append((self.start, self.source.index(">", self.source_offset()) + 1))
            self.skip = ""
        elif tag == "body":
            self.body_end = self.source_offset()

    def body(self):
        start = self.body_start
        pieces = []
        for left, right in self.removed:
            if start <= left < self.body_end:
                pieces.append(self.source[start:left])
                start = right
        pieces.append(self.source[start:self.body_end])
        return "".join(pieces)


def extract_source_page_assets(source_dir: Path, slug: str) -> tuple[str, str]:
    source = (source_dir / "index.html").read_bytes().decode("utf-8-sig")
    parser = _SourceParser(source, source_dir.resolve())
    parser.feed(source)
    parser.close()
    return scope_css_to_class("\n".join(parser.css), f"pf-page-{slug}"), parser.body()


def build_source_template_js(slug: str, body_html: str) -> str:
    key = json.dumps(slug, ensure_ascii=False)
    value = json.dumps(body_html, ensure_ascii=False)
    script = (
        "window.PF_SOURCE_PAGES = window.PF_SOURCE_PAGES || {};\n"
        f"window.PF_SOURCE_PAGES[{key}] = {value};\n"
    )
    return re.sub(r"</(?=script\b)", r"<\\/", script, flags=re.I)
