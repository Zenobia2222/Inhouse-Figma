from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass
class SfsDraft:
    doc_id: str
    version_id: str
    scope_object_ids: list[str]
    title: str
    body_md: str
    decisions: list[dict] = field(default_factory=list)


def _check_id(value: str, label: str) -> str:
    if not _ID_RE.match(value):
        raise ValueError(f"非法的{label}")
    return value


def _digest(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class SfsDraftStore:
    """Persists one editable draft per document and append-only read-only snapshots."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir

    def _doc_dir(self, doc_id: str) -> Path:
        return self.base_dir / _check_id(doc_id, "文档标识")

    def save_draft(self, draft: SfsDraft) -> None:
        _check_id(draft.doc_id, "文档标识")
        path = self._doc_dir(draft.doc_id) / "draft.json"
        atomic_write_text(path, json.dumps(asdict(draft), ensure_ascii=False, indent=2))

    def load_draft(self, doc_id: str) -> SfsDraft:
        path = self._doc_dir(doc_id) / "draft.json"
        if not path.is_file():
            raise FileNotFoundError(doc_id)
        return SfsDraft(**json.loads(path.read_text(encoding="utf-8")))

    def create_snapshot(self, doc_id: str) -> dict:
        """Freeze the current draft as the next snapshot. Snapshots are never overwritten."""
        draft = self.load_draft(doc_id)
        payload = asdict(draft)
        snap_dir = self._doc_dir(doc_id) / "snapshots"
        existing = sorted(snap_dir.glob("*.json")) if snap_dir.exists() else []
        number = len(existing) + 1
        record = {"number": number, "sha256": _digest(payload), "draft": payload}
        path = snap_dir / f"{number:04d}.json"
        if path.exists():
            raise FileExistsError(path.name)
        atomic_write_text(path, json.dumps(record, ensure_ascii=False, indent=2))
        return {"number": number, "sha256": record["sha256"]}

    def list_snapshots(self, doc_id: str) -> list[dict]:
        snap_dir = self._doc_dir(doc_id) / "snapshots"
        if not snap_dir.exists():
            return []
        out = []
        for path in sorted(snap_dir.glob("*.json")):
            rec = json.loads(path.read_text(encoding="utf-8"))
            out.append({"number": rec["number"], "sha256": rec["sha256"]})
        return out

    def load_snapshot(self, doc_id: str, number: int) -> dict:
        path = self._doc_dir(doc_id) / "snapshots" / f"{number:04d}.json"
        if not path.is_file():
            raise FileNotFoundError(f"快照 {number} 不存在")
        rec = json.loads(path.read_text(encoding="utf-8"))
        if _digest(rec["draft"]) != rec["sha256"]:
            raise ValueError("快照内容与校验和不一致，已拒绝读取")
        return rec
