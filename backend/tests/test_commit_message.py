from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text

TEST_ROOT = Path(__file__).resolve().parent / ".pytest_runtime"
os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{(TEST_ROOT / 'test.db').as_posix()}")
os.environ.setdefault("STORAGE_WORK_DIR", str((TEST_ROOT / "work").resolve()))
os.environ.setdefault("STORAGE_NAS_DIR", str((TEST_ROOT / "nas").resolve()))
os.environ.setdefault("CC_HOME_ROOT", str((TEST_ROOT / "cc_home").resolve()))
os.environ.setdefault("AUTH_LDAP_ENABLED", "false")
os.environ.setdefault("LDAP_MODE", "mock")
os.environ.setdefault("REQUIRE_BYOK", "true")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.commit_suggester import (
    fallback_suggest_from_prompt,
    suggest_for_html_import,
    suggest_for_visual_patch,
)
from app.crypto import encrypt_api_key, mask_api_key
from app.database import async_session_factory, create_engine_from_url, init_db
from app.main import app
from app.models import ProjectVersion, UserSetting
from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback

SAMPLE_HTML = (
    "<!doctype html><html><head><title>Commit Msg Demo</title></head>"
    "<body><main><h1 data-pf-id='h1_title'>磁共振智能工作台高保真原型</h1>"
    "<button data-pf-id='btn_go' type='button'>开始扫描</button></main>"
    "<script>document.body.dataset.ready='1';</script></body></html>"
)


@pytest_asyncio.fixture(scope="module", autouse=True)
async def _init_test_db():
    await init_db()
    async with async_session_factory() as db:
        for ldap in ("zhangsan", "lisi"):
            if not await db.get(UserSetting, ldap):
                db.add(
                    UserSetting(
                        user_ldap=ldap,
                        api_key_encrypted=encrypt_api_key("sk-test-commit-msg-123456"),
                        api_key_masked=mask_api_key("sk-test-commit-msg-123456"),
                    )
                )
        await db.commit()


async def _login_client(username: str = "zhangsan") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    resp = await client.post("/api/auth/login", json={"username": username, "password": "123456"})
    assert resp.status_code == 200
    return client


def test_deterministic_commit_suggesters() -> None:
    assert "导入 HTML：demo.html" == suggest_for_html_import("demo.html")
    assert "2 处" in suggest_for_visual_patch([{"dx": 10, "dy": 0}, {"text": "保存"}])
    fb = fallback_suggest_from_prompt("  调整顶部导航\n\t并新增搜索框  ", "revise")
    assert "\n" not in fb and "\t" not in fb
    assert "调整顶部导航 并新增搜索框" == fb


@pytest.mark.asyncio
async def test_commit_message_crud_validation_auth_multipage_and_compat(tmp_path: Path) -> None:
    zhangsan = await _login_client("zhangsan")
    lisi = await _login_client("lisi")
    try:
        proj = (await zhangsan.post("/api/projects", json={"name": "Commit Msg Project"})).json()
        pid = proj["id"]
        screen1 = next(p for p in proj["pages"] if p["page_type"] == "screen")
        flow_page = next(p for p in proj["pages"] if p["page_type"] == "flow")

        # Create second screen page so this is a multi-page project
        screen2 = (await zhangsan.post(f"/api/projects/{pid}/pages", json={"name": "页面 2"})).json()

        # 1) Import HTML on screen1 -> rule suggested_commit_message populated
        imp1 = await zhangsan.post(
            f"/api/pages/{screen1['id']}/import-html",
            json={"filename": "dashboard_v1.html", "html": SAMPLE_HTML},
        )
        assert imp1.status_code == 201
        v1 = imp1.json()["version"]
        assert v1["commit_message"] == ""
        assert v1["suggested_commit_message"] == "导入 HTML：dashboard_v1.html"
        orig_prompt_summary = v1["prompt_summary"]

        # Also import HTML on screen2 (both pages now have version_num == 1!)
        imp2 = await zhangsan.post(
            f"/api/pages/{screen2['id']}/import-html",
            json={"filename": "page2.html", "html": SAMPLE_HTML},
        )
        assert imp2.status_code == 201

        # 2) Save with whitespace/newline folding; verify prompt_summary untouched
        r_save = await zhangsan.patch(
            f"/api/pages/{screen1['id']}/versions/1/commit-message",
            json={"commit_message": "  首次导入\n\t临床主面板\r\n原型  "},
        )
        assert r_save.status_code == 200
        d_save = r_save.json()
        assert d_save["commit_message"] == "首次导入 临床主面板 原型"
        assert d_save["prompt_summary"] == orig_prompt_summary

        # 3) Modify & clear (empty string allowed)
        r_clear = await zhangsan.patch(
            f"/api/pages/{screen1['id']}/versions/1/commit-message",
            json={"commit_message": "   \n\t  "},
        )
        assert r_clear.status_code == 200
        assert r_clear.json()["commit_message"] == ""
        assert r_clear.json()["prompt_summary"] == orig_prompt_summary

        # 4) > 200 chars -> 422; version_num=0 -> 422
        r_long = await zhangsan.patch(
            f"/api/pages/{screen1['id']}/versions/1/commit-message",
            json={"commit_message": "字" * 201},
        )
        assert r_long.status_code == 422
        r_zero = await zhangsan.patch(
            f"/api/pages/{screen1['id']}/versions/0/commit-message",
            json={"commit_message": "ok"},
        )
        assert r_zero.status_code == 422

        # 5) Cross-user 404 & nonexistent version 404
        r_cross = await lisi.patch(
            f"/api/pages/{screen1['id']}/versions/1/commit-message",
            json={"commit_message": "hack"},
        )
        assert r_cross.status_code == 404
        r_missing = await zhangsan.patch(
            f"/api/pages/{screen1['id']}/versions/99/commit-message",
            json={"commit_message": "missing"},
        )
        assert r_missing.status_code == 404

        # 6) Legacy project-level route on multi-page project (both screen1 & screen2 have V1) must NOT 500
        r_proj = await zhangsan.patch(
            f"/api/projects/{pid}/versions/1/commit-message",
            json={"commit_message": "通过项目路由更新默认页 V1"},
        )
        assert r_proj.status_code == 200
        assert r_proj.json()["page_id"] == screen1["id"]
        assert r_proj.json()["commit_message"] == "通过项目路由更新默认页 V1"

        # 7) Visual Patch creates V2 with rule-based suggested_commit_message
        r_vp = await zhangsan.post(
            f"/api/pages/{screen1['id']}/versions/1/visual-patch",
            json={"patches": [{"pf_id": "btn_go", "dx": 12, "dy": 4, "text": "立即开始"}], "summary": ""},
        )
        assert r_vp.status_code == 200
        v2 = r_vp.json()["version"]
        assert v2["version_num"] == 2
        assert "微调 1 处" in v2["suggested_commit_message"]

        # 8) Flow page version commit-message supported
        imp_flow = await zhangsan.post(
            f"/api/pages/{flow_page['id']}/import-html",
            json={"filename": "flow_v1.html", "html": SAMPLE_HTML},
        )
        assert imp_flow.status_code == 201
        r_flow_cm = await zhangsan.patch(
            f"/api/pages/{flow_page['id']}/versions/1/commit-message",
            json={"commit_message": "联调原型初版"},
        )
        assert r_flow_cm.status_code == 200
        assert r_flow_cm.json()["commit_message"] == "联调原型初版"

        # 9) html_routes._save_version populates suggested_commit_message
        src_dir = tmp_path / "html_pkg"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "pkg_entry.html").write_text(SAMPLE_HTML, encoding="utf-8")
        r_pkg = await zhangsan.post(
            f"/api/pages/{screen2['id']}/html-versions",
            json={"source_dir": str(src_dir), "entry": "pkg_entry.html", "label": "导入包"},
        )
        assert r_pkg.status_code == 201
        vers2 = (await zhangsan.get(f"/api/pages/{screen2['id']}/versions")).json()
        latest_s2 = next(x for x in vers2 if x["version_num"] == r_pkg.json()["version_num"])
        assert latest_s2["suggested_commit_message"] == "导入 HTML：pkg_entry.html"
    finally:
        await zhangsan.aclose()
        await lisi.aclose()


@pytest.mark.asyncio
async def test_redesign_v1_resets_commit_message_and_refreshes_suggestion() -> None:
    client = await _login_client("zhangsan")
    try:
        proj = (await client.post("/api/projects", json={"name": "Redesign Commit Reset"})).json()
        pid = proj["id"]
        pg = next(p for p in proj["pages"] if p["page_type"] == "screen")

        # Import V1 and set a formal commit_message
        imp = await client.post(
            f"/api/pages/{pg['id']}/import-html",
            json={"filename": "old_v1.html", "html": SAMPLE_HTML},
        )
        assert imp.status_code == 201
        p_cm = await client.patch(
            f"/api/pages/{pg['id']}/versions/1/commit-message",
            json={"commit_message": "旧版 V1 手写摘要"},
        )
        assert p_cm.status_code == 200
        assert p_cm.json()["commit_message"] == "旧版 V1 手写摘要"

        class RedesignRunner(BaseAgentRunner):
            engine_name = "redesign_mock"

            async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
                await emit("thinking", "success", "重构完成", "已完成深色重构")
                (ctx.project_dir / "index.html").write_text(SAMPLE_HTML, encoding="utf-8")
                return "11111111-1111-4111-8111-111111111111"

        with patch("app.run_manager.get_agent_runner", return_value=RedesignRunner()), patch(
            "app.run_manager.schedule_ai_commit_suggestion", return_value=None
        ):
            r_run = await client.post(
                f"/api/pages/{pg['id']}/runs",
                json={"prompt": "彻底重构为深色医疗控制台", "mode": "redesign"},
            )
            assert r_run.status_code == 202
            run_id = r_run.json()["id"]
            for _ in range(40):
                runs = (await client.get(f"/api/pages/{pg['id']}/runs")).json()
                cur = next(x for x in runs if x["id"] == run_id)
                if cur["status"] != "running":
                    break
                await asyncio.sleep(0.05)
            assert cur["status"] == "success"

        vers = (await client.get(f"/api/pages/{pg['id']}/versions")).json()
        v1 = next(x for x in vers if x["version_num"] == 1)
        assert v1["commit_message"] == ""
        assert "重构首版" in v1["suggested_commit_message"]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_sqlite_legacy_project_versions_v2_rebuild_preserves_commit_columns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.database as db_mod
    from app.config import settings

    legacy_db = tmp_path / "legacy_v1.db"
    conn = sqlite3.connect(legacy_db)
    conn.execute(
        """
        CREATE TABLE projects (
            id VARCHAR(40) NOT NULL PRIMARY KEY,
            owner_ldap VARCHAR(64) NOT NULL,
            name VARCHAR(120) NOT NULL,
            session_id VARCHAR(80),
            current_version INTEGER NOT NULL DEFAULT 0,
            baseline_version INTEGER NOT NULL DEFAULT 0,
            pending_revert_note TEXT,
            is_running BOOLEAN NOT NULL DEFAULT 0,
            active_run_id VARCHAR(40),
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE project_versions (
            id VARCHAR(40) NOT NULL PRIMARY KEY,
            project_id VARCHAR(40) NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            version_num INTEGER NOT NULL,
            nas_path VARCHAR(512) NOT NULL,
            referenced_hashes TEXT NOT NULL DEFAULT '[]',
            run_id VARCHAR(40),
            prompt_summary VARCHAR(240) NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL,
            CONSTRAINT uq_project_version_num UNIQUE (project_id, version_num)
        );
        """
    )
    conn.execute(
        "INSERT INTO projects (id, owner_ldap, name, created_at, updated_at) VALUES ('prj_leg', 'zhangsan', 'Legacy', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
    )
    conn.execute(
        "INSERT INTO project_versions (id, project_id, version_num, nas_path, referenced_hashes, prompt_summary, created_at) "
        "VALUES ('ver_leg_1', 'prj_leg', 1, '/tmp/v1.html', '[]', 'legacy v1', '2026-01-01 00:00:00')"
    )
    conn.commit()
    conn.close()

    legacy_url = f"sqlite+aiosqlite:///{legacy_db.as_posix()}"
    temp_engine = create_engine_from_url(legacy_url)
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    temp_factory = async_sessionmaker(temp_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(settings, "database_url", legacy_url)
    monkeypatch.setattr(db_mod, "engine", temp_engine)
    monkeypatch.setattr(db_mod, "async_session_factory", temp_factory)

    try:
        await db_mod.init_db()
        async with temp_engine.connect() as aconn:
            cols_res = await aconn.execute(text("PRAGMA table_info(project_versions);"))
            col_names = {row[1] for row in cols_res.fetchall()}
            assert "commit_message" in col_names
            assert "suggested_commit_message" in col_names
            row_res = await aconn.execute(
                text("SELECT id, commit_message, suggested_commit_message FROM project_versions WHERE id='ver_leg_1'")
            )
            row = row_res.fetchone()
            assert row is not None
            assert row[0] == "ver_leg_1"
            assert row[1] == ""
            assert row[2] == ""
    finally:
        await temp_engine.dispose()
