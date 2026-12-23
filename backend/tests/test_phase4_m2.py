"""Phase 4 Milestone 2 tests — Dual-Track Multi-Screen Harness (aligned with 0722e2f two-layer prompt split):
1. Single screen, legacy modular workspace and Flow routing
2. Single-Page Mode zero regression (no multi-screen boilerplate injected)
3. Multi-reference designs (even with 0 selected elements) + SVG reference-only redline in frozen `_GEN_SECURITY_CONTRACT`
4. Custom `extra_prompt` NEVER overrides `_GEN_SECURITY_CONTRACT` (SVG redline) or `_MULTI_SCREEN_RUNTIME_PROTOCOL`
5. Single-page revisions, legacy modular click-anchor edits and `【基线回退提示】`
6. End-to-end `run_manager` integration verifying `ctx.generation_mode`, `ctx.has_modular_src`, and revert note propagation
"""
from __future__ import annotations

import asyncio
import io
import os
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
import pytest_asyncio
from PIL import Image

TEST_ROOT = Path(__file__).resolve().parent / ".pytest_runtime"
os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{(TEST_ROOT / 'test.db').as_posix()}")
os.environ.setdefault("STORAGE_WORK_DIR", str((TEST_ROOT / "work").resolve()))
os.environ.setdefault("STORAGE_NAS_DIR", str((TEST_ROOT / "nas").resolve()))
os.environ.setdefault("CC_HOME_ROOT", str((TEST_ROOT / "cc_home").resolve()))
os.environ.setdefault("AUTH_LDAP_ENABLED", "false")
os.environ.setdefault("LDAP_MODE", "mock")
os.environ.setdefault("REQUIRE_BYOK", "true")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.crypto import encrypt_api_key, mask_api_key
from app.database import async_session_factory, engine, init_db
from app.main import app
from app.models import UserSetting
from app.harness import HarnessSettings
from app.run_manager import determine_generation_mode
from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback
from app.runners.cc_cli import _GEN_SECURITY_CONTRACT, _build_cc_prompt
from app.seed_elements import seed_preset_elements


@pytest_asyncio.fixture(scope="module", autouse=True)
async def setup_m2_env():
    TEST_ROOT.mkdir(parents=True, exist_ok=True)
    await init_db()
    async with async_session_factory() as db:
        await seed_preset_elements(db)
        if not await db.get(UserSetting, "zhangsan"):
            dummy_key = "sk-ant-test-zhangsan-123456"
            db.add(
                UserSetting(
                    user_ldap="zhangsan",
                    api_key_encrypted=encrypt_api_key(dummy_key),
                    api_key_masked=mask_api_key(dummy_key),
                )
            )
            await db.commit()
    yield
    await engine.dispose()


def _make_ctx(**overrides) -> AgentRunContext:
    defaults = dict(
        run_id="run_m2_unit",
        project_id="prj_m2_unit",
        user_ldap="zhangsan",
        project_dir=TEST_ROOT / "work" / "dummy",
        prompt="搭建 MRI 自动方案工作站主界面",
        session_id=None,
        baseline_version=0,
        pending_revert_note=None,
        elements_manifest={},
    )
    defaults.update(overrides)
    return AgentRunContext(**defaults)


def _make_png_bytes(width: int = 320, height: int = 200, color=(40, 90, 160, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def test_m2_dual_track_routing_rules():
    assert determine_generation_mode("screen", False) == "single_page"
    assert determine_generation_mode("screen", True) == "multi_screen"
    assert determine_generation_mode("flow", False) == "multi_screen"
    assert determine_generation_mode("flow", True) == "multi_screen"


def test_m2_single_page_mode_zero_regression_and_frozen_svg_contract():
    assert "SVG 仅引用红线" in _GEN_SECURITY_CONTRACT

    ctx = _make_ctx(generation_mode="single_page", baseline_version=1, has_modular_src=False)
    prompt = _build_cc_prompt(ctx)

    assert "Phase 4 Multi-Screen Mode" not in prompt
    assert "overlayStack" not in prompt
    assert "views/<slug>.js" not in prompt
    assert "当前工作区中的 `index.html` 已经是自包含的单文件原型" in prompt
    assert "SVG 仅引用红线" in prompt


def test_m2_multi_refs_without_elements_and_custom_extra_prompt_preserves_contracts():
    # Case A: reference_images provided with ZERO elements must still be rendered,
    # AND custom extra_prompt must NOT wipe out _GEN_SECURITY_CONTRACT or _MULTI_SCREEN_RUNTIME_PROTOCOL!
    ctx_custom = _make_ctx(
        generation_mode="multi_screen",
        extra_prompt="用户自定义极简规则：保持医疗浅蓝灰风格。",
        elements_manifest={
            "reference_image_path": ".context/elements/reference_design.png",
            "reference_images": [
                {
                    "name": "PR界面（自动小屏）",
                    "path": ".context/elements/reference_design.png",
                    "orig_width": 3840,
                    "orig_height": 2400,
                    "ai_width": 1920,
                    "ai_height": 1200,
                },
                {
                    "name": "规则创建_编辑窗口",
                    "path": ".context/elements/ref_02.png",
                    "orig_width": 3840,
                    "orig_height": 2400,
                    "ai_width": 1920,
                    "ai_height": 1200,
                },
            ],
            "elements": [],
        },
    )
    p = _build_cc_prompt(ctx_custom)
    assert "用户自定义极简规则：保持医疗浅蓝灰风格。" in p
    assert "SVG 仅引用红线" in p
    assert "Phase 4 Multi-Screen Mode" in p
    assert "overlayStack" in p
    assert "PR界面（自动小屏）" in p
    assert "规则创建_编辑窗口" in p
    assert ".context/elements/ref_02.png" in p
    assert "3840×2400px" in p
    assert "1920×1200px" in p

    # Case B: SVG + PNG assets with effect_desc -> exact .svg path + effect_desc preserved
    ctx_svg = _make_ctx(
        generation_mode="single_page",
        elements_manifest={
            "elements": [
                {
                    "name": "联影Logo（矢量SVG）",
                    "category": "MRI自动方案",
                    "source": "shared",
                    "description": "顶栏矢量品牌 Logo",
                    "image_hash": "a" * 64,
                    "file_ext": "svg",
                    "local_image_path": f".context/elements/{'a' * 64}.svg",
                    "export_asset_path": f"./assets/{'a' * 64}.svg",
                },
                {
                    "name": "人体部位蓝光高亮层",
                    "category": "MRI自动方案",
                    "source": "shared",
                    "description": "径向蓝光",
                    "effect_desc": "必须设置 mix-blend-mode: screen",
                    "image_hash": "b" * 64,
                    "file_ext": "png",
                    "local_image_path": f".context/elements/{'b' * 64}.png",
                    "export_asset_path": f"./assets/{'b' * 64}.png",
                },
            ]
        },
    )
    prompt_svg = _build_cc_prompt(ctx_svg)
    assert f'<img src="./assets/{"a" * 64}.svg">' in prompt_svg
    assert f'<img src="./assets/{"a" * 64}.png">' not in prompt_svg
    assert "绝对禁止将预置 `.svg` 的 XML / `<path>` 源码拷贝粘贴进 HTML 或 JS 中" in prompt_svg
    assert "mix-blend-mode: screen" in prompt_svg


def test_m2_single_page_revision_and_legacy_modular_edit():
    ctx_upgrade = _make_ctx(
        generation_mode="single_page",
        baseline_version=1,
        has_modular_src=False,
        elements_manifest={"reference_images": [{"name": "规则库（文件夹层）", "path": ".context/elements/reference_design.png"}]},
    )
    p_up = _build_cc_prompt(ctx_upgrade)
    assert "Phase 4 Multi-Screen Mode" not in p_up
    assert "基于已有版本增量迭代" in p_up

    # 2. Modular V2 -> V3 with canvas-selected anchor + new modal design + revert note
    ctx_inc = _make_ctx(
        generation_mode="multi_screen",
        baseline_version=2,
        has_modular_src=True,
        pending_revert_note="用户已将工作区代码回退至 V2，之前更新版本中的修改已撤销，请以当前磁盘中的最新代码作为唯一事实基准继续执行本次修改。",
        elements_manifest={"reference_images": [{"name": "规则创建_编辑窗口", "path": ".context/elements/reference_design.png"}]},
        target_components=[
            {"pf_id": "pf_42", "component_name": "topbar_quick_save_btn", "tag": "button", "text_preview": "快捷保存"}
        ],
    )
    p_inc = _build_cc_prompt(ctx_inc)
    assert "【基线回退提示】" in p_inc
    assert "已将工作区代码回退至 V2" in p_inc
    assert "多屏模块化增量迭代" in p_inc
    assert "严禁重写或破坏未涉及的其他 `views/*.js` / `modals/*.js` 文件" in p_inc
    assert "topbar_quick_save_btn" in p_inc
    assert "仅新建/修改对应目标 `views/*.js` 或 `modals/*.js` 并将触发事件绑定到该选中锚点上" in p_inc


@pytest.mark.asyncio
async def test_m2_run_manager_dual_track_and_revert_note_integration():
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    try:
        resp = await client.post("/api/auth/login", json={"username": "zhangsan", "password": "123456"})
        assert resp.status_code == 200

        prj = (await client.post("/api/projects", json={"name": "M2 Dual Track E2E"})).json()
        pid = prj["id"]

        up = await client.post(
            f"/api/projects/{pid}/designs",
            files=[
                ("files", ("主视图.png", _make_png_bytes(640, 400), "image/png")),
                ("files", ("编辑弹窗.png", _make_png_bytes(480, 320), "image/png")),
            ],
        )
        assert up.status_code == 201
        designs = up.json()
        first, second = [design["image_hash"] for design in designs]
        for payload in [
            {"reference_image_hashes": [first, second]},
            {"reference_image_hash": first, "reference_image_hashes": [second]},
        ]:
            rejected = await client.post(f"/api/projects/{pid}/runs", json={"prompt": "生成", **payload})
            assert rejected.status_code == 400
            assert "联调原型" in rejected.json()["detail"]
        assert (await client.get(f"/api/projects/{pid}/runs")).json() == []

        captured: list[AgentRunContext] = []

        class CapturingRunner(BaseAgentRunner):
            engine_name = "m2_capture"

            async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
                captured.append(ctx)
                await emit("thinking", "running", f"turn {len(captured)}", "", 5)
                (ctx.project_dir / "views").mkdir(exist_ok=True)
                (ctx.project_dir / "state.js").write_text("window.APP_STATE = { activeView: 'main' };", encoding="utf-8")
                (ctx.project_dir / "views" / "main.js").write_text(
                    "window.VIEWS = { main: () => '<div data-pf-component=\"main_view\">OK</div>' };",
                    encoding="utf-8",
                )
                (ctx.project_dir / "index.html").write_text(
                    "<!DOCTYPE html><html><head><title>M2</title></head><body>"
                    '<main id="view-root"></main>'
                    '<script src="./state.js"></script><script src="./views/main.js"></script>'
                    "</body></html>",
                    encoding="utf-8",
                )
                return "11111111-2222-3333-4444-555555555555"

        runner = CapturingRunner()
        with patch("app.run_manager.get_agent_runner", return_value=runner), patch(
            "app.run_manager.parse_harness", return_value=HarnessSettings(gen_v0_rsi_max_rounds=0)
        ):
            r1 = await client.post(
                f"/api/projects/{pid}/runs",
                json={"prompt": "生成主框架", "element_ids": [], "reference_image_hashes": [designs[0]["image_hash"]]},
            )
            assert r1.status_code == 202
            assert [item["image_hash"] for item in r1.json()["attached_elements"] if item["source"] == "reference_design"] == [first]
            for _ in range(40):
                runs = (await client.get(f"/api/projects/{pid}/runs")).json()
                if runs[-1]["status"] != "running":
                    break
                await asyncio.sleep(0.05)
            assert runs[-1]["status"] == "success"

            # Turn 2: V1 -> V2 (modular src restored -> has_modular_src=True)
            r2 = await client.post(
                f"/api/projects/{pid}/runs",
                json={"prompt": "加一个弹窗", "element_ids": [], "reference_image_hashes": [designs[1]["image_hash"]]},
            )
            assert r2.status_code == 202
            for _ in range(40):
                runs = (await client.get(f"/api/projects/{pid}/runs")).json()
                if runs[-1]["status"] != "running":
                    break
                await asyncio.sleep(0.05)
            assert runs[-1]["status"] == "success"

            # Turn 3: Branch back from V1 (< current_version=2) -> keeps session_id AND injects revert note!
            r3 = await client.post(
                f"/api/projects/{pid}/runs",
                json={"prompt": "基于 V1 重试弹窗", "element_ids": [], "base_version": 1},
            )
            assert r3.status_code == 202
            for _ in range(40):
                runs = (await client.get(f"/api/projects/{pid}/runs")).json()
                if runs[-1]["status"] != "running":
                    break
                await asyncio.sleep(0.05)
            assert runs[-1]["status"] == "success"

        assert len(captured) == 3
        assert captured[0].generation_mode == "single_page"
        assert [ref["image_hash"] for ref in captured[0].elements_manifest["reference_images"]] == [first]
        assert captured[0].has_modular_src is False

        assert captured[1].generation_mode == "multi_screen"
        assert captured[1].has_modular_src is True

        assert captured[2].generation_mode == "multi_screen"
        assert captured[2].baseline_version == 1
        assert captured[2].session_id == "11111111-2222-3333-4444-555555555555"
        assert captured[2].pending_revert_note is not None
        assert "回退至 V1" in captured[2].pending_revert_note
    finally:
        await client.aclose()


def test_deconstruct_visual_asset_scope_empty_and_min_size_and_svg_sheet(tmp_path):
    """Stage 1: empty items [] allowed, <20x20px icons filtered, SVG assets included in contact sheet."""
    from app.deconstruct import (
        DEFAULT_DC_GUIDANCE_PROMPT,
        _build_catalog_contact_sheet,
        _validate_extracted_items,
    )
    from app.storage import save_immutable_element_svg

    assert "明确不提取" in DEFAULT_DC_GUIDANCE_PROMPT
    assert "20×20px" in DEFAULT_DC_GUIDANCE_PROMPT

    # 1) Empty items [] is valid for pure form/button dialogs
    items_empty, warns_empty = _validate_extracted_items('{"items": []}', 1920, 1080)
    assert items_empty == []
    assert any("Demo" in w for w in warns_empty)

    # 2) <20x20px fragments filtered while >=20x20px visual assets kept
    payload = (
        '{"items": ['
        '{"name": "极小关闭叉", "category": "通用控件", "bbox": [10, 10, 24, 24]},'
        '{"name": "脑部MRI影像", "category": "临床场景", "bbox": [100, 100, 500, 480]}'
        ']}'
    )
    items, warns = _validate_extracted_items(payload, 1920, 1080, vision_w=1920, vision_h=1080)
    assert len(items) == 1
    assert items[0]["name"] == "脑部MRI影像"
    assert any("20×20px" in w for w in warns)

    # 3) SVG preset asset is indexed into contact sheet ref_map instead of silently skipped
    svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><circle cx="32" cy="32" r="24" fill="#38bdf8"/></svg>'
    svg_hash, _, _, _, _ = save_immutable_element_svg(svg_bytes)
    sheet_bytes, ref_map = _build_catalog_contact_sheet(
        [{"id": "el_svg_test", "name": "脑部SVG图标", "image_hash": svg_hash}],
        max_items=24,
    )
    assert sheet_bytes is not None and len(sheet_bytes) > 100
    assert "el_svg_test" in ref_map


def test_v0_reconstruction_disables_profile_and_preserves_dynamic_runtime_spec(tmp_path):
    """Stage 2: design reconstruction disables style profile; custom extra_prompt preserves dynamic viewport & multi-screen spec."""
    from app.runners.base import AgentRunContext
    from app.runners.cc_cli import _build_cc_prompt

    ctx = AgentRunContext(
        run_id="run_v0_test",
        project_id="prj_v0_test",
        user_ldap="alice",
        project_dir=tmp_path,
        prompt="1:1 还原该静态界面",
        session_id=None,
        pending_revert_note=None,
        baseline_version=0,
        viewport_width=1440,
        viewport_height=900,
        extra_prompt="自定义业务规则：文字字号清晰对齐。",
        early_stop=True,
        generation_mode="multi_screen",
        profile_id="clinical-dark",
        profile_skill_prompt="UNIQUE_STYLE_PROFILE_SHOULD_NOT_APPEAR",
        elements_manifest={
            "reference_image_path": ".context/elements/reference_design.png",
            "canvas_skeleton": {
                "width": 3840,
                "height": 2400,
                "palette_samples": {
                    "top_bg": "#0b1220",
                    "top_left_bg": "#0b1220",
                    "mid_bg": "#1e293b",
                    "bottom_bg": "#0f172a",
                },
            },
            "elements": [],
        },
    )
    prompt = _build_cc_prompt(ctx)
    assert "UNIQUE_STYLE_PROFILE_SHOULD_NOT_APPEAR" not in prompt
    assert "已自动禁用外部风格包" in prompt
    assert "自定义业务规则：文字字号清晰对齐。" in prompt
    assert "1440×900" in prompt
    assert "多屏模块化模式" in prompt
    assert "至多 1 次快速定向修复" in prompt
    assert "仅供参考" in prompt
