from __future__ import annotations

import shutil
from pathlib import Path, PurePosixPath

from app.html_package import HtmlPackage, analyze_package, package_to_dict


def import_package_to_version(src_root: Path, entry: str, dest_dir: Path) -> dict:
    """Copy a validated HTML input into an immutable version directory and return its manifest.

    The source tree is read-only here. Destination files are copied byte-for-byte; paths are preserved so
    relative references in the HTML keep resolving.
    """
    if dest_dir.exists():
        raise FileExistsError(f"版本目录已存在：{dest_dir.name}")
    pkg: HtmlPackage = analyze_package(src_root, entry)
    if not pkg.repro.entry_found or pkg.repro.level == "invalid":
        raise ValueError("入口 HTML 无效，不能导入")

    dest_dir.mkdir(parents=True)
    try:
        for item in pkg.files:
            src = src_root / item.path
            dst = dest_dir / item.path
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        manifest = package_to_dict(pkg)
        return manifest
    except Exception:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise


def resolve_version_file(version_dir: Path, rel_path: str) -> Path:
    """Resolve a request path inside a version directory, rejecting traversal and absolute paths."""
    rel = PurePosixPath(rel_path)
    if rel.is_absolute() or any(part in {"", ".", ".."} for part in rel.parts):
        raise PermissionError("非法资源路径")
    root = version_dir.resolve()
    target = (root / Path(*rel.parts)).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise PermissionError("资源路径越界")
    if not target.is_file():
        raise FileNotFoundError(rel_path)
    return target


def _safe_upload_name(name: str) -> str:
    if not name or name.startswith("/") or "\\" in name:
        raise ValueError(f"非法的文件路径：{name}")
    parts = PurePosixPath(name).parts
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"非法的文件路径：{name}")
    return PurePosixPath(*parts).as_posix()


def write_uploaded_package(files: list[tuple[str, bytes]], entry: str, dest_dir: Path) -> dict:
    """Store uploaded (relative path, bytes) pairs as a version folder, then run the normal import checks."""
    if dest_dir.exists():
        raise FileExistsError(f"版本目录已存在：{dest_dir.name}")
    names = [_safe_upload_name(name) for name, _ in files]
    if len(set(names)) != len(names):
        raise ValueError("上传文件存在重复路径")
    if entry not in names:
        raise ValueError(f"入口文件不在上传内容中：{entry}")

    staging = dest_dir.parent / f".staging-{dest_dir.name}"
    if staging.exists():
        shutil.rmtree(staging)
    try:
        for rel, data in zip(names, [data for _, data in files]):
            target = staging / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        manifest = import_package_to_version(staging, entry, dest_dir)
        return manifest
    finally:
        shutil.rmtree(staging, ignore_errors=True)
