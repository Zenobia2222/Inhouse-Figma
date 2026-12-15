from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.html_package import analyze_package  # noqa: E402

V6 = Path(__file__).resolve().parents[2] / "DOC_resources" / "磁共振自动方案加载_v6.html"


def _write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def test_single_file_v6_is_self_contained(tmp_path: Path) -> None:
    if not V6.exists():
        pytest.skip("v6 sample not present")
    (tmp_path / "index.html").write_bytes(V6.read_bytes())
    pkg = analyze_package(tmp_path, "index.html")
    assert pkg.input_kind == "single-file"
    assert pkg.repro.entry_found
    assert pkg.repro.level == "self-contained"
    assert pkg.repro.missing_refs == []
    assert pkg.repro.external_refs == []


def test_folder_with_assets_is_folder_kind(tmp_path: Path) -> None:
    _write(tmp_path, "index.html", '<link href="css/a.css"><img src="img/x.png">')
    _write(tmp_path, "css/a.css", "body{}")
    (tmp_path / "img").mkdir()
    (tmp_path / "img/x.png").write_bytes(b"\x89PNG")
    pkg = analyze_package(tmp_path, "index.html")
    assert pkg.input_kind == "folder"
    assert pkg.repro.level == "self-contained"


def test_missing_relative_asset_is_partial(tmp_path: Path) -> None:
    _write(tmp_path, "index.html", '<img src="img/missing.png">')
    pkg = analyze_package(tmp_path, "index.html")
    assert pkg.repro.level == "partial"
    assert pkg.repro.missing_refs == ["img/missing.png"]


def test_external_cdn_script_is_partial(tmp_path: Path) -> None:
    _write(tmp_path, "index.html", '<script src="https://cdn.example.com/lib.js"></script>')
    pkg = analyze_package(tmp_path, "index.html")
    assert pkg.repro.level == "partial"
    assert pkg.repro.external_refs


def test_external_css_url_in_asset_is_reported(tmp_path: Path) -> None:
    _write(tmp_path, "index.html", '<link rel="stylesheet" href="s.css">')
    _write(tmp_path, "s.css", "@font-face{src:url(https://fonts.example.com/a.woff)}")
    pkg = analyze_package(tmp_path, "index.html")
    assert pkg.repro.external_refs
    assert any("s.css" in ref for ref in pkg.repro.external_refs)


def test_fetch_is_interactive_dependent(tmp_path: Path) -> None:
    _write(tmp_path, "index.html", '<script>fetch("/api/rules")</script>')
    pkg = analyze_package(tmp_path, "index.html")
    assert pkg.repro.level == "interactive-dependent"
    assert pkg.repro.fetch_calls == ["index.html"]


def test_missing_entry_is_invalid(tmp_path: Path) -> None:
    _write(tmp_path, "other.html", "<p>x</p>")
    with pytest.raises(ValueError):
        analyze_package(tmp_path, "index.html")


def test_symlink_is_rejected(tmp_path: Path) -> None:
    _write(tmp_path, "index.html", "<p>x</p>")
    outside = tmp_path.parent / (tmp_path.name + "_secret.txt")
    outside.write_text("secret", encoding="utf-8")
    (tmp_path / "link.txt").symlink_to(outside)
    try:
        with pytest.raises(ValueError, match="符号链接"):
            analyze_package(tmp_path, "index.html")
    finally:
        outside.unlink(missing_ok=True)


def test_analysis_does_not_modify_inputs(tmp_path: Path) -> None:
    _write(tmp_path, "index.html", '<img src="a.png"><script src="https://x.example/y.js"></script>')
    before = hashlib.sha256((tmp_path / "index.html").read_bytes()).hexdigest()
    analyze_package(tmp_path, "index.html")
    after = hashlib.sha256((tmp_path / "index.html").read_bytes()).hexdigest()
    assert before == after


def test_package_hash_changes_with_content(tmp_path: Path) -> None:
    _write(tmp_path, "index.html", "<p>a</p>")
    first = analyze_package(tmp_path, "index.html").package_sha256
    _write(tmp_path, "index.html", "<p>b</p>")
    second = analyze_package(tmp_path, "index.html").package_sha256
    assert first != second
