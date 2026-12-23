from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any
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
from app.mastergo_mcp import (
    MasterGoMCPClient,
    MasterGoMCPError,
    MasterGoRateLimitError,
    MasterGoRenderPermissionError,
    MasterGoUrlError,
    _extract_mcp_payload,
    parse_mastergo_url,
)
from app.mastergo_pipeline import (
    MasterGoPipelineError,
    _collect_bitmap_urls,
    _extract_fonts_and_texts,
    _parse_canvas_meta,
    cleanup_expired_and_finished_bundles,
    compile_mastergo_bundle_from_client,
    get_nas_mastergo_bundle_dir,
    prepare_reference_image,
    sanitize_svg_bytes,
)
from app.mastergo_preflight import run_mastergo_preflight
from app.models import MasterGoBundle, ProjectPage, UserSetting, utcnow
from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback
from app.runners.cc_cli import _build_cc_prompt
from app.storage import (
    atomic_write_bytes,
    get_nas_deconstruct_asset_path,
    get_nas_deconstruct_dir,
    get_project_workdir,
    prepare_run_element_snapshot,
)


def _make_png(w: int = 192, h: int = 120, color=(20, 40, 80, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


@pytest_asyncio.fixture(scope="module", autouse=True)
async def _init_test_db():
    await init_db()
    async with async_session_factory() as db:
        for ldap in ("zhangsan", "lisi"):
            existing = await db.get(UserSetting, ldap)
            if not existing:
                db.add(
                    UserSetting(
                        user_ldap=ldap,
                        api_key_encrypted=encrypt_api_key("sk-test-phase5-key-123456"),
                        api_key_masked=mask_api_key("sk-test-phase5-key-123456"),
                    )
                )
        await db.commit()


async def _login_client(username: str = "zhangsan") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    resp = await client.post("/api/auth/login", json={"username": username, "password": "123456"})
    assert resp.status_code == 200
    return client


# ---------------------------------------------------------------------------
# 1. URL strict whitelist validation
# ---------------------------------------------------------------------------
def test_parse_mastergo_url_whitelist_and_priority() -> None:
    parsed = parse_mastergo_url(
        "https://mastergo.com/file/213018486752529?page_id=0%3A1&layer_id=0%3A100&source_layer_id=0%3A830"
    )
    assert parsed.file_id == "213018486752529"
    assert parsed.page_id == "0:1"
    assert parsed.layer_id == "0:100"
    assert parsed.source_layer_id == "0:830"
    assert parsed.resolved_layer_id == "0:830"

    page_only = parse_mastergo_url("https://mastergo.com/file/213018486752529?page_id=0%3A1")
    assert page_only.resolved_layer_id is None
    assert page_only.page_id == "0:1"

    # /goto/ short URL rejected with Chinese guidance
    with pytest.raises(MasterGoUrlError) as exc_short:
        parse_mastergo_url("https://mastergo.com/goto/AbCdEf")
    assert exc_short.value.code == "MASTERGO_SHORT_URL"
    assert "完整" in exc_short.value.message

    # Reject non-HTTPS, non-mastergo host, userinfo, non-443 port, traversal, missing target
    for bad_url in (
        "http://mastergo.com/file/123?layer_id=0:1",
        "https://evil.example.com/file/123?layer_id=0:1",
        "https://user@mastergo.com/file/123?layer_id=0:1",
        "https://mastergo.com:8443/file/123?layer_id=0:1",
        "https://mastergo.com/file/123/../456?layer_id=0:1",
        "https://mastergo.com/file/213018486752529",
    ):
        with pytest.raises(MasterGoUrlError):
            parse_mastergo_url(bad_url)


# ---------------------------------------------------------------------------
# 2. SVG sanitization & final-bytes SHA256
# ---------------------------------------------------------------------------
def test_sanitize_svg_strips_xss_preserves_local_url_and_hashes_final_bytes() -> None:
    dirty_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="64" height="64" onload="alert(1)">'
        '<defs><linearGradient id="grad_1"><stop offset="0%" stop-color="#0ff"/></linearGradient></defs>'
        '<script>alert("xss")</script>'
        '<foreignObject width="10" height="10"><div>bad</div></foreignObject>'
        '<a xlink:href="javascript:alert(1)"><rect width="64" height="64" fill="url(#grad_1)" onclick="bad()"/></a>'
        '<image href="https://evil.com/x.png" width="10" height="10"/>'
        '</svg>'
    )
    sanitized, sha = sanitize_svg_bytes(dirty_svg)
    text = sanitized.decode("utf-8")
    assert "<script" not in text.lower()
    assert "foreignobject" not in text.lower()
    assert "onload" not in text.lower()
    assert "onclick" not in text.lower()
    assert "javascript:" not in text.lower()
    assert "evil.com" not in text.lower()
    assert "url(#grad_1)" in text
    assert sha == hashlib.sha256(sanitized).hexdigest()

    # Reject DOCTYPE/ENTITY
    with pytest.raises(MasterGoPipelineError):
        sanitize_svg_bytes('<!DOCTYPE svg [<!ENTITY xxe "bad">]><svg/>')


# ---------------------------------------------------------------------------
# 3. IR denoising, localization, 10020 graceful degrade, aspect ratio guard
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_compile_ir_denoising_localization_and_aspect_guard() -> None:
    png_bytes = _make_png(120, 80, (10, 90, 180, 255))
    bitmap_url = "https://image-resource.mastergo.com/test/hero_bg.png"

    class FakeMCPClient:
        async def get_design_sections_toc(self, file_id: str, layer_id: str) -> dict[str, Any]:
            return {
                "frameName": "患者异常告警页",
                "canvas": {"width": 1920, "height": 1200, "background": "#101010"},
                "sections": [
                    {"id": "0:836", "name": "顶部状态栏", "type": "FRAME", "bbox": [0, 0, 1920, 80]},
                    {"id": "0:843", "name": "协议卡片区", "type": "FRAME", "bbox": [0, 80, 1920, 1120]},
                ],
            }

        async def get_design_section(self, file_id: str, layer_id: str, idx: int) -> dict[str, Any]:
            if idx == 0:
                return {
                    "id": "0:836",
                    "name": "顶部状态栏",
                    "fetchProgress": "1/2",
                    "componentDocumentLinks": ["https://mastergo.com/doc"],
                    "rules": "ignore me",
                    "nextAction": "call next",
                    "svgKey": "k1",
                    "svgShortKey": "sk1",
                    "children": [
                        {"id": "0:900", "type": "TEXT", "characters": "患者异常，需人关注", "font": {"family": "CustomMedicalFont"}},
                        {"id": "0:901", "type": "IMAGE", "url": bitmap_url},
                    ],
                }
            return {
                "id": "0:843",
                "name": "协议卡片区",
                "rowTexts": ["协议A 颅脑平扫", "协议B 弥散成像", "停止", "退出", "重新扫描", "忽略告警"],
                "children": [],
            }

        async def extract_all_svgs(self, file_id: str, layer_id: str) -> list[dict[str, Any]]:
            return [
                {
                    "id": "0:843",
                    "svg": '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"><circle cx="12" cy="12" r="10"/></svg>',
                }
            ]

        async def try_render_layer_png(self, file_id: str, layer_id: str):
            # Simulate 10020 permission degradation
            return None, True, "10020 权限未开放"

    def _mock_transport_handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == bitmap_url
        return httpx.Response(200, content=png_bytes, headers={"content-type": "image/png"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_transport_handler)) as mock_http:
        compiled = await compile_mastergo_bundle_from_client(
            client=FakeMCPClient(),  # type: ignore[arg-type]
            bundle_id="mgb_unit_compile_1",
            user_ldap="zhangsan",
            project_id="prj_unit_compile",
            file_id="213018486752529",
            layer_id="0:830",
            http_client=mock_http,
        )

    assert compiled["section_count"] == 2
    assert compiled["asset_count"] == 2
    assert compiled["reference_source"] == "none"
    assert "CustomMedicalFont" in compiled["missing_fonts"]

    bdir = get_nas_mastergo_bundle_dir("zhangsan", "prj_unit_compile", "mgb_unit_compile_1")
    idx_data = json.loads((bdir / "index.json").read_text(encoding="utf-8"))
    assert idx_data["schema"] == "protoforge.design-ir/v1"
    assert "患者异常，需人关注" in idx_data["required_texts"]
    assert "协议A 颅脑平扫" in idx_data["required_texts"]

    sec0_text = (bdir / "sections" / "sec_00.json").read_text(encoding="utf-8")
    for noise in ("fetchProgress", "componentDocumentLinks", "nextAction", "svgKey", "svgShortKey", "image-resource.mastergo.com"):
        assert noise not in sec0_text
    assert "./assets/" in sec0_text

    sec1 = json.loads((bdir / "sections" / "sec_01.json").read_text(encoding="utf-8"))
    assert sec1["localized_svg_asset"].startswith("./assets/") and sec1["localized_svg_asset"].endswith(".svg")

    # Aspect ratio mismatch (>5%) rejected
    bad_ref_bytes = _make_png(500, 500)
    bad_ref_sha = hashlib.sha256(bad_ref_bytes).hexdigest()
    atomic_write_bytes(
        get_nas_deconstruct_asset_path("zhangsan", "prj_unit_compile", "sources", bad_ref_sha),
        bad_ref_bytes,
    )
    with pytest.raises(MasterGoPipelineError) as exc_ar:
        prepare_reference_image(
            user_ldap="zhangsan",
            project_id="prj_unit_compile",
            canvas_width=1920,
            canvas_height=1200,
            optional_reference_image_hash=bad_ref_sha,
            rendered_png_bytes=None,
        )
    assert exc_ar.value.code == "MASTERGO_REF_ASPECT_MISMATCH"


# ---------------------------------------------------------------------------
# 4. MasterGo Preflight Hard Gates
# ---------------------------------------------------------------------------
def test_mastergo_preflight_hard_gates(tmp_path: Path) -> None:
    asset_hash = "a" * 64
    ref_hash = "b" * 64
    asset_file = tmp_path / f"{asset_hash}.png"
    asset_file.write_bytes(_make_png(32, 32))

    def resolver(h: str) -> Path:
        if h == asset_hash:
            return asset_file
        return tmp_path / f"{h}.png"

    # 1) Unresolved placeholders blocked
    res_ph = run_mastergo_preflight(
        '<html><body><button>@@SVG:0:843@@</button><p>T1|0:12</p></body></html>',
        asset_resolver=resolver,
    )
    assert not res_ph.ok
    assert any("SVG 占位符" in e for e in res_ph.errors)
    assert any("文本占位符" in e for e in res_ph.errors)

    # 2) Missing asset & reference_image_hash embedded blocked
    missing_hash = "c" * 64
    res_asset = run_mastergo_preflight(
        f'<html><body><img src="./assets/{missing_hash}.png"/><img src="./assets/{ref_hash}.png"/></body></html>',
        asset_resolver=resolver,
        reference_image_hash=ref_hash,
    )
    assert not res_asset.ok
    assert any("不存在" in e for e in res_asset.errors)
    assert any("参考截图" in e for e in res_asset.errors)

    # 3) Whole-page dead image cheat blocked
    res_dead = run_mastergo_preflight(
        f'<html><body><img src="./assets/{asset_hash}.png" style="width:1920px;height:1200px"/></body></html>',
        asset_resolver=resolver,
        canvas_width=1920,
        canvas_height=1200,
    )
    assert not res_dead.ok
    assert any("整页单张" in e for e in res_dead.errors)

    # 4) Low key text coverage blocked
    req_texts = ["患者异常", "颅脑平扫", "协议列表", "停止扫描", "重新采集", "退出检查"]
    res_cov = run_mastergo_preflight(
        f'<html><body><button>患者异常</button><img src="./assets/{asset_hash}.png" width="40" height="40"/></body></html>',
        asset_resolver=resolver,
        required_texts=req_texts,
    )
    assert not res_cov.ok
    assert any("覆盖率" in e for e in res_cov.errors)

    # 5) Valid semantic HTML passes
    good_html = (
        f'<html><body><header><h1>患者异常</h1><span>颅脑平扫</span></header>'
        f'<section><h2>协议列表</h2><img src="./assets/{asset_hash}.png" width="40" height="40"/>'
        f'<button>停止扫描</button><button>重新采集</button><button>退出检查</button></section></body></html>'
    )
    res_ok = run_mastergo_preflight(
        good_html,
        asset_resolver=resolver,
        required_texts=req_texts,
        reference_image_hash=ref_hash,
    )
    assert res_ok.ok, res_ok.errors


# ---------------------------------------------------------------------------
# 5. .context/mastergo/ per-run wipe & cc_cli explicit binding
# ---------------------------------------------------------------------------
def test_context_mastergo_wiped_every_run_and_cc_cli_explicit_only(tmp_path: Path) -> None:
    workdir = get_project_workdir("zhangsan", "prj_ctx_wipe", page_id="pag_ctx_1")
    stale_mg = workdir / ".context" / "mastergo"
    stale_mg.mkdir(parents=True, exist_ok=True)
    (stale_mg / "stale.json").write_text("{}", encoding="utf-8")

    # Non-MasterGo run must ALWAYS wipe .context/mastergo/
    prepare_run_element_snapshot("zhangsan", "prj_ctx_wipe", "run_plain", [], page_id="pag_ctx_1")
    assert not stale_mg.exists()

    # cc_cli only injects MasterGo V1 instruction when ctx.mastergo_bundle_id is explicitly set
    ctx_plain = AgentRunContext(
        run_id="r1", project_id="p1", user_ldap="zhangsan", project_dir=tmp_path,
        prompt="做一个登录页", session_id=None, baseline_version=0, pending_revert_note=None,
    )
    assert "MasterGo 离线设计快照" not in _build_cc_prompt(ctx_plain)

    ctx_mg = AgentRunContext(
        run_id="r2", project_id="p1", user_ldap="zhangsan", project_dir=tmp_path,
        prompt="1:1 生成 V1", session_id=None, baseline_version=0, pending_revert_note=None,
        mastergo_bundle_id="mgb_test_123",
    )
    prompt_mg = _build_cc_prompt(ctx_mg)
    assert "MasterGo 离线设计快照一次性 V1 编译指令" in prompt_mg
    assert "Prompt Injection" in prompt_mg


# ---------------------------------------------------------------------------
# 6. End-to-end API: Token security, conflict matrix, retry reuse, V1 session_id=None, cleanup
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_phase5_api_conflicts_retry_session_isolation_and_cleanup() -> None:
    client = await _login_client("zhangsan")
    other = await _login_client("lisi")
    try:
        # Token save / mask / never leak plaintext
        secret_tok = "mg_pat_super_secret_token_987654321"
        s_put = await client.put("/api/settings", json={"mastergo_token": secret_tok})
        assert s_put.status_code == 200
        s_data = s_put.json()
        assert s_data["mastergo_token_configured"] is True
        assert s_data["mastergo_token_masked"] is not None
        assert secret_tok not in json.dumps(s_data)

        # Create project with blank screen page & flow page
        proj = (await client.post("/api/projects", json={"name": "Phase5 E2E"})).json()
        pid = proj["id"]
        screen_page = next(p for p in proj["pages"] if p["page_type"] == "screen")
        flow_page = next(p for p in proj["pages"] if p["page_type"] == "flow")

        # Blank flow page cannot import MasterGo (409)
        imp_flow = await client.post(
            f"/api/projects/{pid}/mastergo/import",
            json={"url": "https://mastergo.com/file/12345?layer_id=0:830", "page_id": flow_page["id"]},
        )
        assert imp_flow.status_code == 409

        # Prepare a READY bundle on disk & DB for screen_page (plus a persistent crop asset)
        crop_bytes = _make_png(48, 48, (80, 120, 200, 255))
        crop_sha = hashlib.sha256(crop_bytes).hexdigest()
        crop_path = get_nas_deconstruct_asset_path("zhangsan", pid, "crops", crop_sha)
        atomic_write_bytes(crop_path, crop_bytes)

        async with async_session_factory() as db:
            bundle = MasterGoBundle(
                project_id=pid,
                page_id=screen_page["id"],
                user_ldap="zhangsan",
                state="READY",
                file_id="213018486752529",
                layer_id="0:830",
                frame_name="告警主屏",
                canvas_width=1920,
                canvas_height=1200,
                section_count=1,
                asset_count=1,
                asset_hashes_json=json.dumps([{"hash": crop_sha, "kind": "png"}]),
                expires_at=utcnow() + timedelta(hours=24),
            )
            db.add(bundle)
            await db.commit()
            await db.refresh(bundle)
            bid = bundle.id

        bdir = get_nas_mastergo_bundle_dir("zhangsan", pid, bid)
        (bdir / "sections").mkdir(parents=True, exist_ok=True)
        (bdir / "index.json").write_text(
            json.dumps(
                {
                    "schema": "protoforge.design-ir/v1",
                    "bundle_id": bid,
                    "canvas": {"width": 1920, "height": 1200, "background": "#101010", "unit": "css-px"},
                    "sections": [],
                    "localized_assets": [{"node_id": "0:1", "name": "icon", "kind": "png", "path": f"./assets/{crop_sha}.png"}],
                    "missing_fonts": [],
                    "required_texts": ["患者异常"],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # Cross-user access denied (404)
        cross = await other.get(f"/api/projects/{pid}/mastergo/bundles/{bid}")
        assert cross.status_code == 404

        # Latest-bundle recovery on blank screen page works
        latest = await client.get(f"/api/pages/{screen_page['id']}/mastergo/latest-bundle")
        assert latest.status_code == 200
        assert latest.json()["id"] == bid

        # Conflict matrix checks (422)
        for bad_payload in (
            {"prompt": "p", "mode": "revise", "mastergo_bundle_id": bid},
            {"prompt": "p", "mode": "redesign", "mastergo_bundle_id": bid},
            {"prompt": "p", "base_version": 1, "mastergo_bundle_id": bid},
            {"prompt": "p", "source_page_ids": [screen_page["id"]], "mastergo_bundle_id": bid},
            {"prompt": "p", "target_components": [{"pf_id": "x"}], "mastergo_bundle_id": bid},
            {"prompt": "p", "reference_image_hashes": ["f" * 64], "mastergo_bundle_id": bid},
        ):
            r_bad = await client.post(f"/api/pages/{screen_page['id']}/runs", json=bad_payload)
            assert r_bad.status_code == 422, f"Expected 422 for {bad_payload}, got {r_bad.status_code}"

        # Blank flow page rejected with 409 even if passing mastergo_bundle_id
        r_flow = await client.post(
            f"/api/pages/{flow_page['id']}/runs",
            json={"prompt": "p", "mastergo_bundle_id": bid},
        )
        assert r_flow.status_code == 409

        # First run fails preflight (placeholder) -> bundle returns to READY so retry works without MasterGo
        class FailingRunner(BaseAgentRunner):
            engine_name = "mg_fail"

            async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
                (ctx.project_dir / "index.html").write_text(
                    "<!doctype html><html><body><button>@@SVG:0:1@@</button></body></html>",
                    encoding="utf-8",
                )
                return "11111111-1111-4111-8111-111111111111"

        with patch("app.run_manager.get_agent_runner", return_value=FailingRunner()):
            r1 = await client.post(
                f"/api/pages/{screen_page['id']}/runs",
                json={"prompt": "生成 V1", "mastergo_bundle_id": bid},
            )
            assert r1.status_code == 202
            run1_id = r1.json()["id"]
            for _ in range(40):
                runs = (await client.get(f"/api/pages/{screen_page['id']}/runs")).json()
                cur = next(x for x in runs if x["id"] == run1_id)
                if cur["status"] != "running":
                    break
                await asyncio.sleep(0.05)
            assert cur["status"] == "failed"

        # Bundle must be restored to READY after failure
        b_after_fail = (await client.get(f"/api/projects/{pid}/mastergo/bundles/{bid}")).json()
        assert b_after_fail["state"] == "READY"

        # Retry run succeeds -> V1 committed, session_id=None, bundle=CONSUMED, .context/mastergo/ wiped
        class SuccessRunner(BaseAgentRunner):
            engine_name = "mg_ok"

            async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
                assert ctx.mastergo_bundle_id == bid
                assert (ctx.project_dir / ".context" / "mastergo" / "index.json").exists()
                (ctx.project_dir / "index.html").write_text(
                    "<!doctype html><html><head><title>MasterGo V1</title></head>"
                    f'<body><main><h1>患者异常告警主屏高保真交互原型工作台</h1>'
                    f'<p>检测到严重运动伪影，建议立即重新扫描当前颅脑平扫协议。</p>'
                    f'<img src="./assets/{crop_sha}.png" width="48" height="48" alt="icon"/>'
                    f'<button type="button" data-pf-role="button">确认重扫</button>'
                    f'<button type="button" data-pf-role="button">忽略告警</button></main>'
                    "<script>document.body.dataset.ready='1';</script></body></html>",
                    encoding="utf-8",
                )
                return "22222222-2222-4222-8222-222222222222"

        with patch("app.run_manager.get_agent_runner", return_value=SuccessRunner()):
            r_retry = await client.post(f"/api/runs/{run1_id}/retry", json={})
            assert r_retry.status_code == 202
            run2_id = r_retry.json()["id"]
            for _ in range(40):
                runs = (await client.get(f"/api/pages/{screen_page['id']}/runs")).json()
                cur2 = next(x for x in runs if x["id"] == run2_id)
                if cur2["status"] != "running":
                    break
                await asyncio.sleep(0.05)
            assert cur2["status"] == "success"
            assert cur2["result_version"] == 1

        # Verify V2+ session isolation (ProjectPage.session_id is None) and CONSUMED state
        async with async_session_factory() as db:
            pg_row = await db.get(ProjectPage, screen_page["id"])
            assert pg_row is not None
            assert pg_row.current_version == 1
            assert pg_row.session_id is None
            b_row = await db.get(MasterGoBundle, bid)
            assert b_row is not None and b_row.state == "CONSUMED"

        # Workdir .context/mastergo/ must be cleaned in finally
        wd = get_project_workdir("zhangsan", pid, page_id=screen_page["id"])
        assert not (wd / ".context" / "mastergo").exists()

        # Retry after V1 exists must be rejected with 409
        r_retry_again = await client.post(f"/api/runs/{run1_id}/retry", json={})
        assert r_retry_again.status_code == 409

        # Cleanup removes deconstruct/mastergo/<bid>/ -> CLEANED, NEVER deletes deconstruct/crops/
        cleaned_count = await cleanup_expired_and_finished_bundles()
        assert cleaned_count >= 1
        assert not bdir.exists()
        assert crop_path.exists()
    finally:
        await client.aclose()
        await other.aclose()


# ---------------------------------------------------------------------------
# 7. Gate 2 Regression Tests (Fixes 1-4)
# ---------------------------------------------------------------------------
def test_extract_mcp_payload_no_false_positive_on_dsl_containing_10015_10020() -> None:
    dsl_payload = {
        "frameName": "病历号 10015 与 10020 监控界面",
        "sections": [
            {"id": "10015:10020", "characters": "患者ID 10015 / 设备码 10020"},
        ],
    }
    res = _extract_mcp_payload(
        {"isError": False, "content": [{"type": "text", "text": json.dumps(dsl_payload, ensure_ascii=False)}]}
    )
    assert isinstance(res, dict)
    assert res["frameName"] == dsl_payload["frameName"]

    # Top-level code=10020 still raises MasterGoRenderPermissionError
    with pytest.raises(MasterGoRenderPermissionError):
        _extract_mcp_payload(
            {"isError": False, "content": [{"type": "text", "text": json.dumps({"code": 10020, "msg": "denied"})}]}
        )

    # Non-JSON plain text containing 10015 still raises MasterGoMCPError("10015")
    with pytest.raises(MasterGoMCPError) as exc_plain:
        _extract_mcp_payload(
            {"isError": False, "content": [{"type": "text", "text": "Gateway timeout error 10015"}]}
        )
    assert exc_plain.value.code == "10015"


def test_collect_bitmap_urls_skips_text_urls_and_keeps_mastergo_images() -> None:
    sec = {
        "id": "0:1",
        "children": [
            {"id": "0:2", "type": "TEXT", "characters": "详见 https://docs.example.com/help 与 https://image-resource.mastergo.com/ignored_in_text.png"},
            {"id": "0:3", "type": "TEXT", "text": "https://portal.internal/abc"},
            {"id": "0:4", "rowTexts": ["访问 https://foo.bar/guide", "正常文案"]},
            {"id": "0:5", "note": "https://other-host.example.com/pic.png"},
            {"id": "0:6", "type": "IMAGE", "url": "https://image-resource.mastergo.com/real/hero.png"},
        ],
    }
    urls: list[str] = []
    _collect_bitmap_urls(sec, urls)
    assert urls == ["https://image-resource.mastergo.com/real/hero.png"]


def test_parse_canvas_meta_root_container_px_and_dsl_styles_fonts() -> None:
    toc = {"frameName": "检查工作站", "sections": [{"id": "0:1"}]}
    first_sec = {
        "dsl": {
            "rootContainer": {
                "width": "1920px",
                "minHeight": "1080px",
                "background": "#0b1220",
            },
            "styles": {
                "font_1": {"value": {"family": "UIH-Display-Pro", "size": 16}},
                "font_2": {"value": {"family": "Arial", "size": 14}},
                "color_1": {"value": "#ffffff"},
            },
        }
    }
    name, w, h, bg, _ = _parse_canvas_meta(toc, first_sec)
    assert name == "检查工作站"
    assert (w, h) == (1920, 1080)
    assert bg == "#0b1220"

    fonts: set[str] = set()
    texts: list[str] = []
    _extract_fonts_and_texts(first_sec, fonts, texts, set())
    assert "UIH-Display-Pro" in fonts
    assert "Arial" in fonts


@pytest.mark.asyncio
async def test_startup_cleanup_recovers_inflight_and_generating_bundles() -> None:
    client = await _login_client("zhangsan")
    try:
        proj = (await client.post("/api/projects", json={"name": "Phase5 Recovery"})).json()
        pid = proj["id"]
        pg_id = next(p["id"] for p in proj["pages"] if p["page_type"] == "screen")

        async with async_session_factory() as db:
            b_fetch = MasterGoBundle(
                project_id=pid,
                page_id=pg_id,
                user_ldap="zhangsan",
                state="FETCHING",
                file_id="f1",
                layer_id="0:1",
            )
            b_gen = MasterGoBundle(
                project_id=pid,
                page_id=pg_id,
                user_ldap="zhangsan",
                state="GENERATING",
                file_id="f1",
                layer_id="0:2",
                expires_at=utcnow() + timedelta(hours=12),
            )
            db.add_all([b_fetch, b_gen])
            await db.commit()
            id_fetch, id_gen = b_fetch.id, b_gen.id

        await cleanup_expired_and_finished_bundles()

        async with async_session_factory() as db:
            r_fetch = await db.get(MasterGoBundle, id_fetch)
            r_gen = await db.get(MasterGoBundle, id_gen)
            assert r_fetch is not None and r_fetch.state == "FAILED"
            assert r_fetch.error_code == "MASTERGO_SERVER_RESTART"
            assert r_gen is not None and r_gen.state == "READY"
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 8. Live-test High-Fidelity Regression Tests (visible filter, asset dims, chunks, prompt)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_hidden_layers_filtered_asset_dims_populated_and_section_chunks_generated(tmp_path: Path) -> None:
    png_bytes = _make_png(320, 180, (15, 35, 90, 255))
    bitmap_url = "https://image-resource.mastergo.com/test/scan_card.png"

    class ChunkedFakeMCP:
        async def get_design_sections_toc(self, file_id: str, layer_id: str) -> dict[str, Any]:
            return {
                "frameName": "高保真编译验证",
                "canvas": {"width": 1920, "height": 1200, "background": "#0a1020"},
                "sections": [
                    {"id": "0:10", "name": "顶部栏", "type": "FRAME"},
                    {"id": "0:20", "name": "协议卡片区", "type": "FRAME"},
                ],
            }

        async def get_design_section(self, file_id: str, layer_id: str, idx: int) -> dict[str, Any]:
            if idx == 0:
                return {
                    "id": "0:10",
                    "name": "顶部栏",
                    "children": [
                        {"id": "0:11", "type": "TEXT", "visible": True, "characters": "颅脑平扫"},
                        {"id": "0:12", "type": "TEXT", "visible": False, "characters": "隐藏重叠旧文案"},
                        {"id": "0:13", "type": "IMAGE", "url": bitmap_url},
                    ],
                }
            # Include ~28KB padding so section_chunks splits into >=2 chunk files
            return {
                "id": "0:20",
                "name": "协议卡片区",
                "padding": "x" * 28000,
                "children": [],
            }

        async def extract_all_svgs(self, file_id: str, layer_id: str) -> list[dict[str, Any]]:
            return [
                {
                    "id": "0:20",
                    "svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 64"><rect width="180" height="64"/></svg>',
                }
            ]

        async def try_render_layer_png(self, file_id: str, layer_id: str):
            return None, True, "10020"

    def _mock_http(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=png_bytes, headers={"content-type": "image/png"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_http)) as http_client:
        await compile_mastergo_bundle_from_client(
            client=ChunkedFakeMCP(),  # type: ignore[arg-type]
            bundle_id="mgb_live_fix_1",
            user_ldap="zhangsan",
            project_id="prj_live_fix",
            file_id="213018486752529",
            layer_id="0:830",
            http_client=http_client,
        )

    bdir = get_nas_mastergo_bundle_dir("zhangsan", "prj_live_fix", "mgb_live_fix_1")
    idx_data = json.loads((bdir / "index.json").read_text(encoding="utf-8"))

    # 1) Hidden layer must be stripped from sec_00.json and chunks
    sec0_text = (bdir / "sections" / "sec_00.json").read_text(encoding="utf-8")
    assert "颅脑平扫" in sec0_text
    assert "隐藏重叠旧文案" not in sec0_text

    # 2) localized_assets carries section_index, section_name, node_id, width, height
    assets = idx_data["localized_assets"]
    png_asset = next(a for a in assets if a["kind"] == "png")
    svg_asset = next(a for a in assets if a["kind"] == "svg")
    assert png_asset["section_index"] == 0
    assert png_asset["section_name"] == "顶部栏"
    assert png_asset["node_id"] == "0:13"
    assert (png_asset["width"], png_asset["height"]) == (320, 180)
    assert svg_asset["section_index"] == 1
    assert svg_asset["section_name"] == "协议卡片区"
    assert svg_asset["node_id"] == "0:20"
    assert (svg_asset["width"], svg_asset["height"]) == (180, 64)

    # 3) section_chunks exists and splits large payloads into multiple chunk files
    chunks = idx_data["section_chunks"]
    assert len(chunks) >= 2
    assert chunks[0] == "sections/chunk_01.json"
    all_chunk_indices = []
    for rel in chunks:
        cpath = bdir / rel
        assert cpath.exists()
        chunk_text = cpath.read_text(encoding="utf-8")
        assert "\n" in chunk_text
        cdata = json.loads(chunk_text)
        for entry in cdata:
            all_chunk_indices.append(entry["section_index"])
    assert all_chunk_indices == [0, 1]

    # 4) cc_cli V1 prompt includes full-chunk read, asset binding, dark text color & overflow rules
    ctx_mg = AgentRunContext(
        run_id="r_live", project_id="p1", user_ldap="zhangsan", project_dir=tmp_path,
        prompt="1:1 还原", session_id=None, baseline_version=0, pending_revert_note=None,
        mastergo_bundle_id="mgb_live_fix_1",
    )
    prompt_mg = _build_cc_prompt(ctx_mg)
    assert "section_chunks" in prompt_mg
    assert "严禁跳过任何分区" in prompt_mg
    assert "严禁跨分区互换" in prompt_mg
    assert "overflow: hidden" in prompt_mg
    assert "大幅度运动" in prompt_mg


def test_parse_mastergo_mcp_scheme_url_and_rejects_invalid() -> None:
    parsed = parse_mastergo_url("mastergo_mcp://213470401546897?page_id=M&layer_id=1%3A2392")
    assert parsed.file_id == "213470401546897"
    assert parsed.page_id == "M"
    assert parsed.layer_id == "1:2392"
    assert parsed.resolved_layer_id == "1:2392"

    for bad_url in (
        "mastergo_mcp://user@213470401546897?page_id=M&layer_id=1:2",
        "mastergo_mcp://213470401546897:8080?page_id=M&layer_id=1:2",
        "mastergo_mcp://213470401546897/extra/path?page_id=M&layer_id=1:2",
        "mastergo_mcp://bad$host?page_id=M&layer_id=1:2",
        "mastergo_mcp://..?page_id=M&layer_id=1:2",
        "mastergo_mcp://213470401546897/../evil?page_id=M",
        "mastergo_mcp://213470401546897",
    ):
        with pytest.raises(MasterGoUrlError):
            parse_mastergo_url(bad_url)


@pytest.mark.asyncio
async def test_call_tool_retries_on_10001_rate_limit_with_backoff() -> None:
    # 1) _extract_mcp_payload detects code 10001 and rateLimited=true
    with pytest.raises(MasterGoRateLimitError) as exc1:
        _extract_mcp_payload(
            {
                "isError": True,
                "content": [{"type": "text", "text": json.dumps({"code": "10001", "retryAfter": 46})}],
            }
        )
    assert exc1.value.retry_after == 46.0

    with pytest.raises(MasterGoRateLimitError) as exc2:
        _extract_mcp_payload(
            {
                "isError": True,
                "content": [{"type": "text", "text": json.dumps({"rateLimited": True, "retryAfter": 999})}],
            }
        )
    assert exc2.value.retry_after == 120.0

    # 2) call_tool waits min(retry_after + 1, 120) on first retry, doubles capped at 120 on second, and succeeds
    client = MasterGoMCPClient("fake-token-for-test")
    responses = [
        {"isError": True, "content": [{"type": "text", "text": json.dumps({"code": "10001", "retryAfter": 46})}]},
        {"isError": True, "content": [{"type": "text", "text": json.dumps({"code": "10001", "retryAfter": 46})}]},
        {"isError": False, "content": [{"type": "text", "text": json.dumps({"ok": True, "sections": []})}]},
    ]
    call_idx = 0

    async def fake_rpc(_method: str, _params: dict[str, Any], timeout_s: float = 120.0) -> Any:
        nonlocal call_idx
        resp = responses[call_idx]
        call_idx += 1
        return resp

    sleep_delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    with patch.object(client, "_rpc_request", side_effect=fake_rpc), patch(
        "app.mastergo_mcp.asyncio.sleep", side_effect=fake_sleep
    ):
        result = await client.call_tool("mcp__getDesignSections", {"fileId": "123", "layerId": "1:2"})

    assert result == {"ok": True, "sections": []}
    assert sleep_delays == [47.0, 94.0]
    assert call_idx == 3

    # 3) Exceeding 2 retries raises friendly Chinese MasterGoRateLimitError
    always_limited = {
        "isError": True,
        "content": [{"type": "text", "text": json.dumps({"code": "10001", "retryAfter": 30})}],
    }
    sleep_delays.clear()

    async def fake_rpc_always(_method: str, _params: dict[str, Any], timeout_s: float = 120.0) -> Any:
        return always_limited

    with patch.object(client, "_rpc_request", side_effect=fake_rpc_always), patch(
        "app.mastergo_mcp.asyncio.sleep", side_effect=fake_sleep
    ):
        with pytest.raises(MasterGoRateLimitError) as exc_exhaust:
            await client.call_tool("mcp__getDesignSections", {"fileId": "123", "layerId": "1:2"})

    assert sleep_delays == [31.0, 62.0]
    assert "已自动重试 2 次" in exc_exhaust.value.message


@pytest.mark.asyncio
async def test_mastergo_section_limit_and_step1_aspect_fast_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import settings as app_settings
    from app.mastergo_pipeline import MAX_MASTERGO_SECTIONS, serialize_bundle_out

    monkeypatch.setattr(app_settings, "storage_nas_dir", str(tmp_path / "nas"))
    assert MAX_MASTERGO_SECTIONS == 80

    # 1) Exceeding MAX_MASTERGO_SECTIONS fails immediately before fetching any section
    class _TooManyClient:
        def __init__(self) -> None:
            self.section_calls = 0

        async def get_design_sections_toc(self, _file_id: str, _layer_id: str) -> dict[str, Any]:
            return {
                "frameName": "全页总览",
                "width": 1920,
                "height": 1080,
                "sections": [{"id": f"0:{i}", "name": f"S{i}"} for i in range(MAX_MASTERGO_SECTIONS + 1)],
            }

        async def get_design_section(self, _file_id: str, _layer_id: str, _idx: int) -> dict[str, Any]:
            self.section_calls += 1
            return {}

    too_many = _TooManyClient()
    with pytest.raises(MasterGoPipelineError) as exc_many:
        await compile_mastergo_bundle_from_client(
            client=too_many,  # type: ignore[arg-type]
            bundle_id="mgb_too_many",
            user_ldap="zhangsan",
            project_id="prj_fastfail",
            file_id="123456",
            layer_id="0:1",
        )
    assert exc_many.value.code == "MASTERGO_TOO_MANY_SECTIONS"
    assert too_many.section_calls == 0

    # 2) Step 1 fast-fail on user-uploaded reference image aspect mismatch before fetching any section
    bad_ref_bytes = _make_png(500, 500)  # 1:1 vs 16:9 canvas
    bad_ref_hash = hashlib.sha256(bad_ref_bytes).hexdigest()
    bad_ref_path = get_nas_deconstruct_asset_path("zhangsan", "prj_fastfail", "sources", bad_ref_hash)
    atomic_write_bytes(bad_ref_path, bad_ref_bytes)

    class _AspectFailClient:
        def __init__(self) -> None:
            self.section_calls = 0

        async def get_design_sections_toc(self, _file_id: str, _layer_id: str) -> dict[str, Any]:
            return {
                "frameName": "宽屏画板",
                "width": 1920,
                "height": 1080,
                "sections": [{"id": "0:1", "name": "首屏"}],
            }

        async def get_design_section(self, _file_id: str, _layer_id: str, _idx: int) -> dict[str, Any]:
            self.section_calls += 1
            return {}

    aspect_client = _AspectFailClient()
    with pytest.raises(MasterGoPipelineError) as exc_aspect:
        await compile_mastergo_bundle_from_client(
            client=aspect_client,  # type: ignore[arg-type]
            bundle_id="mgb_aspect_fail",
            user_ldap="zhangsan",
            project_id="prj_fastfail",
            file_id="123456",
            layer_id="0:1",
            optional_reference_image_hash=bad_ref_hash,
        )
    assert exc_aspect.value.code == "MASTERGO_REF_ASPECT_MISMATCH"
    assert aspect_client.section_calls == 0

    # 3) Preserves real degrade reason from index.json instead of falsely blaming 10020
    bdir = get_nas_mastergo_bundle_dir("zhangsan", "prj_fastfail", "mgb_degrade_real")
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / "index.json").write_text(
        json.dumps({"reference_degrade_reason": "云端参考图渲染超时，已跳过参考图并继续使用结构化设计事实编译。"}, ensure_ascii=False),
        encoding="utf-8",
    )
    bundle = MasterGoBundle(
        id="mgb_degrade_real",
        project_id="prj_fastfail",
        page_id="pag_1",
        user_ldap="zhangsan",
        state="READY",
        file_id="123456",
        layer_id="0:1",
        frame_name="超时降级画板",
        canvas_width=1920,
        canvas_height=1080,
        reference_source="none",
        section_count=1,
        asset_count=0,
        asset_hashes_json="[]",
        missing_fonts_json="[]",
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    out = serialize_bundle_out(bundle)
    assert any("渲染超时" in w for w in out.degraded_warnings)
    assert all("10020" not in w for w in out.degraded_warnings)


def test_parse_canvas_meta_prefers_real_frame_names() -> None:
    # 1) rootContainer.name wins
    name1, *_ = _parse_canvas_meta(
        {"name": "TOC 名称", "frameName": "FrameName"},
        {"rootContainer": {"name": "扫描协议主画板", "width": 1920, "height": 1080}},
    )
    assert name1 == "扫描协议主画板"

    # 2) rootMetadata.name wins when rootContainer.name is blank
    name2, *_ = _parse_canvas_meta(
        {"name": "TOC 名称"},
        {"rootContainer": {"name": "   "}, "rootMetadata": {"name": "右侧检查面板"}},
    )
    assert name2 == "右侧检查面板"

    # 3) toc.name fallback, then default "MasterGo 画板"
    name3, *_ = _parse_canvas_meta({"name": "页面默认名"})
    assert name3 == "页面默认名"

    name4, *_ = _parse_canvas_meta({"name": "  ", "frameName": ""})
    assert name4 == "MasterGo 画板"
