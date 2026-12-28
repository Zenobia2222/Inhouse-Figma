import json
from unittest.mock import AsyncMock

import httpx
import pytest

from app.interaction_doc import OrganizeRequirements, interaction_prompt, organize_requirements, render_interactions
from app.schemas import SfsRunCreate
from app.sfs_manager import SfsManager


@pytest.fixture
def organization_input():
    return OrganizeRequirements(rules=[
        {"control": "保存", "trigger": "点击", "detail": "打开保存窗口", "outer_html": "data:image/png;base64,abc"},
        {"control": "关闭", "trigger": "悬停", "detail": "关闭"},
    ], instruction="按模块归类")


@pytest.mark.asyncio
@pytest.mark.parametrize("ids", [[2, 1], [1, 2], [1], [1, 1], [1, 3], [1, 2, 1]])
async def test_ai_sections_only_accept_complete_rule_sets(monkeypatch, organization_input, ids):
    groups = [[2], [1]] if ids == [2, 1] else [ids]
    output = json.dumps([{"title": "工具栏", "summary": "保存与关闭操作", "ids": group} for group in groups])
    response = httpx.Response(200, request=httpx.Request("POST", "https://test/v1/chat/completions"),
                              json={"choices": [{"message": {"content": output}}]})
    post = AsyncMock(return_value=response)
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    task = organize_requirements(organization_input, "https://test/v1", "model", "test")
    if ids == [2, 1]:
        assert [section.ids for section in await task] == groups
    elif ids == [1, 2]:
        with pytest.raises(ValueError, match="单独归为一组"):
            await task
    else:
        with pytest.raises(ValueError, match="缺失或重复"):
            await task
    post.assert_awaited_once()
    assert post.await_args.args == ("https://test/v1/chat/completions",)
    msgs = post.await_args.kwargs["json"]["messages"]
    data = json.loads(msgs[-1]["content"])
    assert set(data) == {"rules", "preference"}
    assert data["rules"][0] == {"id": 1, "control": "保存", "trigger": "点击", "detail": "打开保存窗口"}


@pytest.mark.asyncio
async def test_gateway_unavailable_is_not_retried(monkeypatch, organization_input):
    response = httpx.Response(503, request=httpx.Request("POST", "https://test/v1/chat/completions"))
    post = AsyncMock(return_value=response)
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(httpx.HTTPStatusError):
        await organize_requirements(organization_input, "https://test", "model", "test")
    post.assert_awaited_once()


def test_page_export_keeps_all_controls_without_chat(tmp_path):
    targets = [{"pf_id": f"btn-{idx}", "outer_html": f'<button data-pf-logic="点击:打开详情">详情{idx}</button>'} for idx in range(60)]
    request = SfsRunCreate(source="selection", version_num=3, targets=targets)
    assert not request.include_session
    manifest = SfsManager()._write_selection_snapshot(tmp_path, [target.model_dump() for target in request.targets])
    assert manifest["file_count"] == 60
    assert (tmp_path / "selection/target-60.html").read_text() == targets[-1]["outer_html"]


def test_missing_control_cannot_silently_shrink_scope(tmp_path):
    with pytest.raises(ValueError, match="第 2 个控件"):
        SfsManager()._write_selection_snapshot(tmp_path, [{"outer_html": "<button>保存</button>"}, {"pf_id": "missing"}])


def test_groups_by_control_and_deduplicates_within_control(tmp_path):
    prompt = interaction_prompt(tmp_path, "只写部位切换")
    assert "只写部位切换" in prompt
    assert "input/index.html" in prompt
    assert "data-pf-logic" in prompt
    assert "session-summary.json" not in prompt
    assert "SFS-draft.md" not in prompt
    row = dict(module="检查部位", element="head", action="点击按钮", result="显示该部位的协议目录。")
    rows = [row, dict(row, element="neck"), row, dict(row, action="再次点击", result="重置临时选择。")]
    markdown = render_interactions(json.dumps(rows), 3)
    assert markdown.startswith("# 交互需求文档\n\n画布版本 V3 · 2 个控件 · 3 条交互需求")
    head, neck = markdown.split("## 2. neck（检查部位）")
    assert "## 1. head（检查部位）" in head
    for section in (head, neck):
        assert "| 操作与条件 | 交互响应 |" in section
        assert section.count("显示该部位的协议目录。") == 1
    assert "| 再次点击 | 重置临时选择。 |" in head
    assert "再次点击" not in neck


def test_excludes_uncertainty_and_escapes_table_cells():
    row = dict(module="操作", element="保存|提交", action="点击", result="显示保存窗口。")
    rows = [row, dict(row, result="待确认"), dict(row, result="推断：转到其他页面。")]
    markdown = render_interactions(json.dumps(rows), 1)
    assert r"保存\|提交" in markdown
    assert "待确认" not in markdown
    assert "推断" not in markdown


@pytest.mark.parametrize("content", ["[]", "[{}]", "invalid"])
def test_no_empty_or_malformed_document(content):
    with pytest.raises(ValueError):
        render_interactions(content, 2)
