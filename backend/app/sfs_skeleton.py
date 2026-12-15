from __future__ import annotations

from app.html_states import ElementObject, StateGraph


def build_sfs_skeleton(graph: StateGraph, scope_object_ids: list[str]) -> str:
    """Draft a Markdown skeleton grouped by screen (state), not by individual control.

    Only states that contain at least one scoped element appear. Elements are listed under their state
    so the SFS reads as screens with their linked elements, as the requirement asks.
    """
    wanted = set(scope_object_ids)
    scoped: list[ElementObject] = [o for o in graph.objects.values() if o.object_id in wanted]
    by_state: dict[str, list[ElementObject]] = {}
    for obj in scoped:
        by_state.setdefault(obj.state_id, []).append(obj)

    lines = ["# 局部 SFS 草稿", ""]
    if not by_state:
        lines += ["本范围内没有选中的元素。", ""]
        return "\n".join(lines)

    for state_id in _ordered_states(graph, by_state):
        state = graph.states.get(state_id)
        title = state.name if state else state_id
        lines.append(f"## {title}")
        if state and state.screen_signature:
            lines.append(f"界面签名：`{state.screen_signature}`")
        lines.append("")
        lines.append("| 元素 | 状态内标识 |")
        lines.append("|---|---|")
        for obj in sorted(by_state[state_id], key=lambda o: o.label):
            lines.append(f"| {_cell(obj.label)} | `{_cell(obj.state_element_key)}` |")
        lines.append("")
        lines.append(_link_text(graph, state))
        lines.append("")
    return "\n".join(lines)


def _link_text(graph: StateGraph, state) -> str:
    if state is None or state.parent_state_id is None or state.parent_state_id not in graph.states:
        return "入口界面：由上层流程进入，未记录来源。"
    parent = graph.states[state.parent_state_id]
    text = f"来源界面：{parent.name}"
    if state.steps:
        steps = "；".join(f"{_cell(s.action)} `{_cell(s.target_key)}`" for s in state.steps)
        text += f"。触发操作：{steps}"
    return text


def _ordered_states(graph: StateGraph, by_state: dict[str, list[ElementObject]]) -> list[str]:
    return [sid for sid in graph.states if sid in by_state]


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()

