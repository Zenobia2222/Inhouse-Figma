from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Literal

RelationKind = Literal["triggers", "navigates_to", "saves_to", "same_business_entity"]
RELATION_KINDS: tuple[str, ...] = ("triggers", "navigates_to", "saves_to", "same_business_entity")


@dataclass(frozen=True)
class Step:
    """One user action that moved the page from its parent state to this state."""

    action: str
    target_key: str


@dataclass
class StateSnapshot:
    state_id: str
    version_id: str
    name: str
    parent_state_id: str | None
    steps: list[Step] = field(default_factory=list)
    screenshot_ref: str | None = None
    screen_signature: str | None = None


@dataclass
class ElementObject:
    """A locked element. Identity is (version, state, key); it is never merged across states."""

    object_id: str
    version_id: str
    state_id: str
    state_element_key: str
    label: str
    semantic: dict[str, str] = field(default_factory=dict)
    bbox: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class ObjectRelation:
    """An explicit business link between two element objects. It does not merge them."""

    from_object_id: str
    to_object_id: str
    kind: str
    note: str = ""


class StateGraphError(ValueError):
    pass


class StateGraph:
    def __init__(self, version_id: str) -> None:
        self.version_id = version_id
        self.states: dict[str, StateSnapshot] = {}
        self.objects: dict[str, ElementObject] = {}
        self.relations: list[ObjectRelation] = []

    def add_state(self, state: StateSnapshot) -> StateSnapshot:
        if state.version_id != self.version_id:
            raise StateGraphError("状态不属于当前版本")
        for existing in self.states.values():
            if existing.name == state.name:
                if existing.screen_signature is None and state.screen_signature is not None:
                    existing.screen_signature = state.screen_signature
                return existing
        if state.state_id in self.states:
            raise StateGraphError(f"状态已存在：{state.state_id}")
        if state.parent_state_id is not None and state.parent_state_id not in self.states:
            raise StateGraphError("父状态不存在")
        self.states[state.state_id] = state
        return state

    def lock_element(self, obj: ElementObject) -> ElementObject:
        if obj.version_id != self.version_id:
            raise StateGraphError("元素不属于当前版本")
        if obj.state_id not in self.states:
            raise StateGraphError("元素所在状态不存在")
        for existing in self.objects.values():
            if (existing.state_id, existing.state_element_key) == (obj.state_id, obj.state_element_key):
                return existing
        if obj.object_id in self.objects:
            raise StateGraphError(f"元素标识重复：{obj.object_id}")
        self.objects[obj.object_id] = obj
        return obj

    def relate(self, from_id: str, to_id: str, kind: str, note: str = "") -> ObjectRelation:
        if from_id == to_id:
            raise StateGraphError("不能将元素与自身关联")
        if from_id not in self.objects or to_id not in self.objects:
            raise StateGraphError("关联的元素不存在")
        if kind not in RELATION_KINDS:
            raise StateGraphError(f"未知关联类型：{kind}")
        if kind == "same_business_entity" and self.objects[from_id].state_id == self.objects[to_id].state_id:
            raise StateGraphError("同一状态内的两个元素不能声明为同一业务实体")
        rel = ObjectRelation(from_id, to_id, kind, note)
        if rel in self.relations:
            return rel
        self.relations.append(rel)
        return rel

    def objects_in_state(self, state_id: str) -> list[ElementObject]:
        return [o for o in self.objects.values() if o.state_id == state_id]

    def to_dict(self) -> dict:
        return {
            "version_id": self.version_id,
            "states": [asdict(s) for s in self.states.values()],
            "objects": [asdict(o) for o in self.objects.values()],
            "relations": [asdict(r) for r in self.relations],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "StateGraph":
        graph = cls(data["version_id"])
        names: set[str] = set()
        for raw in data["states"]:
            if raw["name"] in names:
                raise StateGraphError(f"持久化数据中存在重复状态名：{raw['name']}")
            names.add(raw["name"])
            steps = [Step(**s) for s in raw.get("steps", [])]
            parent = raw.get("parent_state_id")
            if parent is not None and parent not in {s["state_id"] for s in data["states"]}:
                raise StateGraphError("持久化数据中父状态不存在")
            graph.states[raw["state_id"]] = StateSnapshot(**{**raw, "steps": steps})
        seen_keys: set[tuple[str, str]] = set()
        for raw in data["objects"]:
            key = (raw["state_id"], raw["state_element_key"])
            if key in seen_keys:
                raise StateGraphError(f"持久化数据中同一状态存在重复元素：{key[0]}/{key[1]}")
            seen_keys.add(key)
            graph.lock_element(ElementObject(**{**raw, "bbox": tuple(raw["bbox"]) if raw.get("bbox") else None}))
        for raw in data["relations"]:
            graph.relate(raw["from_object_id"], raw["to_object_id"], raw["kind"], raw.get("note", ""))
        return graph
