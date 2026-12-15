from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.html_states import ElementObject, Step, StateGraph, StateSnapshot  # noqa: E402
from app.sfs_skeleton import build_sfs_skeleton  # noqa: E402


def _graph() -> StateGraph:
    g = StateGraph("v1")
    g.add_state(StateSnapshot("s0", "v1", "正常扫描界面", None, screen_signature="view=blank"))
    g.add_state(StateSnapshot("s1", "v1", "规则配置界面", "s0", screen_signature="view=library"))
    g.add_state(StateSnapshot("s2", "v1", "无关界面", None))
    g.lock_element(ElementObject("a", "v1", "s0", "k-save", "保存"))
    g.lock_element(ElementObject("b", "v1", "s1", "k-save", "保存"))
    g.lock_element(ElementObject("c", "v1", "s2", "k-other", "其他"))
    return g


def test_groups_by_screen_and_keeps_same_label_in_each_screen() -> None:
    md = build_sfs_skeleton(_graph(), ["a", "b"])
    assert md.count("## 正常扫描界面") == 1
    assert md.count("## 规则配置界面") == 1
    assert md.index("## 正常扫描界面") < md.index("## 规则配置界面")
    assert md.count("| 保存 |") == 2


def test_screens_without_scoped_elements_are_omitted() -> None:
    md = build_sfs_skeleton(_graph(), ["a"])
    assert "## 正常扫描界面" in md
    assert "## 规则配置界面" not in md
    assert "## 无关界面" not in md


def test_signature_is_shown_when_present() -> None:
    md = build_sfs_skeleton(_graph(), ["b"])
    assert "界面签名：`view=library`" in md


def test_empty_scope_says_nothing_selected() -> None:
    md = build_sfs_skeleton(_graph(), [])
    assert "没有选中的元素" in md


def test_pipe_in_label_is_escaped_to_keep_table_valid() -> None:
    g = StateGraph("v1")
    g.add_state(StateSnapshot("s0", "v1", "界面", None))
    g.lock_element(ElementObject("x", "v1", "s0", "k", "A|B"))
    md = build_sfs_skeleton(g, ["x"])
    assert "A\\|B" in md


def test_screen_with_parent_lists_its_entry_source_and_steps() -> None:
    g = StateGraph("v1")
    g.add_state(StateSnapshot("s0", "v1", "正常扫描界面", None))
    g.add_state(StateSnapshot("s1", "v1", "规则配置界面", "s0", steps=[Step("click", "button#save")]))
    g.lock_element(ElementObject("a", "v1", "s1", "k", "保存"))
    md = build_sfs_skeleton(g, ["a"])
    assert "来源界面：正常扫描界面" in md
    assert "click" in md and "button#save" in md
    assert "待补充" not in md


def test_root_screen_is_marked_as_entry() -> None:
    g = StateGraph("v1")
    g.add_state(StateSnapshot("s0", "v1", "正常扫描界面", None))
    g.lock_element(ElementObject("a", "v1", "s0", "k", "保存"))
    md = build_sfs_skeleton(g, ["a"])
    assert "入口界面" in md
