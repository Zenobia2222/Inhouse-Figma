from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath

MAX_FILES = 2000
MAX_TOTAL_BYTES = 200 * 1024 * 1024

_EXTERNAL_RE = re.compile(r"""(?:src|href|data|action)\s*=\s*["']?\s*((?:https?:)?//[^"'\s>]+)""", re.IGNORECASE)
_CSS_URL_RE = re.compile(r"url\(\s*['\"]?\s*((?:https?:)?//[^'\"\s)]+)", re.IGNORECASE)
_FETCH_RE = re.compile(r"\b(?:fetch|XMLHttpRequest|WebSocket|EventSource)\b|\.open\(\s*['\"](?:GET|POST|PUT|DELETE)")
_HOST_RE = re.compile(r"\b(?:window\.(?:external|chrome|webkit)|AndroidBridge|chrome\.webview)\b")
_LOCAL_REF_RE = re.compile(r"""(?:src|href)\s*=\s*["']([^"'#?]+)["']""", re.IGNORECASE)
_TEXT_EXTS = {".html", ".htm", ".css", ".js", ".mjs", ".json", ".svg", ".txt", ".md"}


@dataclass
class FileEntry:
    path: str
    size: int
    sha256: str


@dataclass
class ReproCheck:
    entry_found: bool
    missing_refs: list[str] = field(default_factory=list)
    external_refs: list[str] = field(default_factory=list)
    fetch_calls: list[str] = field(default_factory=list)
    host_api_refs: list[str] = field(default_factory=list)
    level: str = "unknown"
    notes: list[str] = field(default_factory=list)


@dataclass
class HtmlPackage:
    input_kind: str
    entry: str
    files: list[FileEntry]
    total_bytes: int
    package_sha256: str
    repro: ReproCheck


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_rel(root: Path, path: Path) -> str:
    rel = PurePosixPath(path.relative_to(root).as_posix())
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError(f"非法路径：{rel}")
    return rel.as_posix()


def scan_package(root: Path, entry: str | None = None) -> tuple[list[FileEntry], int]:
    """Return a deterministic file manifest for a directory without following symlinks."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError("输入必须是普通目录")
    files: list[FileEntry] = []
    total = 0
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"不允许符号链接：{_safe_rel(root, path)}")
        if not path.is_file():
            continue
        size = path.stat().st_size
        total += size
        if len(files) >= MAX_FILES or total > MAX_TOTAL_BYTES:
            raise ValueError("资源文件夹超过导入上限")
        data = path.read_bytes()
        files.append(FileEntry(path=_safe_rel(root, path), size=size, sha256=_sha256_bytes(data)))
    if entry is not None and entry not in {f.path for f in files}:
        raise ValueError(f"入口文件不存在：{entry}")
    return files, total


def _package_hash(files: list[FileEntry]) -> str:
    digest = hashlib.sha256()
    for item in files:
        digest.update(f"{item.path}\0{item.sha256}\n".encode("utf-8"))
    return digest.hexdigest()


def check_reproducibility(root: Path, entry_html: str, entry_path: str, files: list[FileEntry]) -> ReproCheck:
    """Static, non-rewriting checks on the entry HTML and the bundled text assets."""
    known = {f.path for f in files}
    base = PurePosixPath(entry_path).parent
    check = ReproCheck(entry_found=entry_path in known)

    def resolve(ref: str) -> str:
        return (base / PurePosixPath(ref)).as_posix() if not ref.startswith("/") else ref.lstrip("/")

    sources = [(entry_path, entry_html)]
    for item in files:
        if PurePosixPath(item.path).suffix.lower() in {".css", ".js", ".mjs"} and item.path != entry_path:
            sources.append((item.path, (root / item.path).read_text(encoding="utf-8", errors="replace")))

    for origin, text in sources:
        for ref in _EXTERNAL_RE.findall(text) + _CSS_URL_RE.findall(text):
            if not ref.startswith("http://www.w3.org/2000/svg"):
                check.external_refs.append(f"{origin}: {ref}")
        if _FETCH_RE.search(text):
            check.fetch_calls.append(origin)
        if _HOST_RE.search(text):
            check.host_api_refs.append(origin)

    for ref in _LOCAL_REF_RE.findall(entry_html):
        if ref.startswith(("data:", "#", "mailto:", "javascript:")) or re.match(r"^[a-z]+:", ref):
            continue
        if resolve(ref) not in known:
            check.missing_refs.append(ref)

    if not check.entry_found:
        check.level = "invalid"
        check.notes.append("入口文件不在输入清单中")
    elif check.missing_refs or check.external_refs:
        check.level = "partial"
    elif check.fetch_calls or check.host_api_refs:
        check.level = "interactive-dependent"
        check.notes.append("存在网络请求或宿主接口调用，离线复现需人工确认")
    else:
        check.level = "self-contained"
    return check


def analyze_package(root: Path, entry: str) -> HtmlPackage:
    files, total = scan_package(root, entry)
    text = (root / entry).read_text(encoding="utf-8", errors="replace")
    repro = check_reproducibility(root, text, entry, files)
    kind = "single-file" if len(files) == 1 else "folder"
    return HtmlPackage(
        input_kind=kind,
        entry=entry,
        files=files,
        total_bytes=total,
        package_sha256=_package_hash(files),
        repro=repro,
    )


def package_to_dict(pkg: HtmlPackage) -> dict:
    return asdict(pkg)
