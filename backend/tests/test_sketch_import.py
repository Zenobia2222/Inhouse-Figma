from __future__ import annotations

import io
import json
import os
import sys
import zipfile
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
from app.database import async_session_factory, init_db
from app.main import app
from app.models import UserSetting
from app.runners.base import AgentRunContext
from app.runners.cc_cli import _build_cc_prompt, _is_design_reconstruction_ctx
from app.seed_elements import seed_preset_elements


def _make_rgba_png(width: int = 128, height: int = 96, color=(0, 255, 232, 180)) -> bytes:
    img = Image.new("RGBA", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _build_synthetic_sketch_bytes() -> bytes:
    """Construct a valid minimal Sketch ZIP with RGBA bitmap, exact Chinese copy, and hidden layer."""
    png_bytes = _make_rgba_png(240, 160)
    page_id = "PAGE-1"
    artboard_id = "AB-PR-01"

    document_json = {
        "pages": [
            {"_ref": f"pages/{page_id}"},
        ]
    }
    page_json = {
        "_class": "page",
        "do_objectID": page_id,
        "name": "测试画布页",
        "layers": [
            {
                "_class": "artboard",
                "do_objectID": artboard_id,
                "name": "PR界面（自动小屏）",
                "isVisible": True,
                "frame": {"x": 0, "y": 0, "width": 1920, "height": 1200},
                "backgroundColor": {"red": 0.102, "green": 0.102, "blue": 0.102, "alpha": 1.0},
                "layers": [
                    {
                        "_class": "rectangle",
                        "do_objectID": "RECT-TOPBAR",
                        "name": "顶部导航背景",
                        "isVisible": True,
                        "frame": {"x": 0, "y": 0, "width": 1920, "height": 56},
                        "style": {
                            "fills": [
                                {
                                    "isEnabled": True,
                                    "color": {"red": 0.133, "green": 0.098, "blue": 0.075, "alpha": 1.0},
                                }
                            ]
                        },
                    },
                    {
                        "_class": "text",
                        "do_objectID": "TXT-TITLE",
                        "name": "页面标题",
                        "isVisible": True,
                        "frame": {"x": 24, "y": 14, "width": 260, "height": 28},
                        "attributedString": {
                            "string": "自动方案加载",
                            "attributes": [
                                {
                                    "attributes": {
                                        "MSAttributedStringFontAttribute": {
                                            "attributes": {"name": "PingFangSC-Medium", "size": 18}
                                        },
                                        "MSAttributedStringColorAttribute": {
                                            "red": 1.0,
                                            "green": 1.0,
                                            "blue": 1.0,
                                            "alpha": 1.0,
                                        },
                                    }
                                }
                            ],
                        },
                    },
                    {
                        "_class": "text",
                        "do_objectID": "TXT-HIDDEN",
                        "name": "隐藏草稿文案",
                        "isVisible": False,
                        "frame": {"x": 24, "y": 60, "width": 200, "height": 24},
                        "attributedString": {"string": "不应出现的隐藏文案", "attributes": []},
                    },
                    {
                        "_class": "bitmap",
                        "do_objectID": "BMP-MRI",
                        "name": "脑部MRI切片",
                        "isVisible": True,
                        "frame": {"x": 40, "y": 80, "width": 480, "height": 320},
                        "image": {"_ref": "images/mri_slice.png"},
                        "style": {
                            "contextSettings": {"opacity": 1.0, "blendMode": 0},
                        },
                    },
                ],
            }
        ],
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("document.json", json.dumps(document_json, ensure_ascii=False))
        zf.writestr(f"pages/{page_id}.json", json.dumps(page_json, ensure_ascii=False))
        zf.writestr("images/mri_slice.png", png_bytes)
    return buf.getvalue()


@pytest_asyncio.fixture(scope="module", autouse=True)
async def setup_sketch_env():
    TEST_ROOT.mkdir(parents=True, exist_ok=True)
    await init_db()
    async with async_session_factory() as db:
        await seed_preset_elements(db)
        uid = "zhangsan"
        if not await db.get(UserSetting, uid):
            dummy_key = "sk-ant-test-zhangsan-123456"
            db.add(
                UserSetting(
                    user_ldap=uid,
                    api_key_encrypted=encrypt_api_key(dummy_key),
                    api_key_masked=mask_api_key(dummy_key),
                )
            )
            await db.commit()


async def _login(client: httpx.AsyncClient, username: str = "zhangsan") -> None:
    resp = await client.post("/api/auth/login", json={"username": username, "password": "123456"})
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_sketch_import_status_and_invalid_zip():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await _login(client, "zhangsan")
        p = await client.post("/api/projects", json={"name": "Sketch 实验项目"})
        assert p.status_code in (200, 201)
        project_id = p.json()["id"]

        # Initially not imported
        st0 = await client.get(f"/api/projects/{project_id}/sketch")
        assert st0.status_code == 200
        assert st0.json()["imported"] is False
        assert st0.json()["artboards"] == []

        # Invalid ZIP rejected with 400
        bad = await client.post(
            f"/api/projects/{project_id}/sketch/import",
            files={"file": ("broken.sketch", b"not-a-zip-file", "application/octet-stream")},
        )
        assert bad.status_code == 400

        # Valid .sketch succeeds
        sketch_bytes = _build_synthetic_sketch_bytes()
        ok = await client.post(
            f"/api/projects/{project_id}/sketch/import",
            files={"file": ("自动方案加载.sketch", sketch_bytes, "application/octet-stream")},
        )
        assert ok.status_code == 200
        data = ok.json()
        assert data["imported"] is True
        assert data["filename"] == "自动方案加载.sketch"
        assert data["asset_count"] == 1
        assert len(data["artboards"]) == 1

        ab = data["artboards"][0]
        assert ab["id"] == "AB-PR-01"
        assert ab["name"] == "PR界面（自动小屏）"
        assert ab["width"] == 1920
        assert ab["height"] == 1200
        assert ab["text_count"] == 1  # hidden layer excluded
        assert ab["bitmap_count"] == 1
        assert ab["spec_chars"] > 100

        # GET /sketch returns persisted index
        st1 = await client.get(f"/api/projects/{project_id}/sketch")
        assert st1.status_code == 200
        assert st1.json()["imported"] is True
        assert st1.json()["artboards"][0]["id"] == "AB-PR-01"


@pytest.mark.asyncio
async def test_sketch_run_injects_spec_assets_and_disables_style_profile():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await _login(client, "zhangsan")
        p = await client.post("/api/projects", json={"name": "Sketch Run 注入测试"})
        assert p.status_code in (200, 201)
        project_id = p.json()["id"]

        sketch_bytes = _build_synthetic_sketch_bytes()
        imp = await client.post(
            f"/api/projects/{project_id}/sketch/import",
            files={"file": ("demo.sketch", sketch_bytes, "application/octet-stream")},
        )
        assert imp.status_code == 200

        captured_kwargs: dict = {}

        async def _fake_bg(*args, **kwargs):
            captured_kwargs.update(kwargs)

        with patch("app.main.run_manager._execute_run_background", side_effect=_fake_bg):
            r = await client.post(
                f"/api/projects/{project_id}/runs",
                json={
                    "prompt": "按 Sketch 画板 1:1 还原可交互界面",
                    "element_ids": [],
                    "private_assets": [],
                    "mode": "create",
                    "sketch_artboard_id": "AB-PR-01",
                },
            )
        assert r.status_code in (200, 201, 202)
        import asyncio
        await asyncio.sleep(0.05)
        run_out = r.json()

        # Verify Sketch artboard spec & lossless bitmap asset were auto-attached
        assert captured_kwargs.get("sketch_artboard_name") == "PR界面（自动小屏）"
        spec_md = captured_kwargs.get("sketch_spec_markdown") or ""
        assert "自动方案加载" in spec_md
        assert "不应出现的隐藏文案" not in spec_md
        assert "脑部MRI切片" in spec_md

        # Attached elements should include the extracted lossless bitmap crop
        attached = run_out["attached_elements"]
        assert any(a["name"] == "脑部MRI切片" and a["source"] == "private_crop" for a in attached)

        # Verify cc_cli treats Sketch context as design reconstruction & injects Flexbox/Grid prompt
        ctx = AgentRunContext(
            run_id=run_out["id"],
            project_id=project_id,
            user_ldap="zhangsan",
            prompt="按 Sketch 画板 1:1 还原可交互界面",
            project_dir=TEST_ROOT / "work" / "dummy",
            baseline_version=0,
            session_id=None,
            pending_revert_note=None,
            sketch_artboard_name=captured_kwargs["sketch_artboard_name"],
            sketch_spec_markdown=spec_md,
        )
        assert _is_design_reconstruction_ctx(ctx) is True
        built_prompt = _build_cc_prompt(ctx)
        assert "Sketch 画板源码 Spec" in built_prompt
        assert "Flexbox" in built_prompt
        assert "data-pf-component" in built_prompt
        assert "自动方案加载" in built_prompt


@pytest.mark.asyncio
async def test_sketch_deterministic_compile_creates_v1_with_assets_and_distorted_warning():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await _login(client, "zhangsan")
        p = await client.post("/api/projects", json={"name": "Sketch 确定性直出测试"})
        assert p.status_code in (200, 201)
        project_id = p.json()["id"]

        # Build a sketch with a distorted 1600x900 bitmap crammed into an 80x40 box
        big_png = _make_rgba_png(1600, 900)
        page_id = "PAGE-C"
        artboard_id = "AB-COMP-01"
        doc_json = {"pages": [{"_ref": f"pages/{page_id}"}]}
        page_json = {
            "_class": "page",
            "do_objectID": page_id,
            "name": "直出测试页",
            "layers": [
                {
                    "_class": "artboard",
                    "do_objectID": artboard_id,
                    "name": "直出画板",
                    "isVisible": True,
                    "frame": {"x": 0, "y": 0, "width": 1920, "height": 1200},
                    "backgroundColor": {"red": 0, "green": 0, "blue": 0, "alpha": 1},
                    "layers": [
                        {
                            "_class": "bitmap",
                            "do_objectID": "BMP-DISTORT",
                            "name": "畸变顶栏截图",
                            "isVisible": True,
                            "frame": {"x": 0, "y": 4, "width": 386, "height": 66},
                            "image": {"_ref": "images/big_screen.png"},
                            "style": {"contextSettings": {"opacity": 1.0, "blendMode": 0}},
                        },
                        {
                            "_class": "text",
                            "do_objectID": "TXT-1",
                            "name": "标题文案",
                            "isVisible": True,
                            "frame": {"x": 100, "y": 100, "width": 300, "height": 32},
                            "attributedString": {"string": "确定性1比1还原", "attributes": []},
                        },
                    ],
                }
            ],
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("document.json", json.dumps(doc_json))
            zf.writestr(f"pages/{page_id}.json", json.dumps(page_json))
            zf.writestr("images/big_screen.png", big_png)

        imp = await client.post(
            f"/api/projects/{project_id}/sketch/import",
            files={"file": ("compile_test.sketch", buf.getvalue(), "application/octet-stream")},
        )
        assert imp.status_code == 200

        comp = await client.post(
            f"/api/projects/{project_id}/sketch/compile",
            json={"artboard_id": artboard_id},
        )
        assert comp.status_code == 200
        res = comp.json()
        assert res["project"]["current_version"] == 1
        assert res["version"]["version_num"] == 1
        assert res["version"]["has_external_assets"] is True
        assert any("畸变顶栏截图" in w for w in res["warnings"])

        # Preview HTML should render cleanly with exact text and data-pf-component
        prev = await client.get(f"/api/projects/{project_id}/versions/1/preview")
        assert prev.status_code == 200
        assert "确定性1比1还原" in prev.text
        assert 'data-pf-component="标题文案"' in prev.text


@pytest.mark.asyncio
async def test_sketch_gradient_text_and_portrait_framing():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await _login(client, "zhangsan")
        p = await client.post("/api/projects", json={"name": "Sketch 渐变文字与人像测试"})
        assert p.status_code in (200, 201)
        project_id = p.json()["id"]

        portrait_png = _make_rgba_png(400, 800)  # vertical 1:2 portrait
        page_id = "PAGE-GRAD"
        artboard_id = "AB-MINI-PR"
        doc_json = {"pages": [{"_ref": f"pages/{page_id}"}]}
        page_json = {
            "_class": "page",
            "do_objectID": page_id,
            "name": "MiniPR",
            "layers": [
                {
                    "_class": "artboard",
                    "do_objectID": artboard_id,
                    "name": "mini PR",
                    "isVisible": True,
                    "frame": {"x": 0, "y": 0, "width": 760, "height": 1001},
                    "backgroundColor": {"red": 0.25, "green": 0.25, "blue": 0.25, "alpha": 1},
                    "layers": [
                        {
                            "_class": "bitmap",
                            "do_objectID": "BMP-PORTRAIT",
                            "name": "患者人像",
                            "isVisible": True,
                            "frame": {"x": 160, "y": 200, "width": 440, "height": 480},
                            "image": {"_ref": "images/portrait.png"},
                            "style": {"contextSettings": {"opacity": 1.0, "blendMode": 0}},
                        },
                        {
                            "_class": "text",
                            "do_objectID": "TXT-GRAD",
                            "name": "身高数值",
                            "isVisible": True,
                            "frame": {"x": 80, "y": 90, "width": 140, "height": 44},
                            "style": {
                                "contextSettings": {"opacity": 1.0, "blendMode": 0},
                                "fills": [
                                    {
                                        "isEnabled": True,
                                        "fillType": 1,
                                        "gradient": {
                                            "from": "{0, 0.5}",
                                            "to": "{1, 0.5}",
                                            "stops": [
                                                {"position": 0, "color": {"red": 0.0, "green": 0.584, "blue": 1.0, "alpha": 1.0}},
                                                {"position": 1, "color": {"red": 0.0, "green": 1.0, "blue": 0.91, "alpha": 1.0}},
                                            ],
                                        },
                                    }
                                ],
                            },
                            "attributedString": {
                                "string": "168cm",
                                "attributes": [
                                    {
                                        "location": 0,
                                        "length": 5,
                                        "attributes": {
                                            "MSAttributedStringFontAttribute": {"attributes": {"name": "PingFangSC-Medium", "size": 32}},
                                            "MSAttributedStringColorAttribute": {"red": 1, "green": 1, "blue": 1, "alpha": 1},
                                        },
                                    }
                                ],
                            },
                        },
                    ],
                }
            ],
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("document.json", json.dumps(doc_json))
            zf.writestr(f"pages/{page_id}.json", json.dumps(page_json))
            zf.writestr("images/portrait.png", portrait_png)

        imp = await client.post(
            f"/api/projects/{project_id}/sketch/import",
            files={"file": ("MiniPR_synth.sketch", buf.getvalue(), "application/octet-stream")},
        )
        assert imp.status_code == 200

        from app.sketch_parser import load_sketch_artboard_bundle
        _meta, spec_md, _assets = load_sketch_artboard_bundle("zhangsan", project_id, artboard_id)
        assert "[渐变文字:" in spec_md

        comp = await client.post(
            f"/api/projects/{project_id}/sketch/compile",
            json={"artboard_id": artboard_id},
        )
        assert comp.status_code == 200
        prev = await client.get(f"/api/projects/{project_id}/versions/1/preview")
        assert prev.status_code == 200
        assert "background-clip:text" in prev.text
        assert "object-fit:cover;object-position:top center" in prev.text


@pytest.mark.asyncio
async def test_sketch_symbol_master_expansion_and_overrides():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await _login(client, "zhangsan")
        p = await client.post("/api/projects", json={"name": "Sketch Symbol 展开测试"})
        assert p.status_code in (200, 201)
        project_id = p.json()["id"]

        page_id = "PAGE-SYM"
        ab_id = "AB-SYM-01"
        sym_id = "SYM-BTN-PRIMARY"
        doc_json = {"pages": [{"_ref": f"pages/{page_id}"}]}
        page_json = {
            "_class": "page",
            "do_objectID": page_id,
            "name": "SymbolsAndMain",
            "layers": [
                {
                    "_class": "symbolMaster",
                    "do_objectID": "MASTER-01",
                    "symbolID": sym_id,
                    "name": "PrimaryButton",
                    "frame": {"x": 0, "y": 0, "width": 120, "height": 40},
                    "layers": [
                        {
                            "_class": "rectangle",
                            "do_objectID": "BG-RECT",
                            "name": "Bg",
                            "isVisible": True,
                            "fixedRadius": 8,
                            "frame": {"x": 0, "y": 0, "width": 120, "height": 40},
                            "style": {
                                "fills": [{"isEnabled": True, "fillType": 0, "color": {"red": 0, "green": 0.5, "blue": 1, "alpha": 1}}]
                            },
                        },
                        {
                            "_class": "text",
                            "do_objectID": "BTN-LABEL",
                            "name": "Label",
                            "isVisible": True,
                            "frame": {"x": 10, "y": 8, "width": 100, "height": 24},
                            "attributedString": {
                                "string": "默认按钮",
                                "attributes": [
                                    {
                                        "location": 0,
                                        "length": 4,
                                        "attributes": {
                                            "MSAttributedStringFontAttribute": {"attributes": {"name": "PingFangSC-Medium", "size": 14}},
                                            "MSAttributedStringColorAttribute": {"red": 1, "green": 1, "blue": 1, "alpha": 1},
                                        },
                                    }
                                ],
                            },
                        },
                    ],
                },
                {
                    "_class": "artboard",
                    "do_objectID": ab_id,
                    "name": "Symbol画板",
                    "isVisible": True,
                    "frame": {"x": 0, "y": 0, "width": 800, "height": 600},
                    "backgroundColor": {"red": 0.1, "green": 0.1, "blue": 0.1, "alpha": 1},
                    "layers": [
                        {
                            "_class": "symbolInstance",
                            "do_objectID": "INST-1",
                            "name": "BtnPreReg",
                            "symbolID": sym_id,
                            "isVisible": True,
                            "frame": {"x": 40, "y": 500, "width": 160, "height": 40},
                            "overrideValues": [
                                {"_class": "overrideValue", "overrideName": "BTN-LABEL_stringValue", "value": "预登记"},
                            ],
                        },
                        {
                            "_class": "symbolInstance",
                            "do_objectID": "INST-2",
                            "name": "BtnStart",
                            "symbolID": sym_id,
                            "isVisible": True,
                            "frame": {"x": 220, "y": 500, "width": 180, "height": 40},
                            "overrideValues": [
                                {"_class": "overrideValue", "overrideName": "BTN-LABEL_stringValue", "value": "开始检查"},
                            ],
                        },
                    ],
                },
            ],
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("document.json", json.dumps(doc_json))
            zf.writestr(f"pages/{page_id}.json", json.dumps(page_json))

        imp = await client.post(
            f"/api/projects/{project_id}/sketch/import",
            files={"file": ("symbols.sketch", buf.getvalue(), "application/octet-stream")},
        )
        assert imp.status_code == 200

        from app.sketch_parser import load_sketch_artboard_bundle
        _meta, spec_md, _assets = load_sketch_artboard_bundle("zhangsan", project_id, ab_id)
        assert "预登记" in spec_md
        assert "开始检查" in spec_md
        assert "默认按钮" not in spec_md

        comp = await client.post(
            f"/api/projects/{project_id}/sketch/compile",
            json={"artboard_id": ab_id},
        )
        assert comp.status_code == 200
        prev = await client.get(f"/api/projects/{project_id}/versions/1/preview")
        assert prev.status_code == 200
        assert "预登记" in prev.text
        assert "开始检查" in prev.text


@pytest.mark.asyncio
async def test_sketch_complex_vector_auto_exports_svg_asset():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await _login(client, "zhangsan")
        p = await client.post("/api/projects", json={"name": "Sketch 矢量自动导出SVG测试"})
        assert p.status_code in (200, 201)
        project_id = p.json()["id"]

        page_id = "PAGE-SVG"
        ab_id = "AB-SVG-01"
        tri_pts = [
            {"curveMode": 1, "point": "{0.5, 0}", "curveFrom": "{0.5, 0}", "curveTo": "{0.5, 0}"},
            {"curveMode": 1, "point": "{1, 1}", "curveFrom": "{1, 1}", "curveTo": "{1, 1}"},
            {"curveMode": 1, "point": "{0, 1}", "curveFrom": "{0, 1}", "curveTo": "{0, 1}"},
        ]
        doc_json = {"pages": [{"_ref": f"pages/{page_id}"}]}
        page_json = {
            "_class": "page",
            "do_objectID": page_id,
            "name": "VectorPage",
            "layers": [
                {
                    "_class": "artboard",
                    "do_objectID": ab_id,
                    "name": "矢量画板",
                    "isVisible": True,
                    "frame": {"x": 0, "y": 0, "width": 760, "height": 600},
                    "backgroundColor": {"red": 0.25, "green": 0.25, "blue": 0.25, "alpha": 1},
                    "layers": [
                        {
                            "_class": "shapeGroup",
                            "do_objectID": "SG-BRAIN",
                            "name": "大脑图标",
                            "isVisible": True,
                            "frame": {"x": 40, "y": 40, "width": 92, "height": 93},
                            "style": {
                                "fills": [{"isEnabled": True, "fillType": 0, "color": {"red": 0.0, "green": 0.9, "blue": 0.9, "alpha": 0.5}}]
                            },
                            "layers": [
                                {"_class": "shapePath", "name": "L", "isVisible": True, "isClosed": True, "frame": {"x": 0, "y": 0, "width": 44, "height": 90}, "points": tri_pts},
                                {"_class": "shapePath", "name": "R", "isVisible": True, "isClosed": True, "frame": {"x": 48, "y": 0, "width": 44, "height": 90}, "points": tri_pts},
                            ],
                        },
                        {
                            "_class": "group",
                            "do_objectID": "GRP-LOGO",
                            "name": "品牌Logo",
                            "isVisible": True,
                            "frame": {"x": 200, "y": 40, "width": 120, "height": 32},
                            "layers": [
                                {"_class": "rectangle", "name": "r1", "isVisible": True, "fixedRadius": 4, "frame": {"x": 0, "y": 0, "width": 24, "height": 24}, "style": {"fills": [{"isEnabled": True, "fillType": 0, "color": {"red": 1, "green": 1, "blue": 1, "alpha": 1}}]}},
                                {"_class": "oval", "name": "o1", "isVisible": True, "frame": {"x": 30, "y": 0, "width": 24, "height": 24}, "style": {"fills": [{"isEnabled": True, "fillType": 0, "color": {"red": 0, "green": 0.6, "blue": 1, "alpha": 1}}]}},
                                {"_class": "rectangle", "name": "r2", "isVisible": True, "fixedRadius": 2, "frame": {"x": 60, "y": 4, "width": 50, "height": 16}, "style": {"fills": [{"isEnabled": True, "fillType": 0, "color": {"red": 1, "green": 1, "blue": 1, "alpha": 0.8}}]}},
                            ],
                        },
                    ],
                }
            ],
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("document.json", json.dumps(doc_json))
            zf.writestr(f"pages/{page_id}.json", json.dumps(page_json))

        imp = await client.post(
            f"/api/projects/{project_id}/sketch/import",
            files={"file": ("vectors.sketch", buf.getvalue(), "application/octet-stream")},
        )
        assert imp.status_code == 200

        from app.sketch_parser import load_sketch_artboard_bundle
        from app.storage import resolve_project_asset_image_path_and_ext
        from app.validator import build_preview_html, validate_html_artifact

        _meta, spec_md, mounted_assets = load_sketch_artboard_bundle("zhangsan", project_id, ab_id)
        assert "无损矢量图标 SVG 资产映射" in spec_md
        assert "大脑图标" in spec_md
        assert "品牌Logo" in spec_md
        assert len(mounted_assets) == 2

        for asset in mounted_assets:
            ch = asset["crop_hash"]
            path, ext = resolve_project_asset_image_path_and_ext("zhangsan", project_id, ch)
            assert ext == "svg"
            assert path.exists()
            svg_txt = path.read_text(encoding="utf-8")
            assert svg_txt.startswith("<svg xmlns=")

        # Verify validator + preview inlining work end-to-end with exported ./assets/<hash>.svg
        h0 = mounted_assets[0]["crop_hash"]
        test_html = f'<!DOCTYPE html><html><body><main><h1>Mini PR 临床扫描准备面板</h1><p>头血管筛查协议卡片与无损矢量图标复用验收测试</p><img src="./assets/{h0}.svg" alt="icon"/></main></body></html>'
        val = validate_html_artifact(
            test_html,
            asset_resolver=lambda h: resolve_project_asset_image_path_and_ext("zhangsan", project_id, h)[0],
        )
        assert val.ok is True
        assert h0 in val.referenced_hashes
        inlined = build_preview_html(
            val.normalized_html,
            asset_resolver=lambda h: resolve_project_asset_image_path_and_ext("zhangsan", project_id, h)[0],
        )
        assert "data:image/svg+xml;base64," in inlined


@pytest.mark.asyncio
async def test_sketch_draft_prompt_uses_spec_warnings_and_optional_ref_png(monkeypatch):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await _login(client, "zhangsan")
        # Save BYOK key so /sketch/draft-prompt resolves key cleanly
        await client.put("/api/user/settings", json={"api_key": "sk-test-draft-prompt-key"})
        p = await client.post("/api/projects", json={"name": "Sketch 自动写Prompt测试"})
        assert p.status_code in (200, 201)
        project_id = p.json()["id"]

        # Import Sketch with distorted bitmap
        big_png = _make_rgba_png(1600, 900)
        page_id = "PAGE-DP"
        ab_id = "AB-DP-01"
        doc_json = {"pages": [{"_ref": f"pages/{page_id}"}]}
        page_json = {
            "_class": "page",
            "do_objectID": page_id,
            "name": "DraftPromptPage",
            "layers": [
                {
                    "_class": "artboard",
                    "do_objectID": ab_id,
                    "name": "PR主界面",
                    "isVisible": True,
                    "frame": {"x": 0, "y": 0, "width": 1920, "height": 1200},
                    "backgroundColor": {"red": 0.92, "green": 0.92, "blue": 0.92, "alpha": 1},
                    "layers": [
                        {
                            "_class": "bitmap",
                            "do_objectID": "BMP-DIST",
                            "name": "畸变顶栏图",
                            "isVisible": True,
                            "frame": {"x": 0, "y": 0, "width": 386, "height": 66},
                            "image": {"_ref": "images/big.png"},
                            "style": {"contextSettings": {"opacity": 1.0, "blendMode": 0}},
                        },
                        {
                            "_class": "text",
                            "do_objectID": "TXT-DP",
                            "name": "主按钮",
                            "isVisible": True,
                            "frame": {"x": 1600, "y": 1100, "width": 160, "height": 44},
                            "attributedString": {"string": "开始检查", "attributes": []},
                        },
                    ],
                }
            ],
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("document.json", json.dumps(doc_json))
            zf.writestr(f"pages/{page_id}.json", json.dumps(page_json))
            zf.writestr("images/big.png", big_png)

        imp = await client.post(
            f"/api/projects/{project_id}/sketch/import",
            files={"file": ("pr.sketch", buf.getvalue(), "application/octet-stream")},
        )
        assert imp.status_code == 200

        # Upload a reference PNG as well
        ref_up = await client.post(
            f"/api/projects/{project_id}/deconstruct/image",
            files={"file": ("ref.png", _make_rgba_png(800, 600), "image/png")},
        )
        assert ref_up.status_code == 200
        ref_hash = ref_up.json()["source_hash"]

        captured_payload: dict = {}

        class _FakeResp:
            status_code = 200
            text = ""
            def json(self):
                return {
                    "content": [
                        {
                            "type": "text",
                            "text": "```text\n一、视觉与布局铁律\n重构 1920×1200 浅色 PR 主界面，替换畸变顶栏。\n\n二、可演示的临床交互\n点击开始检查弹出校验。\n```",
                        }
                    ]
                }

        async def _fake_post(endpoint, headers, body):
            captured_payload["endpoint"] = endpoint
            captured_payload["body"] = body
            return _FakeResp()

        import app.deconstruct as dc_mod
        monkeypatch.setattr(dc_mod, "_post_gateway_messages", _fake_post)

        resp = await client.post(
            f"/api/projects/{project_id}/sketch/draft-prompt",
            json={
                "artboard_id": ab_id,
                "reference_image_hash": ref_hash,
                "user_hint": "体重必填校验",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["artboard_name"] == "PR主界面"
        assert data["used_reference_image"] is True
        assert "一、视觉与布局铁律" in data["prompt"]
        assert not data["prompt"].startswith("```")
        assert any("畸变顶栏图" in w for w in data["warnings"])

        # Verify vision image + Spec + warnings + user hint were all sent to the model
        content_blocks = captured_payload["body"]["messages"][0]["content"]
        assert any(b.get("type") == "image" for b in content_blocks)
        text_block = next(b["text"] for b in content_blocks if b.get("type") == "text")
        assert "畸变顶栏图" in text_block
        assert "体重必填校验" in text_block
        assert "开始检查" in text_block
