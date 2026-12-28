from __future__ import annotations

import uuid

import httpx
import pytest
import pytest_asyncio

from app.crypto import encrypt_api_key, mask_api_key
from app.database import async_session_factory, init_db
from app.main import app
from app.models import UserSetting
from app.visual_editor import VisualPatchOp, apply_visual_patches, inject_pf_ids


@pytest_asyncio.fixture(scope="module", autouse=True)
async def _init_test_db():
    await init_db()
    async with async_session_factory() as db:
        existing = await db.get(UserSetting, "zhangsan")
        if not existing:
            db.add(
                UserSetting(
                    user_ldap="zhangsan",
                    api_key_encrypted=encrypt_api_key("sk-test-quickwins-123456"),
                    api_key_masked=mask_api_key("sk-test-quickwins-123456"),
                )
            )
            await db.commit()


async def _login_client(username: str = "zhangsan") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    resp = await client.post("/api/auth/login", json={"username": username, "password": "123456"})
    assert resp.status_code == 200, resp.text
    return client


@pytest.mark.asyncio
async def test_duplicate_page_clones_latest_alive_version_and_isolates_mainline() -> None:
    tag = uuid.uuid4().hex[:8]
    client = await _login_client("zhangsan")
    try:
        proj = (await client.post("/api/projects", json={"name": f"DupProj-{tag}"})).json()
        screen_page = next(p for p in proj["pages"] if p["page_type"] == "screen")
        flow_page = next(p for p in proj["pages"] if p["page_type"] == "flow")

        # Flow page cannot be duplicated
        flow_dup = await client.post(f"/api/pages/{flow_page['id']}/duplicate")
        assert flow_dup.status_code == 400

        # Import V1 and V2, then soft-delete V2 so latest alive version is V1
        v1_html = "<!doctype html><html><body><main>Mainline Version One Content</main></body></html>"
        v2_html = "<!doctype html><html><body><main>Deleted Version Two Content</main></body></html>"
        r1 = await client.post(
            f"/api/pages/{screen_page['id']}/import-html",
            json={"filename": "v1.html", "html": v1_html},
        )
        assert r1.status_code == 201, r1.text
        r2 = await client.post(
            f"/api/pages/{screen_page['id']}/import-html",
            json={"filename": "v2.html", "html": v2_html},
        )
        assert r2.status_code == 201, r2.text
        del_r = await client.delete(f"/api/pages/{screen_page['id']}/versions/2")
        assert del_r.status_code == 200, del_r.text

        # First duplicate -> "(副本)", copies V1 (NOT soft-deleted V2)
        dup1 = await client.post(f"/api/pages/{screen_page['id']}/duplicate")
        assert dup1.status_code == 201, dup1.text
        d1 = dup1.json()
        assert d1["id"] != screen_page["id"]
        assert d1["name"] == f"{screen_page['name']} (副本)"
        assert d1["current_version"] == 1
        assert d1["baseline_version"] == 1

        preview1 = await client.get(f"/api/pages/{d1['id']}/versions/1/preview")
        assert preview1.status_code == 200
        assert "Mainline Version One Content" in preview1.text
        assert "Deleted Version Two Content" not in preview1.text

        # Second duplicate -> "(副本 2)"
        dup2 = await client.post(f"/api/pages/{screen_page['id']}/duplicate")
        assert dup2.status_code == 201, dup2.text
        assert dup2.json()["name"] == f"{screen_page['name']} (副本 2)"

        # Editing duplicate does not affect mainline
        mod = await client.post(
            f"/api/pages/{d1['id']}/import-html",
            json={
                "filename": "branch.html",
                "html": "<!doctype html><html><body><main>Branch Experiment Content</main></body></html>",
            },
        )
        assert mod.status_code == 201
        orig_preview = await client.get(f"/api/pages/{screen_page['id']}/versions/1/preview")
        assert "Mainline Version One Content" in orig_preview.text
        assert "Branch Experiment Content" not in orig_preview.text
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_duplicate_empty_draft_page() -> None:
    tag = uuid.uuid4().hex[:8]
    client = await _login_client("zhangsan")
    try:
        proj = (await client.post("/api/projects", json={"name": f"EmptyDup-{tag}"})).json()
        screen_page = next(p for p in proj["pages"] if p["page_type"] == "screen")

        dup = await client.post(f"/api/pages/{screen_page['id']}/duplicate", json={"name": "空白分支"})
        assert dup.status_code == 201, dup.text
        data = dup.json()
        assert data["name"] == "空白分支"
        assert data["current_version"] == 0
        assert data["baseline_version"] == 0
    finally:
        await client.aclose()


def test_texture_to_button_preserves_original_tag_and_appearance() -> None:
    raw = (
        "<!doctype html><html><body>"
        '<img class="hero-icon" src="./assets/icon.png" alt="启动扫描" style="width:48px;height:48px">'
        '<div class="orb-widget" style="width:64px;height:64px"><span>器灵</span></div>'
        "</body></html>"
    )
    tagged = inject_pf_ids(raw)
    import re

    img_id = re.search(r'<img[^>]*data-pf-id="([^"]+)"', tagged)
    div_id = re.search(r'<div[^>]*data-pf-id="([^"]+)"', tagged)
    assert img_id and div_id

    # Convert both textures to button: MUST keep <img> and <div> tags (never wrap/replace with <button>)
    to_btn = apply_visual_patches(
        tagged,
        [
            VisualPatchOp(pf_id=img_id.group(1), role_target="button"),
            VisualPatchOp(pf_id=div_id.group(1), role_target="button"),
        ],
    )
    assert "<button" not in to_btn
    assert 'data-pf-role="button"' in to_btn
    assert 'role="button"' in to_btn
    assert 'tabindex="0"' in to_btn
    assert "cursor:pointer" in to_btn

    # Revert back to texture: keeps original tags and removes role="button"
    back_tex = apply_visual_patches(
        to_btn,
        [
            VisualPatchOp(pf_id=img_id.group(1), role_target="texture"),
            VisualPatchOp(pf_id=div_id.group(1), role_target="texture"),
        ],
    )
    assert ' role="button"' not in back_tex
    assert 'data-pf-role="texture"' in back_tex
