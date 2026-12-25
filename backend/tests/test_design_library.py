from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

TEST_ROOT = Path(__file__).resolve().parent / ".pytest_runtime"
os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{(TEST_ROOT / 'test.db').as_posix()}")
os.environ.setdefault("STORAGE_WORK_DIR", str((TEST_ROOT / "work").resolve()))
os.environ.setdefault("STORAGE_NAS_DIR", str((TEST_ROOT / "nas").resolve()))
os.environ.setdefault("CC_HOME_ROOT", str((TEST_ROOT / "cc_home").resolve()))
os.environ.setdefault("AUTH_LDAP_ENABLED", "false")
os.environ.setdefault("LDAP_MODE", "mock")
os.environ.setdefault("REQUIRE_BYOK", "true")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.main as main_mod
import app.run_manager as run_manager_mod
from app.crypto import encrypt_api_key, mask_api_key
from app.database import async_session_factory, init_db
from app.main import app
from app.models import (
    DesignAsset,
    DesignAssetVersion,
    DesignLibraryFolder,
    DesignLibraryProject,
    ProjectPage,
    Run,
    UserSetting,
)
from app.runners.base import AgentRunContext
from app.runners.cc_cli import _build_cc_prompt, _is_branch_integration_ctx
from app.storage import (
    MAX_DESIGN_UPLOAD_BYTES,
    get_nas_deconstruct_asset_path,
    get_nas_design_image_path,
    get_project_workdir,
    prepare_run_element_snapshot,
    resolve_project_asset_image_path_and_ext,
    resolve_reference_design_path,
)
from app.validator import validate_html_artifact


def _make_png(w: int = 320, h: int = 200, color: tuple[int, int, int, int] = (20, 40, 80, 255), tag: str = "") -> bytes:
    img = Image.new("RGBA", (w, h), color)
    if tag:
        # Encode deterministic pixel variation so SHA-256 differs even with same color
        hbytes = hashlib.sha256(tag.encode("utf-8")).digest()
        pixels = img.load()
        for i in range(min(w, 8)):
            pixels[i, 0] = (hbytes[i * 3 % 32], hbytes[(i * 3 + 1) % 32], hbytes[(i * 3 + 2) % 32], 255)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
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
                        api_key_encrypted=encrypt_api_key("sk-test-phase6-key-123456"),
                        api_key_masked=mask_api_key("sk-test-phase6-key-123456"),
                    )
                )
        await db.commit()


async def _login_client(username: str = "zhangsan") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    resp = await client.post("/api/auth/login", json={"username": username, "password": "123456"})
    assert resp.status_code == 200, resp.text
    return client


async def _wait_for_run(client: httpx.AsyncClient, page_id: str, run_id: str, timeout_iters: int = 80) -> dict[str, Any]:
    for _ in range(timeout_iters):
        r = await client.get(f"/api/pages/{page_id}/runs")
        assert r.status_code == 200, r.text
        data = next((item for item in r.json() if item["id"] == run_id), None)
        if data and data["status"] != "running":
            return data
        await asyncio.sleep(0.05)
    raise AssertionError(f"Run {run_id} did not finish in time")


async def _create_lib_project_and_asset(
    client: httpx.AsyncClient,
    *,
    tag: str,
    folder_id: str | None = None,
    w: int = 320,
    h: int = 200,
) -> tuple[dict[str, Any], dict[str, Any]]:
    lp = await client.post("/api/design-library/projects", json={"name": f"Proj-{tag}"})
    assert lp.status_code == 201, lp.text
    lp_data = lp.json()
    png = _make_png(w, h, color=(30, 80, 140, 255), tag=tag)
    form_data: dict[str, str] = {"library_project_id": lp_data["id"], "name": f"Asset-{tag}"}
    if folder_id:
        form_data["folder_id"] = folder_id
    asset = await client.post(
        "/api/design-library/assets",
        data=form_data,
        files={"file": (f"{tag}.png", png, "image/png")},
    )
    assert asset.status_code == 201, asset.text
    return lp_data, asset.json()


# ---------------------------------------------------------------------------
# 1. CRUD, uncategorized, non-empty folder deletion, partial unique indexes
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_design_library_crud_and_uncategorized() -> None:
    tag = uuid.uuid4().hex[:8]
    c1 = await _login_client("zhangsan")
    c2 = await _login_client("lisi")
    try:
        # Verify partial unique index dialect kwargs are declared on models
        dlp_indexes = {idx.name: idx for idx in DesignLibraryProject.__table__.indexes}
        dlf_indexes = {idx.name: idx for idx in DesignLibraryFolder.__table__.indexes}
        assert "uq_dlp_name_active" in dlp_indexes
        assert "uq_dlf_project_name_active" in dlf_indexes
        assert "sqlite_where" in dlp_indexes["uq_dlp_name_active"].dialect_kwargs
        assert "postgresql_where" in dlp_indexes["uq_dlp_name_active"].dialect_kwargs
        assert "sqlite_where" in dlf_indexes["uq_dlf_project_name_active"].dialect_kwargs
        assert "postgresql_where" in dlf_indexes["uq_dlf_project_name_active"].dialect_kwargs
        assert DesignAsset.__table__.c.folder_id.nullable is True

        # Create library project & folder
        p = await c1.post("/api/design-library/projects", json={"name": f"LibP-{tag}"})
        assert p.status_code == 201, p.text
        pid = p.json()["id"]

        f = await c1.post(f"/api/design-library/projects/{pid}/folders", json={"name": f"Fold-{tag}"})
        assert f.status_code == 201, f.text
        fid = f.json()["id"]

        # Rename project & folder
        pr = await c1.patch(f"/api/design-library/projects/{pid}", json={"name": f"LibPRen-{tag}"})
        assert pr.status_code == 200 and pr.json()["name"] == f"LibPRen-{tag}"
        fr = await c1.patch(f"/api/design-library/folders/{fid}", json={"name": f"FoldRen-{tag}"})
        assert fr.status_code == 200 and fr.json()["name"] == f"FoldRen-{tag}"

        # Upload asset into folder
        png = _make_png(tag=f"crud-{tag}")
        a = await c1.post(
            "/api/design-library/assets",
            data={"library_project_id": pid, "folder_id": fid, "name": f"Screen-{tag}"},
            files={"file": ("screen.png", png, "image/png")},
        )
        assert a.status_code == 201, a.text
        aid = a.json()["id"]
        assert a.json()["folder_id"] == fid

        # Cross-user visibility: lisi sees zhangsan's project, folder, asset
        l_list = await c2.get("/api/design-library/projects")
        assert l_list.status_code == 200
        assert any(item["id"] == pid for item in l_list.json())

        # Deleting non-empty folder without move flag returns 409
        del_block = await c1.delete(f"/api/design-library/folders/{fid}")
        assert del_block.status_code == 409

        # Deleting non-empty folder with move_assets_to_uncategorized=true sets folder_id=NULL
        del_ok = await c1.delete(f"/api/design-library/folders/{fid}?move_assets_to_uncategorized=true")
        assert del_ok.status_code == 200, del_ok.text

        detail = await c2.get(f"/api/design-library/assets/{aid}")
        assert detail.status_code == 200
        assert detail.json()["folder_id"] is None

        uncat = await c2.get(f"/api/design-library/assets?library_project_id={pid}&uncategorized=true")
        assert uncat.status_code == 200
        assert any(item["id"] == aid for item in uncat.json())

        # Soft-deleting folder allows reusing the same folder name (partial unique index)
        f2 = await c1.post(f"/api/design-library/projects/{pid}/folders", json={"name": f"FoldRen-{tag}"})
        assert f2.status_code == 201, f2.text
    finally:
        await c1.aclose()
        await c2.aclose()


# ---------------------------------------------------------------------------
# 2. Concurrent version autoincrement & SHA-256 409 duplicate detection
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_design_asset_version_autoincrement_and_sha256_409() -> None:
    tag = uuid.uuid4().hex[:8]
    client = await _login_client("zhangsan")
    try:
        lp, asset = await _create_lib_project_and_asset(client, tag=f"ver-{tag}")
        aid = asset["id"]
        v1_png = _make_png(color=(30, 80, 140, 255), tag=f"ver-{tag}")

        # Duplicate SHA-256 on new asset triggers 409 with structured detail
        dup = await client.post(
            "/api/design-library/assets",
            data={"library_project_id": lp["id"], "name": f"Dup-{tag}"},
            files={"file": ("dup.png", v1_png, "image/png")},
        )
        assert dup.status_code == 409
        detail = dup.json().get("detail")
        assert isinstance(detail, dict) and detail.get("code") == "DESIGN_DUPLICATE"
        assert detail.get("existing_asset_id") == aid

        # Force upload succeeds despite duplicate SHA-256
        forced = await client.post(
            "/api/design-library/assets",
            data={"library_project_id": lp["id"], "name": f"DupForced-{tag}", "force": "true"},
            files={"file": ("dup.png", v1_png, "image/png")},
        )
        assert forced.status_code == 201, forced.text

        # Concurrent version appends produce monotonic distinct v2 and v3
        v2_png = _make_png(tag=f"ver-b-{tag}", color=(80, 30, 30, 255))
        v3_png = _make_png(tag=f"ver-c-{tag}", color=(30, 120, 40, 255))

        r2, r3 = await asyncio.gather(
            client.post(
                f"/api/design-library/assets/{aid}/versions",
                data={"note": "parallel-b"},
                files={"file": ("v2.png", v2_png, "image/png")},
            ),
            client.post(
                f"/api/design-library/assets/{aid}/versions",
                data={"note": "parallel-c"},
                files={"file": ("v3.png", v3_png, "image/png")},
            ),
        )
        assert r2.status_code == 201, r2.text
        assert r3.status_code == 201, r3.text
        nums = sorted([1, r2.json()["version_num"], r3.json()["version_num"]])
        assert nums == [1, 2, 3]

        same_png = _make_png(tag=f"same-{tag}")
        results = await asyncio.gather(*(
            client.post(f"/api/design-library/assets/{aid}/versions", files={"file": ("v4.png", same_png)})
            for _ in range(2)
        ))
        assert sorted(r.status_code for r in results) == [201, 409]
        duplicate = next(r for r in results if r.status_code == 409)
        assert duplicate.json()["detail"]["existing_version_num"] == 4
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 3. Soft delete, permissions & immutable image download after soft delete
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_design_library_soft_delete_and_permissions() -> None:
    tag = uuid.uuid4().hex[:8]
    c_owner = await _login_client("zhangsan")
    c_other = await _login_client("lisi")
    try:
        lp, asset = await _create_lib_project_and_asset(c_owner, tag=f"perm-{tag}")
        aid = asset["id"]
        v1 = asset["latest_version"]
        v1_id = v1["id"]
        v1_hash = v1["image_hash"]

        # Non-creator can append a new version
        v2_png = _make_png(tag=f"perm-v2-{tag}", color=(100, 100, 20, 255))
        v2_resp = await c_other.post(
            f"/api/design-library/assets/{aid}/versions",
            data={"note": "lisi-update"},
            files={"file": ("v2.png", v2_png, "image/png")},
        )
        assert v2_resp.status_code == 201, v2_resp.text
        v2_id = v2_resp.json()["id"]

        # Non-creator cannot delete project, asset, or owner's version -> 403
        assert (await c_other.delete(f"/api/design-library/projects/{lp['id']}")).status_code == 403
        assert (await c_other.delete(f"/api/design-library/assets/{aid}")).status_code == 403
        assert (await c_other.delete(f"/api/design-library/versions/{v1_id}")).status_code == 403

        # Uploader (lisi) can delete their own version v2
        assert (await c_other.delete(f"/api/design-library/versions/{v2_id}")).status_code == 200

        # Creator (zhangsan) can soft-delete the asset
        assert (await c_owner.delete(f"/api/design-library/assets/{aid}")).status_code == 200

        # Soft-deleted asset's image URL still returns 200 with Cache-Control: private
        img_resp = await c_other.get(f"/api/design-library/assets/{v1_hash}.png")
        assert img_resp.status_code == 200
        assert "private" in img_resp.headers.get("cache-control", "").lower()
        assert "immutable" in img_resp.headers.get("cache-control", "").lower()
        assert len(img_resp.content) > 0
    finally:
        await c_owner.aclose()
        await c_other.aclose()


# ---------------------------------------------------------------------------
# 4. Deconstruct extract & crop work directly with shared library image_hash
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_deconstruct_extract_and_crop_from_shared_library(monkeypatch: pytest.MonkeyPatch) -> None:
    tag = uuid.uuid4().hex[:8]
    client = await _login_client("zhangsan")
    try:
        _, asset = await _create_lib_project_and_asset(client, tag=f"dec-{tag}", w=400, h=300)
        img_hash = asset["latest_version"]["image_hash"]
        assert get_nas_design_image_path(img_hash).exists()

        proj = (await client.post("/api/projects", json={"name": f"DecProj-{tag}"})).json()
        pid = proj["id"]

        async def _fake_extract(**kwargs: Any):
            return (
                [
                    {
                        "temp_id": "t1",
                        "name": "主按钮",
                        "category": "检索控件",
                        "rect": {"x": 20, "y": 20, "w": 120, "h": 48},
                        "appearance_desc": "蓝底按钮",
                        "effect_desc": "",
                        "interaction_desc": "点击提交",
                        "base_width": 400,
                        "base_height": 300,
                        "element_kind": "control",
                    }
                ],
                12,
                False,
                [],
            )

        monkeypatch.setattr(main_mod, "extract_components_via_vision", _fake_extract)

        ext_resp = await client.post(
            f"/api/projects/{pid}/deconstruct/extract",
            json={"source_hash": img_hash},
        )
        assert ext_resp.status_code == 200, ext_resp.text
        assert len(ext_resp.json()["items"]) == 1

        crop_resp = await client.post(
            f"/api/projects/{pid}/deconstruct/crop",
            json={
                "source_hash": img_hash,
                "items": [
                    {
                        "temp_id": "r1",
                        "name": "主按钮",
                        "category": "检索控件",
                        "rect": {"x": 20, "y": 20, "w": 120, "h": 48},
                        "appearance_desc": "蓝底按钮",
                        "effect_desc": "",
                        "interaction_desc": "点击提交",
                        "base_width": 400,
                        "base_height": 300,
                        "element_kind": "control",
                    }
                ],
            },
        )
        assert crop_resp.status_code == 200, crop_resp.text
        assert len(crop_resp.json()["crops"]) == 1
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 5. Validator rejects shared design_hash embedded as ./assets/<hash>.png
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_validator_rejects_design_hash_embedded_as_asset() -> None:
    tag = uuid.uuid4().hex[:8]
    client = await _login_client("zhangsan")
    try:
        _, asset = await _create_lib_project_and_asset(client, tag=f"val-{tag}")
        design_hash = asset["latest_version"]["image_hash"]
        proj = (await client.post("/api/projects", json={"name": f"ValProj-{tag}"})).json()
        pid = proj["id"]

        # resolve_reference_design_path finds it, resolve_project_asset_image_path_and_ext MUST NOT
        assert resolve_reference_design_path("zhangsan", pid, design_hash).exists()
        asset_path, _ = resolve_project_asset_image_path_and_ext("zhangsan", pid, design_hash)
        assert not asset_path.exists()

        bad_html = (
            "<!doctype html><html><head><title>Bad</title></head>"
            f"<body><main><img src='./assets/{design_hash}.png' alt='full draft'/><div>Hello World</div></main></body></html>"
        )
        res = validate_html_artifact(
            bad_html,
            lambda h: resolve_project_asset_image_path_and_ext("zhangsan", pid, h)[0],
        )
        assert design_hash not in res.referenced_hashes
        assert any(design_hash[:10] in msg and "不存在" in msg for msg in (res.errors + res.warnings))
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 6. revise with PNG preserves non-default viewport (506x1086) & skips V0 RSI
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_revise_with_png_preserves_non_default_viewport(monkeypatch: pytest.MonkeyPatch) -> None:
    tag = uuid.uuid4().hex[:8]
    seen: list[AgentRunContext] = []

    class FakeRunner:
        async def run(self, ctx: AgentRunContext, _on_trace):
            seen.append(ctx)
            (ctx.project_dir / "index.html").write_text(
                "<!doctype html><html><body><main>Updated Mobile Panel Content Visible</main></body></html>",
                encoding="utf-8",
            )
            return "sess-revise-1"

    monkeypatch.setattr(run_manager_mod, "get_agent_runner", lambda _n: FakeRunner())
    client = await _login_client("zhangsan")
    try:
        _, asset = await _create_lib_project_and_asset(client, tag=f"rev-{tag}", w=506, h=1086)
        v1 = asset["latest_version"]
        proj = (await client.post("/api/projects", json={"name": f"RevProj-{tag}"})).json()
        page_id = proj["pages"][0]["id"]

        imp = await client.post(
            f"/api/pages/{page_id}/import-html",
            json={
                "filename": "mobile.html",
                "html": "<!doctype html><html><body><main>Base Mobile UI</main></body></html>",
            },
        )
        assert imp.status_code in (200, 201), imp.text

        run_resp = await client.post(
            f"/api/pages/{page_id}/runs",
            json={
                "prompt": "融入新分支弹窗",
                "mode": "revise",
                "base_version": 1,
                "viewport_width": 506,
                "viewport_height": 1086,
                "reference_designs": [
                    {
                        "source": "library",
                        "image_hash": v1["image_hash"],
                        "design_version_id": v1["id"],
                        "name": asset["name"],
                    }
                ],
            },
        )
        assert run_resp.status_code == 202, run_resp.text
        done = await _wait_for_run(client, page_id, run_resp.json()["id"])
        assert done["status"] == "success", done
        assert len(seen) == 1
        assert seen[0].viewport_width == 506
        assert seen[0].viewport_height == 1086
        assert seen[0].baseline_version == 1
        assert _is_branch_integration_ctx(seen[0]) is True
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 7. redesign with PNG uses full-page build (1920x1200, build_baseline=0)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_redesign_with_png_uses_full_page_build_not_incremental(monkeypatch: pytest.MonkeyPatch) -> None:
    tag = uuid.uuid4().hex[:8]
    seen: list[AgentRunContext] = []

    harness = run_manager_mod.parse_harness(None).model_copy(update={"gen_v0_rsi_max_rounds": 1})
    monkeypatch.setattr(run_manager_mod, "parse_harness", lambda _: harness)

    class FakeRunner:
        async def run(self, ctx: AgentRunContext, _on_trace):
            seen.append(ctx)
            (ctx.project_dir / "index.html").write_text(
                "<!doctype html><html><body><main>Redesigned Full Page Content Visible</main></body></html>",
                encoding="utf-8",
            )
            return "sess-redesign-1"

    monkeypatch.setattr(run_manager_mod, "get_agent_runner", lambda _n: FakeRunner())
    client = await _login_client("zhangsan")
    try:
        _, a1 = await _create_lib_project_and_asset(client, tag=f"red1-{tag}", w=800, h=600)
        _, a2 = await _create_lib_project_and_asset(client, tag=f"red2-{tag}", w=800, h=600)
        proj = (await client.post("/api/projects", json={"name": f"RedProj-{tag}"})).json()
        page_id = proj["pages"][0]["id"]

        imp = await client.post(
            f"/api/pages/{page_id}/import-html",
            json={
                "filename": "base.html",
                "html": "<!doctype html><html><body><main>Old V1 Page</main></body></html>",
            },
        )
        assert imp.status_code in (200, 201), imp.text

        # Passing 2 refs to redesign must be rejected (limit 1)
        too_many = await client.post(
            f"/api/pages/{page_id}/runs",
            json={
                "prompt": "整页重做",
                "mode": "redesign",
                "base_version": 1,
                "reference_designs": [
                    {"source": "library", "image_hash": a1["latest_version"]["image_hash"], "design_version_id": a1["latest_version"]["id"], "name": a1["name"]},
                    {"source": "library", "image_hash": a2["latest_version"]["image_hash"], "design_version_id": a2["latest_version"]["id"], "name": a2["name"]},
                ],
            },
        )
        assert too_many.status_code == 400

        ok_resp = await client.post(
            f"/api/pages/{page_id}/runs",
            json={
                "prompt": "仅静态整页重做",
                "mode": "redesign",
                "base_version": 1,
                "viewport_width": 506,
                "viewport_height": 1086,
                "reference_designs": [
                    {"source": "library", "image_hash": a1["latest_version"]["image_hash"], "design_version_id": a1["latest_version"]["id"], "name": a1["name"]},
                ],
            },
        )
        assert ok_resp.status_code == 202, ok_resp.text
        done = await _wait_for_run(client, page_id, ok_resp.json()["id"])
        assert done["status"] == "success", done
        assert len(seen) == 1
        assert seen[0].mode == "redesign"
        assert seen[0].baseline_version == 0
        assert run_manager_mod._is_v0_static_reconstruction(seen[0])
        assert seen[0].viewport_width == 1920
        assert seen[0].viewport_height == 1200
        assert _is_branch_integration_ctx(seen[0]) is False
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 8. Mixed [temp, library, temp] refs preserve exact order & real names
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_mixed_library_and_temp_refs_preserve_exact_order(monkeypatch: pytest.MonkeyPatch) -> None:
    tag = uuid.uuid4().hex[:8]
    seen: list[AgentRunContext] = []

    class FakeRunner:
        async def run(self, ctx: AgentRunContext, _on_trace):
            seen.append(ctx)
            (ctx.project_dir / "index.html").write_text(
                "<!doctype html><html><body><main>Mixed Refs Integration Content OK</main></body></html>",
                encoding="utf-8",
            )
            return "sess-mix-1"

    monkeypatch.setattr(run_manager_mod, "get_agent_runner", lambda _n: FakeRunner())
    client = await _login_client("zhangsan")
    try:
        proj = (await client.post("/api/projects", json={"name": f"MixProj-{tag}"})).json()
        pid = proj["id"]
        page_id = proj["pages"][0]["id"]
        imp = await client.post(
            f"/api/pages/{page_id}/import-html",
            json={"filename": "base.html", "html": "<!doctype html><html><body><main>Base Page Initial Content</main></body></html>"},
        )
        assert imp.status_code in (200, 201), imp.text

        t1 = (await client.post(f"/api/projects/{pid}/references/upload", files={"file": ("temp_a.png", _make_png(tag=f"t1-{tag}"), "image/png")})).json()
        _, lib_asset = await _create_lib_project_and_asset(client, tag=f"mid-{tag}")
        t2 = (await client.post(f"/api/projects/{pid}/references/upload", files={"file": ("temp_c.png", _make_png(tag=f"t2-{tag}"), "image/png")})).json()

        run_resp = await client.post(
            f"/api/pages/{page_id}/runs",
            json={
                "prompt": "按顺序融入三张参考图",
                "mode": "revise",
                "base_version": 1,
                "reference_designs": [
                    {"source": "temp", "image_hash": t1["image_hash"], "name": "临时A"},
                    {"source": "library", "image_hash": lib_asset["latest_version"]["image_hash"], "design_version_id": lib_asset["latest_version"]["id"], "name": "库图B"},
                    {"source": "temp", "image_hash": t2["image_hash"], "name": "临时C"},
                ],
            },
        )
        assert run_resp.status_code == 202, run_resp.text
        done = await _wait_for_run(client, page_id, run_resp.json()["id"])
        assert done["status"] == "success", done

        ref_snaps = [e for e in done["attached_elements"] if e["source"] == "reference_design"]
        assert [e["name"] for e in ref_snaps] == ["临时A", lib_asset["name"], "临时C"]
        assert [e["image_hash"] for e in ref_snaps] == [
            t1["image_hash"],
            lib_asset["latest_version"]["image_hash"],
            t2["image_hash"],
        ]
        assert [r["name"] for r in seen[0].elements_manifest.get("reference_images", [])] == ["临时A", lib_asset["name"], "临时C"]
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 9. Incremental staging skips canvas_fit, design_spec & reference_ruler_path
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_incremental_stage_skips_canvas_fit_and_ruler() -> None:
    tag = uuid.uuid4().hex[:8]
    client = await _login_client("zhangsan")
    try:
        proj = (await client.post("/api/projects", json={"name": f"IncProj-{tag}"})).json()
        pid = proj["id"]
        _, asset = await _create_lib_project_and_asset(client, tag=f"inc-{tag}", w=600, h=900)
        img_hash = asset["latest_version"]["image_hash"]
        snap_dir, manifest = prepare_run_element_snapshot(
            user_ldap="zhangsan",
            project_id=pid,
            run_id=f"run-inc-{tag}",
            elements=[],
            reference_images=[{"image_hash": img_hash, "name": "分支弹窗"}],
            incremental=True,
        )
        assert snap_dir.exists()
        assert manifest.get("reference_ruler_path") in (None, "")
        assert "canvas_fit" not in manifest
        assert "design_spec" not in manifest
        assert len(manifest.get("reference_images", [])) == 1
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 10. CC prompt incremental branch contract removes "唯一视觉标准"
# ---------------------------------------------------------------------------
def test_cc_prompt_incremental_branch_contract() -> None:
    ctx = AgentRunContext(
        run_id="r-inc-1",
        project_id="p-inc-1",
        user_ldap="zhangsan",
        user_home_dir=TEST_ROOT / "cc_home" / "zhangsan",
        project_dir=TEST_ROOT / "work" / "p-inc-1",
        prompt="点击按钮弹出分支面板",
        session_id=None,
        pending_revert_note=None,
        mode="revise",
        baseline_version=2,
        viewport_width=506,
        viewport_height=1086,
        elements_manifest={
            "reference_images": [
                {"name": "分支A", "path": ".context/elements/ref_01.png"},
                {"name": "分支B", "path": ".context/elements/ref_02.png"},
                {"name": "分支C", "path": ".context/elements/ref_03.png"},
            ],
        },
    )
    assert _is_branch_integration_ctx(ctx) is True
    prompt = _build_cc_prompt(ctx)
    assert "唯一视觉标准" not in prompt
    assert "增量分支融入" in prompt
    assert "图 1" in prompt and "图 2" in prompt and "图 3" in prompt
    assert "分支A" in prompt and "分支B" in prompt and "分支C" in prompt


# ---------------------------------------------------------------------------
# 11. retry_run preserves non-default viewport & soft-deleted library version
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_retry_run_preserves_viewport_order_and_soft_deleted_version(monkeypatch: pytest.MonkeyPatch) -> None:
    tag = uuid.uuid4().hex[:8]
    seen: list[AgentRunContext] = []

    class FakeRunner:
        async def run(self, ctx: AgentRunContext, _on_trace):
            seen.append(ctx)
            (ctx.project_dir / "index.html").write_text(
                "<!doctype html><html><body><main>Retry Success Full Visible Content</main></body></html>",
                encoding="utf-8",
            )
            return "sess-retry-1"

    monkeypatch.setattr(run_manager_mod, "get_agent_runner", lambda _n: FakeRunner())
    client = await _login_client("zhangsan")
    try:
        proj = (await client.post("/api/projects", json={"name": f"RetryProj-{tag}"})).json()
        page_id = proj["pages"][0]["id"]
        imp = await client.post(
            f"/api/pages/{page_id}/import-html",
            json={"filename": "base.html", "html": "<!doctype html><html><body><main>Base Initial Page Content</main></body></html>"},
        )
        assert imp.status_code in (200, 201), imp.text

        # (a) No-ref run with non-default viewport 506x1086
        r_no_ref = await client.post(
            f"/api/pages/{page_id}/runs",
            json={"prompt": "无参考图迭代", "mode": "revise", "base_version": 1, "viewport_width": 506, "viewport_height": 1086},
        )
        assert r_no_ref.status_code == 202
        await _wait_for_run(client, page_id, r_no_ref.json()["id"])

        retry_no_ref = await client.post(f"/api/runs/{r_no_ref.json()['id']}/retry")
        assert retry_no_ref.status_code == 202, retry_no_ref.text
        done_no_ref = await _wait_for_run(client, page_id, retry_no_ref.json()["id"])
        assert done_no_ref["status"] == "success"
        assert seen[-1].viewport_width == 506 and seen[-1].viewport_height == 1086

        # (b) Multi-ref run with soft-deleted library version still retries successfully
        _, a1 = await _create_lib_project_and_asset(client, tag=f"ret1-{tag}")
        _, a2 = await _create_lib_project_and_asset(client, tag=f"ret2-{tag}")
        v1 = a1["latest_version"]
        v2 = a2["latest_version"]

        r_multi = await client.post(
            f"/api/pages/{page_id}/runs",
            json={
                "prompt": "多图迭代",
                "mode": "revise",
                "base_version": 1,
                "viewport_width": 506,
                "viewport_height": 1086,
                "reference_designs": [
                    {"source": "library", "image_hash": v1["image_hash"], "design_version_id": v1["id"], "name": a1["name"]},
                    {"source": "library", "image_hash": v2["image_hash"], "design_version_id": v2["id"], "name": a2["name"]},
                ],
            },
        )
        assert r_multi.status_code == 202
        await _wait_for_run(client, page_id, r_multi.json()["id"])

        # Simulate the old migration default masking a non-default attachment viewport.
        async with async_session_factory() as db:
            original = await db.get(Run, r_multi.json()["id"])
            original.viewport_width, original.viewport_height = 1920, 1200
            await db.commit()
        assert (await client.delete(f"/api/design-library/projects/{a2['library_project_id']}")).status_code == 200
        # Soft-delete asset a1 before retrying
        assert (await client.delete(f"/api/design-library/assets/{a1['id']}")).status_code == 200

        # A brand-new run referencing a version under a soft-deleted parent asset must return 422
        fresh_deleted = await client.post(
            f"/api/pages/{page_id}/runs",
            json={
                "prompt": "新 Run 引用已软删父设计稿",
                "mode": "revise",
                "base_version": 1,
                "reference_designs": [
                    {"source": "library", "image_hash": v1["image_hash"], "design_version_id": v1["id"], "name": a1["name"]},
                ],
            },
        )
        assert fresh_deleted.status_code == 422, fresh_deleted.text

        retry_multi = await client.post(f"/api/runs/{r_multi.json()['id']}/retry")
        assert retry_multi.status_code == 202, retry_multi.text
        done_multi = await _wait_for_run(client, page_id, retry_multi.json()["id"])
        assert done_multi["status"] == "success", done_multi
        assert (seen[-1].viewport_width, seen[-1].viewport_height) == (506, 1086)
        refs_after = [e for e in done_multi["attached_elements"] if e["source"] == "reference_design"]
        assert [e["image_hash"] for e in refs_after] == [v1["image_hash"], v2["image_hash"]]
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 12. GET /api/pages/{page_id}/runs batch-fills latest_version_num
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_list_page_runs_batch_fills_latest_version_num(monkeypatch: pytest.MonkeyPatch) -> None:
    tag = uuid.uuid4().hex[:8]

    class FakeRunner:
        async def run(self, ctx: AgentRunContext, _on_trace):
            (ctx.project_dir / "index.html").write_text(
                "<!doctype html><html><body><main>Batch Version Check Content Visible</main></body></html>",
                encoding="utf-8",
            )
            return "sess-batch-1"

    monkeypatch.setattr(run_manager_mod, "get_agent_runner", lambda _n: FakeRunner())
    client = await _login_client("zhangsan")
    try:
        _, asset = await _create_lib_project_and_asset(client, tag=f"bat-{tag}")
        aid = asset["id"]
        v1 = asset["latest_version"]

        proj = (await client.post("/api/projects", json={"name": f"BatProj-{tag}"})).json()
        page_id = proj["pages"][0]["id"]
        imp = await client.post(
            f"/api/pages/{page_id}/import-html",
            json={"filename": "base.html", "html": "<!doctype html><html><body><main>Base Initial Page Content</main></body></html>"},
        )
        assert imp.status_code in (200, 201), imp.text

        run_resp = await client.post(
            f"/api/pages/{page_id}/runs",
            json={
                "prompt": "引用 v1",
                "mode": "revise",
                "base_version": 1,
                "reference_designs": [
                    {"source": "library", "image_hash": v1["image_hash"], "design_version_id": v1["id"], "name": asset["name"]},
                ],
            },
        )
        assert run_resp.status_code == 202
        await _wait_for_run(client, page_id, run_resp.json()["id"])

        # Designer uploads v2 and v3
        for idx in (2, 3):
            vr = await client.post(
                f"/api/design-library/assets/{aid}/versions",
                data={"note": f"v{idx}"},
                files={"file": (f"v{idx}.png", _make_png(tag=f"bat-{tag}-v{idx}"), "image/png")},
            )
            assert vr.status_code == 201

        runs_resp = await client.get(f"/api/pages/{page_id}/runs")
        assert runs_resp.status_code == 200
        runs = runs_resp.json()
        target_run = next(r for r in runs if r["id"] == run_resp.json()["id"])
        ref_snap = next(e for e in target_run["attached_elements"] if e["source"] == "reference_design")
        assert ref_snap["design_version_num"] == 1
        assert ref_snap["latest_version_num"] == 3
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_append_reloads_asset_after_integrity_error(monkeypatch):
    client = await _login_client()
    try:
        tag = uuid.uuid4().hex
        _, asset = await _create_lib_project_and_asset(client, tag=tag)
        commit = AsyncSession.commit
        attempts = 0

        async def conflict_once(db):
            nonlocal attempts
            if any(isinstance(v, DesignAssetVersion) for v in db.new):
                attempts += 1
                if attempts == 1:
                    await db.flush()
                    raise IntegrityError("insert", {}, ValueError("version conflict"))
            await commit(db)

        monkeypatch.setattr(AsyncSession, "commit", conflict_once)
        response = await client.post(
            f"/api/design-library/assets/{asset['id']}/versions",
            files={"file": ("retry.png", _make_png(tag=f"retry-{tag}"))},
        )
        assert attempts == 2
        assert response.status_code == 201, response.text
        assert response.json()["version_num"] == 2
        assert response.json()["can_delete"]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_deleted_project_blocks_children_and_new_runs():
    client = await _login_client()
    try:
        tag = uuid.uuid4().hex
        lp, asset = await _create_lib_project_and_asset(client, tag=tag)
        ver = asset["latest_version"]
        url = f"/api/design-library/assets/{asset['id']}"
        assert (await client.delete(f"/api/design-library/projects/{lp['id']}")).status_code == 200
        assert (await client.get(url)).status_code == 404
        assert (await client.patch(url, json={"name": "rename"})).status_code == 404
        assert (await client.delete(url)).status_code == 404
        assert (await client.post(url + "/versions", files={"file": ("x.png", _make_png())})).status_code == 404
        assert (await client.delete(f"/api/design-library/versions/{ver['id']}")).status_code == 404
        assert (await client.get(ver["image_url"])).status_code == 200
        project = (await client.post("/api/projects", json={"name": tag})).json()
        runs = f"/api/pages/{project['pages'][0]['id']}/runs"
        ref = {"source": "library", "image_hash": ver["image_hash"], "design_version_id": ver["id"]}
        for item in (ref, {"source": "temp", "image_hash": ver["image_hash"]}):
            response = await client.post(runs, json={"prompt": "test", "reference_designs": [item]})
            assert response.status_code == 422, response.text
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_reference_source_duplicate_and_mastergo_validation():
    client = await _login_client()
    try:
        tag = uuid.uuid4().hex
        _, asset = await _create_lib_project_and_asset(client, tag=tag)
        ver = asset["latest_version"]
        project = (await client.post("/api/projects", json={"name": tag})).json()
        runs = f"/api/pages/{project['pages'][0]['id']}/runs"
        h = ver["image_hash"]
        ref = {"source": "library", "image_hash": h, "design_version_id": ver["id"]}
        for item in (
            {"source": "library", "image_hash": h},
            {"source": "temp", "image_hash": h},
            dict(ref, source="temp"),
            dict(ref, image_hash="f" * 64),
            dict(ref, design_version_id="missing"),
        ):
            response = await client.post(runs, json={"prompt": "test", "reference_designs": [item]})
            assert response.status_code == 422, response.text
        for other in (dict(ref, image_hash="f" * 64), dict(ref, design_version_id="another")):
            response = await client.post(runs, json={"prompt": "test", "reference_designs": [ref, other]})
            assert response.status_code == 422 and "重复" in response.text
        for conflict in (
            {"reference_designs": [ref]},
            {"reference_designs": [{"source": "temp", "image_hash": h}]},
            {"reference_image_hashes": [h]},
            {"reference_image_hash": h},
            {"element_ids": ["element"]},
            {"private_assets": [{"crop_hash": h, "name": "crop"}]},
        ):
            response = await client.post(runs, json={"prompt": "test", "mastergo_bundle_id": "missing", **conflict})
            assert response.status_code == 422 and "MasterGo" in response.text, response.text
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_upload_limits_and_deconstruct_boundary():
    client = await _login_client()
    try:
        tag = uuid.uuid4().hex
        lp, asset = await _create_lib_project_and_asset(client, tag=tag)
        project = (await client.post("/api/projects", json={"name": tag})).json()
        base = f"/api/projects/{project['id']}"
        png = _make_png(tag=tag)
        exact = png.ljust(MAX_DESIGN_UPLOAD_BYTES, b"0")
        response = await client.post(base + "/deconstruct/image", files={"file": ("x.png", exact)})
        assert response.status_code == 200, response.text
        assert response.json()["raw_hash"] == hashlib.sha256(exact).hexdigest()
        for url, data in (
            (base + "/deconstruct/image", {}),
            (base + "/references/upload", {}),
            ("/api/design-library/assets", {"library_project_id": lp["id"], "name": "large"}),
            (f"/api/design-library/assets/{asset['id']}/versions", {}),
        ):
            response = await client.post(url, data=data, files={"file": ("x.png", exact + b"x")})
            assert response.status_code == 413, response.text
    finally:
        await client.aclose()


def test_pixel_limit_precedes_decode(monkeypatch):
    from app.storage import normalize_design_png

    class Header:
        size = (8001, 8000)

    monkeypatch.setattr(Image, "open", lambda _: Header())
    with pytest.raises(ValueError, match="6400"):
        normalize_design_png(b"header")
