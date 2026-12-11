"""Phase 4 Milestone 1 backend tests:
- SVG security validation, serving (image/svg+xml), preview data-URI, and offline ZIP export
- 8 MRI preset assets idempotent seeding with usage descriptions
- Per-project design draft pool CRUD (batch upload, list, preview, rename, delete)
- Multi-reference design mounting with <=1920px AI lightweight copies
- Multi-file versions/v{N}/src/ snapshot, rollback, and visual-patch src/ preservation
"""
from __future__ import annotations

import asyncio
import io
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
from app.database import async_session_factory, engine, init_db
from app.main import app
from app.models import UserSetting
from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback
from app.seed_elements import seed_preset_elements
from app.storage import (
    get_nas_version_src_dir,
    prepare_run_element_snapshot,
    resolve_project_asset_image_path,
    save_immutable_element_image,
    save_immutable_element_svg,
    sync_baseline_to_workdir,
)
from app.validator import build_offline_export_package, build_preview_html, validate_html_artifact


@pytest_asyncio.fixture(scope="module", autouse=True)
async def setup_m1_env():
    TEST_ROOT.mkdir(parents=True, exist_ok=True)
    await init_db()
    async with async_session_factory() as db:
        await seed_preset_elements(db)
        for uid, dummy_key in [
            ("zhangsan", "sk-ant-test-zhangsan-123456"),
            ("lisi", "sk-ant-test-lisi-123456"),
        ]:
            if not await db.get(UserSetting, uid):
                db.add(
                    UserSetting(
                        user_ldap=uid,
                        api_key_encrypted=encrypt_api_key(dummy_key),
                        api_key_masked=mask_api_key(dummy_key),
                    )
                )
        await db.commit()
    yield
    await engine.dispose()


def _make_png_bytes(width: int = 240, height: int = 160, color=(30, 80, 160, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


async def _login(username: str = "zhangsan") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    resp = await client.post("/api/auth/login", json={"username": username, "password": "123456"})
    assert resp.status_code == 200
    return client


@pytest.mark.asyncio
async def test_m1_svg_security_serving_and_offline_zip():
    client = await _login("zhangsan")
    try:
        # 1. Malicious SVGs must be rejected
        for bad_svg in (
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><rect width="10" height="10"/></svg>',
            b"<html><body>not svg</body></html>",
        ):
            with pytest.raises(ValueError):
                save_immutable_element_svg(bad_svg)

        # 2. Valid SVG saves & serves with image/svg+xml
        valid_svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40"><rect width="120" height="40" fill="#1d4ed8"/></svg>'
        svg_hash, svg_path, sw, sh, _ = save_immutable_element_svg(valid_svg)
        assert svg_path.exists() and svg_path.suffix == ".svg"
        assert (sw, sh) == (120, 40)

        svg_resp = await client.get(f"/api/elements/assets/{svg_hash}.svg")
        assert svg_resp.status_code == 200
        assert "image/svg+xml" in svg_resp.headers.get("content-type", "")
        assert b"<svg" in svg_resp.content

        # 3. Valid PNG + SVG in same HTML: validation, preview inlining, and offline ZIP export
        png_hash, _, _, _, _ = save_immutable_element_image(_make_png_bytes(64, 64))
        html = (
            "<!DOCTYPE html><html><head><title>SVG+PNG Test</title></head><body>"
            f'<header><img src="./assets/{svg_hash}.svg" alt="logo"><img src="./assets/{png_hash}.png" alt="icon"></header>'
            "<main><p>MRI Auto Protocol Workspace</p></main></body></html>"
        )
        resolver = lambda h: resolve_project_asset_image_path("zhangsan", "prj_svg_test", h)
        val = validate_html_artifact(html, asset_resolver=resolver)
        assert val.ok, val.errors
        assert set(val.referenced_hashes) == {svg_hash, png_hash}

        preview = build_preview_html(val.normalized_html, val.referenced_hashes, asset_resolver=resolver)
        assert "data:image/svg+xml;base64," in preview
        assert "data:image/png;base64," in preview

        zip_bytes, media_type, fname = build_offline_export_package(
            val.normalized_html,
            "MRI_Demo",
            1,
            referenced_hashes=val.referenced_hashes,
            asset_resolver=resolver,
        )
        assert media_type == "application/zip"
        assert fname.endswith("_V1_offline.zip")
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            names = set(zf.namelist())
            assert "index.html" in names
            assert f"assets/{svg_hash}.svg" in names
            assert f"assets/{png_hash}.png" in names
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_m1_mri_presets_seeded_idempotently_with_descriptions():
    client = await _login("zhangsan")
    try:
        # Run seeder a second time to verify strict idempotency
        async with async_session_factory() as db:
            await seed_preset_elements(db)

        mri_elems = (await client.get("/api/elements", params={"category": "MRI自动方案"})).json()
        assert len(mri_elems) == 8
        by_name = {e["name"]: e for e in mri_elems}

        assert by_name["联影Logo（矢量SVG）"]["file_ext"] == "svg"
        assert by_name["联影Logo（矢量SVG）"]["image_url"].endswith(".svg")
        assert by_name["自动方案脑部图标（矢量SVG）"]["file_ext"] == "svg"

        glow = by_name["人体部位蓝光高亮层"]
        assert glow["file_ext"] == "png"
        assert "mix-blend-mode: screen" in (glow["effect_desc"] or "")

        # Verify SVG preset endpoint returns image/svg+xml
        logo_resp = await client.get(by_name["联影Logo（矢量SVG）"]["image_url"])
        assert logo_resp.status_code == 200
        assert "image/svg+xml" in logo_resp.headers.get("content-type", "")
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_m1_project_designs_crud_and_1920px_multi_ref_mount():
    client = await _login("zhangsan")
    try:
        prj = (await client.post("/api/projects", json={"name": "MRI Multi-Design Pool"})).json()
        pid = prj["id"]

        # Batch upload 2 designs (one 3840x2400 4K PNG, one 1280x800 PNG)
        png_4k = _make_png_bytes(3840, 2400, (240, 244, 248, 255))
        png_modal = _make_png_bytes(1280, 800, (220, 230, 245, 255))
        up_resp = await client.post(
            f"/api/projects/{pid}/designs",
            files=[
                ("files", ("PR界面（自动小屏）.png", png_4k, "image/png")),
                ("files", ("规则创建_编辑窗口.png", png_modal, "image/png")),
            ],
        )
        assert up_resp.status_code == 201
        designs = up_resp.json()
        assert len(designs) == 2
        assert designs[0]["name"] == "PR界面（自动小屏）"
        assert (designs[0]["width"], designs[0]["height"]) == (3840, 2400)

        # List & rename
        listed = (await client.get(f"/api/projects/{pid}/designs")).json()
        assert len(listed) == 2

        ren = await client.patch(
            f"/api/projects/{pid}/designs/{designs[1]['id']}",
            json={"name": "规则编辑弹窗"},
        )
        assert ren.status_code == 200
        assert ren.json()["name"] == "规则编辑弹窗"

        # Original 4K image preserved in NAS preview endpoint
        img_resp = await client.get(designs[0]["image_url"])
        assert img_resp.status_code == 200
        with Image.open(io.BytesIO(img_resp.content)) as orig_im:
            assert orig_im.size == (3840, 2400)

        # Multi-ref snapshot downscales 4K copy to <= 1920px for AI while keeping original skeleton
        _, manifest = prepare_run_element_snapshot(
            "zhangsan",
            pid,
            "run_test_multi",
            elements=[],
            reference_images=[
                {"image_hash": designs[0]["image_hash"], "name": designs[0]["name"]},
                {"image_hash": designs[1]["image_hash"], "name": "规则编辑弹窗"},
            ],
        )
        refs = manifest["reference_images"]
        assert len(refs) == 2
        assert refs[0]["path"] == ".context/elements/reference_design.png"
        assert refs[1]["path"] == ".context/elements/ref_02.png"
        assert max(refs[0]["ai_width"], refs[0]["ai_height"]) <= 1920
        assert (refs[0]["orig_width"], refs[0]["orig_height"]) == (3840, 2400)
        assert manifest["canvas_skeleton"]["width"] == 3840

        # Delete second design
        del_resp = await client.delete(f"/api/projects/{pid}/designs/{designs[1]['id']}")
        assert del_resp.status_code == 200
        assert len((await client.get(f"/api/projects/{pid}/designs")).json()) == 1
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_m1_modular_src_snapshot_rollback_and_visual_patch_preservation():
    client = await _login("zhangsan")
    try:
        prj = (await client.post("/api/projects", json={"name": "Modular SPA Lifecycle"})).json()
        pid = prj["id"]
        page_id = next(pg["id"] for pg in prj["pages"] if pg["page_type"] == "screen")

        turn = {"n": 0}

        class ModularMockRunner(BaseAgentRunner):
            engine_name = "modular_mock"

            async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
                turn["n"] += 1
                await emit("thinking", "running", f"modular turn {turn['n']}", "", 5)
                if turn["n"] == 1:
                    (ctx.project_dir / "views").mkdir(exist_ok=True)
                    (ctx.project_dir / "modals").mkdir(exist_ok=True)
                    (ctx.project_dir / "styles.css").write_text("body { background: #f3f5f8; }", encoding="utf-8")
                    (ctx.project_dir / "state.js").write_text("window.APP_STATE = { view: 'auto', rules: [] };", encoding="utf-8")
                    (ctx.project_dir / "views" / "autoScan.js").write_text(
                        "window.renderAutoScan = function() { return '<div data-pf-component=\"auto_card\">V1 Auto</div>'; };",
                        encoding="utf-8",
                    )
                    (ctx.project_dir / "modals" / "ruleEditor.js").write_text(
                        "window.RULE_MODAL_VER = 'V1_MODAL';",
                        encoding="utf-8",
                    )
                    (ctx.project_dir / "index.html").write_text(
                        "<!DOCTYPE html><html><head><title>MRI SPA</title>"
                        '<link rel="stylesheet" href="./styles.css"></head>'
                        '<body><header data-pf-component="topbar">MRI 自动方案工作站</header>'
                        '<main id="view-root"><button data-pf-component="quick_save_btn">快捷保存</button></main>'
                        '<script src="./state.js"></script>'
                        '<script src="./views/autoScan.js"></script>'
                        '<script src="./modals/ruleEditor.js"></script>'
                        "</body></html>",
                        encoding="utf-8",
                    )
                else:
                    # Verify V1 modular src/ was restored intact into workdir!
                    assert (ctx.project_dir / "views" / "autoScan.js").is_file()
                    assert (ctx.project_dir / "modals" / "ruleEditor.js").read_text(encoding="utf-8") == "window.RULE_MODAL_VER = 'V1_MODAL';"
                    (ctx.project_dir / "modals" / "ruleEditor.js").write_text(
                        "window.RULE_MODAL_VER = 'V2_MODAL_UPDATED';",
                        encoding="utf-8",
                    )
                return f"sess-{turn['n']}"

        runner = ModularMockRunner()
        with patch("app.run_manager.get_agent_runner", return_value=runner):
            for prompt in ("生成 V1 主框架", "更新规则编辑弹窗为 V2"):
                r = await client.post(f"/api/projects/{pid}/runs", json={"prompt": prompt, "element_ids": []})
                assert r.status_code == 202
                for _ in range(40):
                    runs = (await client.get(f"/api/projects/{pid}/runs")).json()
                    if runs[-1]["status"] != "running":
                        break
                    await asyncio.sleep(0.05)
                assert runs[-1]["status"] == "success"

        # Verify both V1 and V2 have modular src/ snapshots on NAS
        v1_src = get_nas_version_src_dir("zhangsan", pid, 1, page_id=page_id)
        v2_src = get_nas_version_src_dir("zhangsan", pid, 2, page_id=page_id)
        assert (v1_src / "modals" / "ruleEditor.js").read_text(encoding="utf-8") == "window.RULE_MODAL_VER = 'V1_MODAL';"
        assert (v2_src / "modals" / "ruleEditor.js").read_text(encoding="utf-8") == "window.RULE_MODAL_VER = 'V2_MODAL_UPDATED';"

        # Verify rollback to V1 restores V1 modular src/ cleanly
        workdir = sync_baseline_to_workdir("zhangsan", pid, 1, page_id=page_id)
        assert (workdir / "modals" / "ruleEditor.js").read_text(encoding="utf-8") == "window.RULE_MODAL_VER = 'V1_MODAL';"

        # Verify visual-patch on V2 preserves V3 modular src/ + writes visual_overrides.js!
        vp = await client.post(
            f"/api/projects/{pid}/versions/2/visual-patch",
            json={
                "patches": [
                    {"pf_id": "pf_dyn_1", "component_name": "quick_save_btn", "dx": 12, "dy": -4, "text": "快速保存规则"}
                ],
                "summary": "微调快捷保存按钮",
            },
        )
        assert vp.status_code == 200
        assert vp.json()["version"]["version_num"] == 3

        v3_src = get_nas_version_src_dir("zhangsan", pid, 3, page_id=page_id)
        assert (v3_src / "views" / "autoScan.js").is_file()
        assert (v3_src / "modals" / "ruleEditor.js").read_text(encoding="utf-8") == "window.RULE_MODAL_VER = 'V2_MODAL_UPDATED';"
        assert (v3_src / "visual_overrides.js").is_file()
        assert "quick_save_btn" in (v3_src / "visual_overrides.js").read_text(encoding="utf-8")
        assert "visual_overrides.js" in (v3_src / "index.html").read_text(encoding="utf-8")
    finally:
        await client.aclose()
