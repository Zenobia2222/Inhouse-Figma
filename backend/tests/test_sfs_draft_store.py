from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.sfs_draft_store import SfsDraft, SfsDraftStore  # noqa: E402


def _draft(body: str = "## 规则配置界面\n- 保存规则") -> SfsDraft:
    return SfsDraft(
        doc_id="doc1",
        version_id="v1",
        scope_object_ids=["obj-a", "obj-b"],
        title="规则配置界面 SFS",
        body_md=body,
        decisions=[{"question": "保存按钮是否纳入范围", "answer": "是"}],
    )


def test_draft_round_trip(tmp_path: Path) -> None:
    store = SfsDraftStore(tmp_path)
    store.save_draft(_draft())
    loaded = store.load_draft("doc1")
    assert loaded.body_md.startswith("## 规则配置界面")
    assert loaded.decisions[0]["answer"] == "是"


def test_draft_edit_does_not_change_existing_snapshot(tmp_path: Path) -> None:
    store = SfsDraftStore(tmp_path)
    store.save_draft(_draft("first"))
    snap = store.create_snapshot("doc1")
    store.save_draft(_draft("second"))
    frozen = store.load_snapshot("doc1", snap["number"])
    assert frozen["draft"]["body_md"] == "first"


def test_snapshots_are_numbered_and_append_only(tmp_path: Path) -> None:
    store = SfsDraftStore(tmp_path)
    store.save_draft(_draft("a"))
    first = store.create_snapshot("doc1")
    store.save_draft(_draft("b"))
    second = store.create_snapshot("doc1")
    assert (first["number"], second["number"]) == (1, 2)
    assert [s["number"] for s in store.list_snapshots("doc1")] == [1, 2]


def test_tampered_snapshot_is_refused(tmp_path: Path) -> None:
    store = SfsDraftStore(tmp_path)
    store.save_draft(_draft("original"))
    snap = store.create_snapshot("doc1")
    path = tmp_path / "doc1" / "snapshots" / f"{snap['number']:04d}.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["draft"]["body_md"] = "edited"
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="校验和"):
        store.load_snapshot("doc1", snap["number"])


def test_missing_snapshot_raises(tmp_path: Path) -> None:
    store = SfsDraftStore(tmp_path)
    store.save_draft(_draft())
    with pytest.raises(FileNotFoundError):
        store.load_snapshot("doc1", 9)


def test_reopen_after_restart_restores_draft_and_snapshots(tmp_path: Path) -> None:
    SfsDraftStore(tmp_path).save_draft(_draft("persisted"))
    SfsDraftStore(tmp_path).create_snapshot("doc1")
    reopened = SfsDraftStore(tmp_path)
    assert reopened.load_draft("doc1").body_md == "persisted"
    assert len(reopened.list_snapshots("doc1")) == 1


@pytest.mark.parametrize("bad", ["../etc", "a/b", "", "x" * 65, "doc 1"])
def test_rejects_unsafe_document_ids(tmp_path: Path, bad: str) -> None:
    store = SfsDraftStore(tmp_path)
    with pytest.raises(ValueError):
        store.save_draft(SfsDraft(doc_id=bad, version_id="v1", scope_object_ids=[], title="t", body_md="b"))


def test_load_missing_draft_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        SfsDraftStore(tmp_path).load_draft("nope")
