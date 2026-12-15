from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.html_version_store import import_package_to_version, resolve_version_file  # noqa: E402


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_folder(root: Path) -> None:
    (root / "css").mkdir(parents=True)
    (root / "css/a.css").write_text("body{color:red}", encoding="utf-8")
    (root / "index.html").write_text('<link href="css/a.css"><p>hi</p>', encoding="utf-8")


def test_import_copies_bytes_and_preserves_paths(tmp_path: Path) -> None:
    src = tmp_path / "src"
    _make_folder(src)
    dest = tmp_path / "store" / "v1"
    manifest = import_package_to_version(src, "index.html", dest)
    assert manifest["input_kind"] == "folder"
    assert _sha(dest / "index.html") == _sha(src / "index.html")
    assert _sha(dest / "css/a.css") == _sha(src / "css/a.css")


def test_import_leaves_source_unchanged(tmp_path: Path) -> None:
    src = tmp_path / "src"
    _make_folder(src)
    before = _sha(src / "index.html")
    import_package_to_version(src, "index.html", tmp_path / "store" / "v1")
    assert _sha(src / "index.html") == before


def test_import_refuses_existing_version(tmp_path: Path) -> None:
    src = tmp_path / "src"
    _make_folder(src)
    dest = tmp_path / "store" / "v1"
    import_package_to_version(src, "index.html", dest)
    with pytest.raises(FileExistsError):
        import_package_to_version(src, "index.html", dest)


def test_import_rejects_invalid_entry_and_leaves_no_directory(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "other.html").write_text("<p>x</p>", encoding="utf-8")
    dest = tmp_path / "store" / "v1"
    with pytest.raises(ValueError):
        import_package_to_version(src, "index.html", dest)
    assert not dest.exists()


def test_resolve_version_file_serves_inside_only(tmp_path: Path) -> None:
    version = tmp_path / "v1"
    (version / "css").mkdir(parents=True)
    (version / "css/a.css").write_text("x", encoding="utf-8")
    assert resolve_version_file(version, "css/a.css") == (version / "css/a.css").resolve()


@pytest.mark.parametrize("bad", ["../secret", "/etc/passwd", "css/../../secret", "a//b", "./index.html"])
def test_resolve_version_file_rejects_traversal(tmp_path: Path, bad: str) -> None:
    version = tmp_path / "v1"
    version.mkdir()
    (tmp_path / "secret").write_text("s", encoding="utf-8")
    with pytest.raises((PermissionError, FileNotFoundError)):
        resolve_version_file(version, bad)


def test_resolve_version_file_rejects_symlink_escape(tmp_path: Path) -> None:
    version = tmp_path / "v1"
    version.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("s", encoding="utf-8")
    (version / "link.txt").symlink_to(outside)
    with pytest.raises(PermissionError):
        resolve_version_file(version, "link.txt")


def test_resolve_version_file_missing_raises(tmp_path: Path) -> None:
    version = tmp_path / "v1"
    version.mkdir()
    with pytest.raises(FileNotFoundError):
        resolve_version_file(version, "nope.css")


def test_uploaded_files_are_written_with_their_relative_paths(tmp_path: Path) -> None:
    from app.html_version_store import write_uploaded_package

    dest = tmp_path / "store" / "v1"
    manifest = write_uploaded_package(
        [("index.html", b'<link href="css/a.css"><p>hi</p>'), ("css/a.css", b"body{}")],
        "index.html",
        dest,
    )
    assert (dest / "index.html").read_bytes() == b'<link href="css/a.css"><p>hi</p>'
    assert (dest / "css/a.css").read_bytes() == b"body{}"
    assert manifest["repro"]["level"] == "self-contained"


def test_uploaded_traversal_names_are_refused(tmp_path: Path) -> None:
    from app.html_version_store import write_uploaded_package

    dest = tmp_path / "store" / "v1"
    with pytest.raises(ValueError):
        write_uploaded_package([("../evil.html", b"x"), ("index.html", b"<p>x</p>")], "index.html", dest)
    assert not dest.exists()
    assert not (tmp_path / "store" / "evil.html").exists()


def test_uploaded_absolute_names_are_refused(tmp_path: Path) -> None:
    from app.html_version_store import write_uploaded_package

    dest = tmp_path / "store" / "v1"
    with pytest.raises(ValueError):
        write_uploaded_package([("/etc/x", b"x"), ("index.html", b"<p>x</p>")], "index.html", dest)
    assert not dest.exists()
