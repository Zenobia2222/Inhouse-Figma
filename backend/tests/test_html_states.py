from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.html_states import ElementObject, StateGraph, StateGraphError, StateSnapshot  # noqa: E402


def _graph() -> StateGraph:
    g = StateGraph("v1")
    g.add_state(StateSnapshot("s0", "v1", "初始", None))
    g.add_state(StateSnapshot("s1", "v1", "规则配置", "s0"))
    return g


def _save_button(object_id: str, state_id: str) -> ElementObject:
    # Same text, class and data-action in both states: must still be two objects.
    return ElementObject(
        object_id=object_id,
        version_id="v1",
        state_id=state_id,
        state_element_key="button#save",
        label="保存",
        semantic={"class": "btn", "data-action": "save"},
    )


def test_identical_buttons_in_different_states_are_distinct_objects() -> None:
    g = _graph()
    a = g.lock_element(_save_button("obj-a", "s0"))
    b = g.lock_element(_save_button("obj-b", "s1"))
    assert a.object_id != b.object_id
    assert len(g.objects) == 2


def test_relocking_same_state_element_returns_existing_object() -> None:
    g = _graph()
    first = g.lock_element(_save_button("obj-a", "s0"))
    again = g.lock_element(_save_button("obj-a-dup", "s0"))
    assert again is first
    assert len(g.objects) == 1


def test_cross_state_link_is_explicit_and_keeps_both_objects() -> None:
    g = _graph()
    a = g.lock_element(_save_button("obj-a", "s0"))
    b = g.lock_element(_save_button("obj-b", "s1"))
    g.relate(a.object_id, b.object_id, "navigates_to", "保存后进入规则配置")
    assert len(g.objects) == 2
    assert g.relations[0].kind == "navigates_to"


def test_same_business_entity_across_states_is_allowed_but_not_merged() -> None:
    g = _graph()
    a = g.lock_element(_save_button("obj-a", "s0"))
    b = g.lock_element(_save_button("obj-b", "s1"))
    g.relate(a.object_id, b.object_id, "same_business_entity")
    assert len(g.objects) == 2


def test_same_business_entity_inside_one_state_is_rejected() -> None:
    g = _graph()
    a = g.lock_element(ElementObject("o1", "v1", "s0", "k1", "A"))
    b = g.lock_element(ElementObject("o2", "v1", "s0", "k2", "B"))
    with pytest.raises(StateGraphError):
        g.relate(a.object_id, b.object_id, "same_business_entity")


def test_unknown_relation_kind_is_rejected() -> None:
    g = _graph()
    a = g.lock_element(_save_button("obj-a", "s0"))
    b = g.lock_element(_save_button("obj-b", "s1"))
    with pytest.raises(StateGraphError):
        g.relate(a.object_id, b.object_id, "merged_into")


def test_cannot_lock_element_into_unknown_state() -> None:
    g = _graph()
    with pytest.raises(StateGraphError):
        g.lock_element(_save_button("obj-x", "missing"))


def test_cannot_add_state_with_missing_parent() -> None:
    g = StateGraph("v1")
    with pytest.raises(StateGraphError):
        g.add_state(StateSnapshot("s9", "v1", "孤立", "nope"))


def test_cross_version_state_and_element_are_rejected() -> None:
    g = _graph()
    with pytest.raises(StateGraphError):
        g.add_state(StateSnapshot("sx", "v2", "外版本", None))
    with pytest.raises(StateGraphError):
        g.lock_element(ElementObject("ox", "v2", "s0", "k", "x"))


def test_self_relation_is_rejected() -> None:
    g = _graph()
    a = g.lock_element(_save_button("obj-a", "s0"))
    with pytest.raises(StateGraphError):
        g.relate(a.object_id, a.object_id, "triggers")


def test_to_dict_round_trips_counts() -> None:
    g = _graph()
    g.lock_element(_save_button("obj-a", "s0"))
    data = g.to_dict()
    assert len(data["states"]) == 2
    assert len(data["objects"]) == 1
    assert data["relations"] == []


def test_round_trip_restores_states_objects_and_relations() -> None:
    g = _graph()
    a = g.lock_element(_save_button("obj-a", "s0"))
    b = g.lock_element(_save_button("obj-b", "s1"))
    g.relate(a.object_id, b.object_id, "navigates_to", "保存后进入规则配置")
    restored = StateGraph.from_dict(g.to_dict())
    assert restored.to_dict() == g.to_dict()
    assert len(restored.objects) == 2
    assert restored.relations[0].kind == "navigates_to"


def test_restore_refuses_duplicate_element_in_same_state() -> None:
    g = _graph()
    g.lock_element(_save_button("obj-a", "s0"))
    data = g.to_dict()
    data["objects"].append({**data["objects"][0], "object_id": "obj-dup"})
    with pytest.raises(StateGraphError):
        StateGraph.from_dict(data)


def test_same_name_state_is_reused_not_duplicated() -> None:
    g = _graph()
    first = g.add_state(StateSnapshot("s9", "v1", "规则配置", None))
    again = g.add_state(StateSnapshot("s10", "v1", "规则配置", None))
    assert again is first
    assert [s.name for s in g.states.values()].count("规则配置") == 1
    assert "s10" not in g.states


def test_restore_refuses_persisted_duplicate_state_names() -> None:
    g = _graph()
    data = g.to_dict()
    data["states"].append({**data["states"][0], "state_id": "dup"})
    with pytest.raises(StateGraphError):
        StateGraph.from_dict(data)


def test_screen_signature_round_trips_and_defaults_to_none() -> None:
    g = StateGraph("v1")
    g.add_state(StateSnapshot("s0", "v1", "初始", None))
    g.add_state(StateSnapshot("s1", "v1", "自动记录 · history=1", "s0", screen_signature="view=blank|history=1"))
    restored = StateGraph.from_dict(g.to_dict())
    assert restored.states["s1"].screen_signature == "view=blank|history=1"
    assert restored.states["s0"].screen_signature is None


def test_legacy_state_without_signature_still_loads() -> None:
    g = StateGraph("v1")
    g.add_state(StateSnapshot("s0", "v1", "初始", None))
    data = g.to_dict()
    for raw in data["states"]:
        raw.pop("screen_signature", None)
    restored = StateGraph.from_dict(data)
    assert restored.states["s0"].screen_signature is None


def test_reuse_fills_missing_signature_without_changing_identity() -> None:
    g = StateGraph("v1")
    first = g.add_state(StateSnapshot("s1", "v1", "自动记录 · history=0", None))
    assert first.screen_signature is None
    again = g.add_state(StateSnapshot("s2", "v1", "自动记录 · history=0", None, screen_signature="view=blank|history=0"))
    assert again.state_id == "s1"
    assert again.screen_signature == "view=blank|history=0"
    assert "s2" not in g.states
