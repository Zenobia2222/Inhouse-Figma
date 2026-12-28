from __future__ import annotations

import io
import json
import os
import sys
import zipfile
from contextlib import aclosing
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
from PIL import Image

TEST_ROOT = Path(os.environ["STORAGE_WORK_DIR"]).parent

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.crypto import encrypt_api_key, mask_api_key
from app.database import async_session_factory, engine, init_db
from app.deconstruct import normalize_design_image
from app.harness import HarnessSettings
from app.main import app
from app.models import SharedElement, UserSetting
from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback
from app.seed_elements import seed_preset_elements
from app.storage import get_nas_deconstruct_asset_path, resolve_project_asset_image_path
from app.validator import build_offline_export_package, build_preview_html, validate_html_artifact


def _make_sample_png(width: int = 800, height: int = 600, color=(30, 64, 175, 255)) -> bytes:
    img = Image.new("RGBA", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_exif_rotated_jpeg(width: int = 400, height: int = 200) -> bytes:
    # Create a 400x200 JPEG with EXIF orientation=6 (90 deg CW -> normalized should become 200x400)
    img = Image.new("RGB", (width, height), (20, 120, 90))
    exif = img.getexif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    return buf.getvalue()


def _make_animated_webp() -> bytes:
    f1 = Image.new("RGBA", (64, 64), (255, 0, 0, 255))
    f2 = Image.new("RGBA", (64, 64), (0, 255, 0, 255))
    buf = io.BytesIO()
    f1.save(buf, format="WEBP", save_all=True, append_images=[f2], duration=100, loop=0)
    return buf.getvalue()


@pytest_asyncio.fixture(scope="module", autouse=True)
async def setup_deconstruct_env():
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


async def _login_client(username: str) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    resp = await client.post("/api/auth/login", json={"username": username, "password": "123456"})
    assert resp.status_code == 200
    return client


def test_image_normalization_security_checks():
    # 1. Fake PNG header rejected
    with pytest.raises(ValueError, match="文件头校验失败"):
        normalize_design_image(b"not a real png file content at all!!")

    # 2. Animated WebP rejected
    with pytest.raises(ValueError, match="动态 WebP"):
        normalize_design_image(_make_animated_webp())

    # 3. Extreme long screenshot (> 5:1) rejected
    with pytest.raises(ValueError, match="超长滚动截图"):
        normalize_design_image(_make_sample_png(width=400, height=2500))

    # 4. EXIF rotated JPEG normalized to transposed dimensions
    raw_sha, norm_sha, png_bytes, w, h = normalize_design_image(_make_exif_rotated_jpeg(400, 200))
    assert (w, h) == (200, 400)
    assert raw_sha != norm_sha
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.asyncio
async def test_finalize_kinds_requires_owner_and_only_sets_shared_kind_once():
    async with aclosing(await _login_client("zhangsan")) as owner, aclosing(await _login_client("lisi")) as other:
        project = await owner.post("/api/projects", json={"name": "Finalize kinds"})
        assert project.status_code == 201
        project_id = project.json()["id"]
        upload = await owner.post(
            "/api/elements/upload", files={"file": ("element.png", _make_sample_png(), "image/png")}
        )
        assert upload.status_code == 200
        element = await owner.post(
            "/api/elements", json={"name": "Pending kind", "image_hash": upload.json()["image_hash"]}
        )
        assert element.status_code == 201
        element_id = element.json()["id"]
        url = f"/api/projects/{project_id}/deconstruct/finalize-kinds"
        item = {"element_id": element_id, "element_kind": "texture"}
        payload = {"items": [item]}

        assert (await other.post(url, json=payload)).status_code == 404
        other.cookies.clear()
        assert (await other.post(url, json=payload)).status_code == 401

        first = await owner.post(url, json=payload)
        assert first.status_code == 200
        assert first.json() == {"ok": True, "finalized_ids": [element_id]}
        item["element_kind"] = "control"
        second = await owner.post(url, json=payload)
        assert second.status_code == 200
        assert second.json() == {"ok": True, "finalized_ids": []}
        async with async_session_factory() as db:
            shared = await db.get(SharedElement, element_id)
            assert shared.element_kind == "texture"
        crop = get_nas_deconstruct_asset_path("zhangsan", project_id, "crops", "0" * 64)
        overrides = crop.parent.parent / "kind_overrides.json"
        assert json.loads(overrides.read_text(encoding="utf-8")) == {element_id: "control"}


@pytest.mark.asyncio
async def test_deconstruct_end_to_end_crop_isolation_promote_and_offline_zip():
    zhangsan = await _login_client("zhangsan")
    lisi = await _login_client("lisi")
    try:
        # 1. Create project
        prj_resp = await zhangsan.post("/api/projects", json={"name": "Deconstruct E2E"})
        assert prj_resp.status_code == 201
        pid = prj_resp.json()["id"]

        # 2. Record initial shared element count
        before_elems = (await zhangsan.get("/api/elements")).json()
        initial_count = len(before_elems)

        # 3. Upload valid design PNG
        design_png = _make_sample_png(800, 600)
        up = await zhangsan.post(
            f"/api/projects/{pid}/deconstruct/image",
            files={"file": ("design.png", design_png, "image/png")},
        )
        assert up.status_code == 200
        up_data = up.json()
        source_hash = up_data["source_hash"]
        assert up_data["width"] == 800 and up_data["height"] == 600

        # 4. IDOR protection: lisi cannot access zhangsan's project assets or crop
        idor_get = await lisi.get(f"/api/projects/{pid}/deconstruct/assets/sources/{source_hash}.png")
        assert idor_get.status_code == 404

        # 5. Mock AI extract with malformed first output + controlled 1-shot JSON repair
        first_bad = httpx.Response(200, json={"choices": [{"message": {"content": "not valid json {"}}]})
        repaired_ok = httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "items": [
                                        {
                                            "name": "主筛选栏",
                                            "category": "状态筛选",
                                            "rect": {"x": 25, "y": 67, "w": 375, "h": 133},
                                            "appearance_desc": "白色圆角条形栏",
                                            "effect_desc": "按钮高亮",
                                            "interaction_desc": "点击切换筛选状态",
                                        }
                                    ]
                                },
                                ensure_ascii=False,
                            ),
                        }
                    }
                ]
            },
        )
        with patch("app.deconstruct._post_gateway_messages", new=AsyncMock(side_effect=[first_bad, repaired_ok])):
            ext = await zhangsan.post(
                f"/api/projects/{pid}/deconstruct/extract",
                json={"source_hash": source_hash},
            )
        assert ext.status_code == 200
        ext_data = ext.json()
        assert ext_data["repaired"] is True
        assert len(ext_data["items"]) == 1
        assert ext_data["items"][0]["name"] == "主筛选栏"

        # 6. Crop valid region -> must NOT pollute shared elements table
        crop_resp = await zhangsan.post(
            f"/api/projects/{pid}/deconstruct/crop",
            json={
                "source_hash": source_hash,
                "items": [
                    {
                        "temp_id": "cmp_1",
                        "name": "主筛选栏",
                        "category": "状态筛选",
                        "rect": {"x": 20, "y": 40, "w": 300, "h": 80},
                        "appearance_desc": "白色圆角条形栏",
                        "effect_desc": "按钮高亮",
                        "interaction_desc": "点击切换筛选状态",
                        "base_width": 300,
                        "base_height": 80,
                    }
                ],
            },
        )
        assert crop_resp.status_code == 200
        crops = crop_resp.json()["crops"]
        assert len(crops) == 1
        crop_hash = crops[0]["crop_hash"]
        assert crops[0]["width"] == 300 and crops[0]["height"] == 80
        assert crops[0]["bbox_rel"]["x_pct"] == 2.5

        # Shared elements table MUST remain untouched!
        after_crop_elems = (await zhangsan.get("/api/elements")).json()
        assert len(after_crop_elems) == initial_count

        # 7. Out-of-bounds crop rejected cleanly
        bad_crop = await zhangsan.post(
            f"/api/projects/{pid}/deconstruct/crop",
            json={
                "source_hash": source_hash,
                "items": [
                    {
                        "temp_id": "bad",
                        "name": "越界框",
                        "category": "通用控件",
                        "rect": {"x": 700, "y": 40, "w": 200, "h": 80},
                        "base_width": 200,
                        "base_height": 80,
                    }
                ],
            },
        )
        assert bad_crop.status_code == 400

        # 8. Private crop PNG accessible only to owner
        get_crop = await zhangsan.get(f"/api/projects/{pid}/deconstruct/assets/crops/{crop_hash}.png")
        assert get_crop.status_code == 200
        assert get_crop.content.startswith(b"\x89PNG\r\n\x1a\n")

        # 9. Validator + Preview + Offline ZIP seamlessly resolve project-private crop hash
        sample_html = (
            "<!DOCTYPE html><html><head><title>Crop Test</title></head>"
            f"<body><main><h1>设计稿拆解高清裁片测试工作台</h1><img src=\"./assets/{crop_hash}.png\" alt=\"filter\"></main>"
            "<script>window.__ok = true;</script></body></html>"
        )
        resolver = lambda h: resolve_project_asset_image_path("zhangsan", pid, h)
        val = validate_html_artifact(sample_html, asset_resolver=resolver)
        assert val.ok
        assert crop_hash in val.referenced_hashes

        preview = build_preview_html(val.normalized_html, val.referenced_hashes, asset_resolver=resolver)
        assert "data:image/png;base64," in preview

        zip_bytes, media_type, _ = build_offline_export_package(
            val.normalized_html, "Deconstruct E2E", 1, val.referenced_hashes, asset_resolver=resolver
        )
        assert media_type == "application/zip"
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            assert "index.html" in zf.namelist()
            assert f"assets/{crop_hash}.png" in zf.namelist()

        # 10. Explicit promote copies to shared elements pool & creates SharedElement
        promo = await zhangsan.post(
            f"/api/projects/{pid}/deconstruct/promote",
            json={
                "crop_hash": crop_hash,
                "name": "标准主筛选栏",
                "category": "状态筛选",
                "appearance_desc": "白色圆角条形栏",
                "effect_desc": "按钮高亮",
                "interaction_desc": "点击切换筛选状态",
                "base_width": 300,
                "base_height": 80,
            },
        )
        assert promo.status_code == 201
        promo_data = promo.json()
        assert promo_data["name"] == "标准主筛选栏"
        assert promo_data["base_width"] == 300
        after_promote_elems = (await zhangsan.get("/api/elements")).json()
        assert len(after_promote_elems) == initial_count + 1
    finally:
        await zhangsan.aclose()
        await lisi.aclose()


@pytest.mark.asyncio
async def test_run_with_private_assets_injects_manifest_and_exports_zip():
    zhangsan = await _login_client("zhangsan")
    try:
        prj = (await zhangsan.post("/api/projects", json={"name": "Private Asset Run"})).json()
        pid = prj["id"]
        design_png = _make_sample_png(640, 480)
        up = (
            await zhangsan.post(
                f"/api/projects/{pid}/deconstruct/image",
                files={"file": ("panel.png", design_png, "image/png")},
            )
        ).json()
        source_hash = up["source_hash"]

        crop_res = (
            await zhangsan.post(
                f"/api/projects/{pid}/deconstruct/crop",
                json={
                    "source_hash": source_hash,
                    "items": [
                        {
                            "temp_id": "c1",
                            "name": "患者扫描面板",
                            "category": "数据展示",
                            "rect": {"x": 10, "y": 10, "w": 200, "h": 150},
                            "appearance_desc": "深色扫描卡片",
                            "effect_desc": "边框高亮",
                            "interaction_desc": "点击选择扫描序列",
                            "base_width": 200,
                            "base_height": 150,
                        }
                    ],
                },
            )
        ).json()
        crop = crop_res["crops"][0]
        crop_hash = crop["crop_hash"]

        seen_manifests: list[dict] = []

        class CapturePrivateRunner(BaseAgentRunner):
            engine_name = "capture_private"

            async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
                seen_manifests.append(ctx.elements_manifest)
                await emit("thinking", "running", "读取私有图元清单", "", 10)
                (ctx.project_dir / "index.html").write_text(
                    "<!DOCTYPE html><html><head><title>P2 Run</title></head>"
                    f"<body><main><h1>患者扫描面板高保真交互原型工作台</h1><img src=\"./assets/{crop_hash}.png\"></main>"
                    "<script>document.body.dataset.ready='1';</script></body></html>",
                    encoding="utf-8",
                )
                return "mock-session-p2"

        runner = CapturePrivateRunner()
        with patch("app.run_manager.get_agent_runner", return_value=runner), patch(
            "app.run_manager.parse_harness", return_value=HarnessSettings(gen_v0_rsi_max_rounds=0)
        ):
            run_resp = await zhangsan.post(
                f"/api/projects/{pid}/runs",
                json={
                    "prompt": "按拆解的患者扫描面板生成原型",
                    "element_ids": [],
                    "private_assets": [
                        {
                            "crop_hash": crop_hash,
                            "name": "患者扫描面板",
                            "category": "数据展示",
                            "appearance_desc": "深色扫描卡片",
                            "effect_desc": "边框高亮",
                            "interaction_desc": "点击选择扫描序列",
                            "base_width": 200,
                            "base_height": 150,
                            "bbox_rel": crop["bbox_rel"],
                        }
                    ],
                    "reference_image_hash": source_hash,
                    "auto_match_elements": True,
                },
            )
            assert run_resp.status_code == 202
            _run_id = run_resp.json()["id"]
            # Wait for background task to finish
            for _ in range(40):
                detail = (await zhangsan.get(f"/api/projects/{pid}/runs")).json()[-1]
                if detail["status"] != "running":
                    break
                import asyncio
                await asyncio.sleep(0.05)
            assert detail["status"] == "success"
            assert detail["result_version"] == 1
            assert [(item["source"], item["image_hash"]) for item in detail["attached_elements"]] == [
                ("reference_design", source_hash),
                ("private_crop", crop_hash),
            ]

        # Verify manifest had both the cropped element + global reference image
        assert len(seen_manifests) == 1
        assert seen_manifests[0]["reference_image_path"] == ".context/elements/reference_design.png"
        assert seen_manifests[0]["elements"][0]["source"] == "private_crop"
        assert seen_manifests[0]["elements"][0]["interaction_desc"] == "点击选择扫描序列"

        # Verify online preview & offline export both work for private crop V1
        prev_resp = await zhangsan.get(f"/api/projects/{pid}/versions/1/preview")
        assert prev_resp.status_code == 200
        assert "data:image/png;base64," in prev_resp.text

        exp_resp = await zhangsan.get(f"/api/projects/{pid}/versions/1/export")
        assert exp_resp.status_code == 200
        assert exp_resp.headers["content-type"].startswith("application/zip")
        with zipfile.ZipFile(io.BytesIO(exp_resp.content), "r") as zf:
            assert f"assets/{crop_hash}.png" in zf.namelist()
    finally:
        await zhangsan.aclose()


@pytest.mark.asyncio
async def test_f24_clinical_presets_three_tier_variants_and_self_heal():
    import shutil
    from app.database import async_session_factory
    from app.seed_elements import seed_preset_elements
    from app.storage import get_nas_elements_dir

    zhangsan = await _login_client("zhangsan")
    try:
        all_elems = (await zhangsan.get("/api/elements")).json()
        presets = [e for e in all_elems if e["is_preset"]]
        assert len(presets) == 16

        clinical = (await zhangsan.get("/api/elements", params={"category": "临床场景"})).json()
        assert len(clinical) == 8
        for el in clinical:
            assert el["is_preset"] is True
            assert el["can_edit"] is False
            assert el["base_width"] and el["base_height"]

        # Verify 3-tier image variants on a large clinical asset (original <=4096, display <=1024, thumb <=320)
        mascot = next(e for e in clinical if e["name"] == "AI助手形象（正常）")
        for variant, max_edge in (("original", 4096), ("display", 1024), ("thumb", 320)):
            resp = await zhangsan.get(mascot["image_url"], params={"variant": variant})
            assert resp.status_code == 200
            with Image.open(io.BytesIO(resp.content)) as im:
                assert max(im.size) <= max_edge
                if variant == "thumb":
                    assert max(im.size) <= 320
                if variant == "display":
                    assert max(im.size) <= 1024

        # Simulate wiped NAS assets dir & verify startup self-healing restores all presets
        nas_dir = get_nas_elements_dir()
        shutil.rmtree(nas_dir, ignore_errors=True)
        async with async_session_factory() as db:
            await seed_preset_elements(db)

        healed = await zhangsan.get(mascot["image_url"], params={"variant": "thumb"})
        assert healed.status_code == 200
    finally:
        await zhangsan.aclose()


@pytest.mark.asyncio
async def test_f25_deconstruct_extract_auto_match_and_hallucination_filter():
    zhangsan = await _login_client("zhangsan")
    try:
        clinical = (await zhangsan.get("/api/elements", params={"category": "临床场景"})).json()
        target_el = next(e for e in clinical if e["name"] == "AI助手形象（正常）")

        prj = (await zhangsan.post("/api/projects", json={"name": "AutoMatch Test"})).json()
        pid = prj["id"]
        up = (
            await zhangsan.post(
                f"/api/projects/{pid}/deconstruct/image",
                files={"file": ("ui.png", _make_sample_png(1200, 800), "image/png")},
            )
        ).json()
        source_hash = up["source_hash"]

        mock_resp = httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "items": [
                                        {
                                            "name": "右侧AI助手",
                                            "category": "临床场景",
                                            "bbox": [960, 80, 1140, 200],
                                            "appearance_desc": "蓝色3D器灵",
                                            "effect_desc": "悬浮呼吸",
                                            "interaction_desc": "点击展开对话",
                                            "matched_element_id": target_el["id"],
                                            "match_confidence": "high",
                                            "match_reason": "外观与常态3D器灵高度一致",
                                        },
                                        {
                                            "name": "幻觉测试块",
                                            "category": "数据展示",
                                            "bbox": [60, 40, 300, 136],
                                            "appearance_desc": "深色卡片",
                                            "effect_desc": "",
                                            "interaction_desc": "",
                                            "matched_element_id": "elm_nonexistent_hallucinated_id",
                                            "match_confidence": "high",
                                            "match_reason": "胡编的ID",
                                        },
                                    ]
                                },
                                ensure_ascii=False,
                            ),
                        }
                    }
                ]
            },
        )
        mock_post = AsyncMock(return_value=mock_resp)
        with patch("app.deconstruct._post_gateway_messages", new=mock_post):
            ext = await zhangsan.post(
                f"/api/projects/{pid}/deconstruct/extract",
                json={"source_hash": source_hash},
            )
        assert ext.status_code == 200
        # Single-call verification: design draft + Contact Sheet (2 images) + catalog text
        assert mock_post.await_count == 1
        sent_body = mock_post.call_args.args[2]
        content_blocks = sent_body["messages"][-1]["content"]
        image_blocks = [b for b in content_blocks if b.get("type") == "image_url"]
        text_blocks = [b for b in content_blocks if b.get("type") == "text"]
        assert len(image_blocks) == 2  # 1) design draft + 2) shared elements Contact Sheet
        user_text = text_blocks[0]["text"]
        assert target_el["id"] in user_text
        assert "AI助手形象（正常）" in user_text

        items = ext.json()["items"]
        assert len(items) == 2
        # Absolute bbox [960, 80, 1140, 200] on 1200x800 maps 1:1
        assert items[0]["rect"] == {"x": 960, "y": 80, "w": 180, "h": 120}
        # Valid match preserved
        assert items[0]["matched_element_id"] == target_el["id"]
        assert items[0]["match_confidence"] == "high"
        assert "器灵" in items[0]["match_reason"]
        # Hallucinated ID stripped cleanly to None
        assert items[1]["matched_element_id"] is None
        assert items[1]["match_confidence"] is None
        assert items[1]["match_reason"] is None
    finally:
        await zhangsan.aclose()


@pytest.mark.asyncio
async def test_shared_canvas_instances_reach_runner_and_retry():
    """One file used as two textures and an editable control at three different positions."""
    import asyncio
    from app.harness import build_generation_prompt

    client = await _login_client("zhangsan")
    try:
        project = (await client.post("/api/projects", json={"name": "Canvas instances"})).json()
        pid = project["id"]
        page = next(p for p in project["pages"] if p["page_type"] == "screen")
        runs = f"/api/pages/{page['id']}/runs"
        img = await client.post(
            f"/api/projects/{pid}/deconstruct/image",
            files={"file": ("layout.png", _make_sample_png(800, 600), "image/png")},
        )
        elems = (await client.get("/api/elements")).json()
        eid = elems[0]["id"]
        placements = [
            dict(instance_id=f"box{i}", element_id=eid, element_kind=kind,
                 bbox_rel=dict(x_pct=x, y_pct=25, w_pct=10, h_pct=20))
            for i, (kind, x) in enumerate([("texture", 5), ("texture", 35), ("control", 65)])
        ]
        payload = dict(prompt="使用设计稿重建", element_ids=[eid], shared_placements=placements,
                       reference_image_hash=img.json()["source_hash"], viewport_width=1000, viewport_height=500)
        assert (await client.post(runs, json={**payload, "element_ids": []})).status_code == 400
        assert (await client.post(runs, json={**payload, "shared_placements": placements * 2})).status_code == 400
        assert (await client.post(runs, json={**payload, "reference_image_hash": None})).status_code == 400
        bad = {**placements[0], "bbox_rel": dict(x_pct=99, y_pct=0, w_pct=5, h_pct=10)}
        assert (await client.post(runs, json={**payload, "shared_placements": [bad]})).status_code == 422

        seen = []

        class InspectRunner(BaseAgentRunner):
            async def run(self, ctx, emit):
                seen.append(ctx)
                # Stop before any gateway calls. Retry should reconstruct the same inputs.
                raise ValueError("stop after inspecting inputs")

        async def finish(resp):
            assert resp.status_code == 202, resp.text
            run = resp.json()
            for _ in range(150):
                rows = (await client.get(runs)).json()
                if any(r["id"] == run["id"] and r["status"] != "running" for r in rows):
                    return run
                await asyncio.sleep(0.05)
            pytest.fail("run did not settle")

        with patch("app.run_manager.get_agent_runner", return_value=InspectRunner()):
            first = await finish(await client.post(runs, json=payload))
            retry = await finish(await client.post(f"/api/runs/{first['id']}/retry", json={}))
            assert len(seen) == 2
            for run, ctx in zip([first, retry], seen):
                assert (ctx.viewport_width, ctx.viewport_height) == (1920, 1200)
                assert ctx.elements_manifest["canvas_fit"]["content_box"] == [160, 0, 1760, 1200]
                assert run["element_ids"] == [eid]
                saved = [item for item in run["attached_elements"] if item["source"] == "shared"]
                assert [{key: item[key] for key in placements[0]} for item in saved] == placements
                mounted = [item for item in ctx.elements_manifest["elements"] if item["source"] == "shared"]
                for item, original, left in zip(mounted, placements, [240, 720, 1200], strict=True):
                    for key in ("instance_id", "element_id", "element_kind"):
                        assert item[key] == original[key]
                    assert item["source_bbox_rel"] == original["bbox_rel"]
                    assert item["bbox_rel"] == pytest.approx(dict(x_pct=left / 19.2, y_pct=25, w_pct=160 / 19.2, h_pct=20))
            ctx = seen[-1]
            instructions = build_generation_prompt(ctx)
            assert len({item["image_hash"] for item in mounted}) == 1
            for left in (240, 720, 1200):
                assert f"x={left}px, y=300px, w=160px, h=240px" in instructions
            excluded = await finish(await client.post(
                f"/api/runs/{first['id']}/retry", json={"exclude_element_ids": [eid]},
            ))
            assert not excluded["element_ids"]
            assert not any(e["source"] == "shared" for e in excluded["attached_elements"])
    finally:
        await client.aclose()
