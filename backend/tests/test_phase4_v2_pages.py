from __future__ import annotations

import asyncio
import io
import json
import os
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from PIL import Image

# Ensure isolated runtime paths before importing app modules (only if not already configured by earlier test modules)
if "DATABASE_URL" not in os.environ:
    _tmp = Path(tempfile.mkdtemp(prefix="pf_v2_pages_"))
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmp / 'pf.db'}"
    os.environ["STORAGE_NAS_DIR"] = str(_tmp / "nas")
    os.environ["STORAGE_WORK_DIR"] = str(_tmp / "work")
    os.environ["CC_HOME_ROOT"] = str(_tmp / "cc_home")

from sqlalchemy import select

from app.database import _migrate_legacy_projects_to_pages, async_session_factory, init_db
from app.main import app
from app.harness import HarnessSettings
from app.models import Project, ProjectDesign, ProjectPage, ProjectVersion, Run
from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback
from app.harness import build_generation_prompt
from app.sfs_manager import sfs_manager


def _make_png_bytes(color=(30, 144, 255, 255), size=(120, 80)) -> bytes:
    img = Image.new("RGBA", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def _login_client(username: str = "zhangsan") -> httpx.AsyncClient:
    await init_db()
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    resp = await client.post("/api/auth/login", json={"username": username, "password": "123456"})
    assert resp.status_code == 200
    await client.put(
        "/api/user/api-key",
        json={"api_key": "sk-test-phase4-v2-key", "gateway_url": "http://127.0.0.1:9999/v1"},
    )
    return client


async def _wait_page_run(client: httpx.AsyncClient, page_id: str, timeout_iters: int = 60) -> list[dict]:
    runs: list[dict] = []
    for _ in range(timeout_iters):
        runs = (await client.get(f"/api/pages/{page_id}/runs")).json()
        if runs and runs[-1]["status"] != "running":
            return runs
        await asyncio.sleep(0.05)
    return runs


@pytest.mark.asyncio
async def test_interaction_sections_uses_only_submitted_rules():
    client = await _login_client()
    try:
        project = (await client.post("/api/projects", json={"name": "交互需求文档"})).json()
        page_id = next(page["id"] for page in project["pages"] if page["page_type"] == "screen")
        rules = [{"control": "保存", "trigger": "点击", "detail": "打开保存窗口"}]
        sections = [{"title": "工具栏", "summary": "保存操作", "ids": [1]}]
        with patch("app.routers.pages.organize_requirements", return_value=sections) as organize:
            response = await client.post(
                f"/api/pages/{page_id}/interaction-sections",
                json={"rules": rules, "instruction": "按模块归类"},
            )
        assert response.status_code == 200, response.text
        assert response.json() == sections
        organize.assert_awaited_once()
        body = organize.await_args.args[0]
        assert body.model_dump(exclude_none=True) == {"rules": rules, "instruction": "按模块归类"}
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_selection_excludes_chat_and_version_drafts_use_page_session():
    client = await _login_client()
    try:
        project = (await client.post("/api/projects", json={"name": "SFS 页面归属"})).json()
        first = next(page["id"] for page in project["pages"] if page["page_type"] == "screen")
        second = (await client.post(f"/api/projects/{project['id']}/pages", json={"name": "第二页"})).json()["id"]
        for page_id, marker in [(first, "first-v1"), (second, "second-v1"), (second, "second-v2")]:
            html = f'<html><body><button data-pf-id="save">{marker}</button></body></html>'
            response = await client.post(f"/api/pages/{page_id}/html-versions/upload", files={"files": ("index.html", html)})
            assert response.status_code == 201, response.text
        async with async_session_factory() as db:
            for page_id, prompt in [(first, "只属于第一页"), (second, "只属于第二页")]:
                db.add(Run(project_id=project["id"], page_id=page_id, user_ldap="zhangsan", prompt=prompt, status="success"))
            await db.commit()

        class DraftRunner:
            def __init__(self, expected_version, source):
                self.expected_version = expected_version
                self.source = source

            async def run(self, ctx, emit):
                assert ctx.task_kind == "sfs"
                assert ctx.page_id == second
                html = (ctx.project_dir / "input/index.html").read_text(encoding="utf-8")
                assert f"second-v{self.expected_version}" in html
                assert "保存规则" in ctx.prompt
                assert "只属于第一页" not in ctx.prompt
                if self.source == "selection":
                    assert "只属于第二页" not in ctx.prompt
                    assert "interactions.json" in ctx.prompt and "SFS-draft.md" not in ctx.prompt
                    rows = [{"module": "操作", "element": "保存", "action": "点击", "result": "打开保存窗口。"}]
                    (ctx.project_dir / "interactions.json").write_text(json.dumps(rows), encoding="utf-8")
                    return
                assert "只属于第二页" in ctx.prompt
                (ctx.project_dir / "SFS-draft.md").write_text("# 需求概述\n# 需求澄清\n# 中英文定义", encoding="utf-8")

        url = f"/api/pages/{second}/sfs-runs"
        for source, expected_version in [("selection", 1), ("version", 1), ("latest", 2)]:
            payload = {"source": source, "version_num": 1, "include_session": True, "instruction": "保存规则"}
            if source == "selection":
                payload["targets"] = [{"pf_id": "save"}]
            with patch("app.sfs_manager.get_agent_runner", return_value=DraftRunner(expected_version, source)):
                response = await client.post(url, json=payload)
                assert response.status_code == 202, response.text
                run = response.json()
                assert run["page_id"] == second and run["version_num"] == expected_version and run["source"] == source
                await asyncio.wait_for(sfs_manager.tasks[run["id"]], timeout=10)
            result = (await client.get(f"/api/sfs-runs/{run['id']}")).json()
            assert result["status"] == "success", result
            if source == "selection":
                assert result["include_session"] is False
                assert result["manifest"]["skill"] == "interaction"
                assert result["manifest"]["rescued_pf_ids"] == ["save"]
                assert result["markdown"].startswith("# 交互需求文档")
                assert "打开保存窗口。" in result["markdown"]
            else:
                assert result["include_session"] is True
                assert result["manifest"]["skill"] == "v12"
            stream = await client.get(f"/api/sfs-runs/{run['id']}/stream")
            assert "event: done" in stream.text

        assert (await client.post(url, json={"source": "selection", "version_num": 1})).status_code == 400
        assert (await client.post(url, json={"source": "version", "version_num": 0})).status_code == 422
        assert (await client.post(url, json={"source": "version", "version_num": 99})).status_code == 404
        assert (await client.post(url, json={"source": "latest", "skill_override": "bad"})).status_code == 422
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_sfs_upload_and_project_fallback_use_personal_skill():
    client = await _login_client()
    other = await _login_client("lisi")
    try:
        project = (await client.post("/api/projects", json={"name": "SFS 上传"})).json()
        page_id = next(page["id"] for page in project["pages"] if page["page_type"] == "screen")
        url = f"/api/pages/{page_id}/sfs-runs"
        assert (await other.post(url, json={"source": "latest"})).status_code == 404
        skill_url = "/api/sfs-skills/zh"
        original = (await other.get(skill_url)).json()["content"]
        marker = f"个人模板 {project['id']}"
        assert (await client.put(skill_url, json={"content": marker})).status_code == 200
        assert (await other.get(skill_url)).json()["content"] == original

        class UploadRunner:
            async def run(self, ctx, emit):
                assert marker in ctx.prompt
                assert ctx.page_id == page_id
                (ctx.project_dir / "SFS-draft.md").write_text("# 需求目标\n# 功能描述\n# 字段资源\n# 界面设计", encoding="utf-8")

        for route, source in [(url, "html"), (f"/api/projects/{project['id']}/sfs-runs", "folder")]:
            with patch("app.sfs_manager.get_agent_runner", return_value=UploadRunner()):
                response = await client.post(route, data={"source": source, "skill_override": "zh", "instruction": "导入测试"},
                                             files={"files": ("index.html", b"<p>upload</p>", "text/html")})
                assert response.status_code == 202, response.text
                run = response.json()
                assert run["page_id"] == page_id and run["instruction"] == "导入测试"
                await asyncio.wait_for(sfs_manager.tasks[run["id"]], timeout=10)
            result = (await client.get(f"/api/sfs-runs/{run['id']}")).json()
            assert result["status"] == "success", result
            assert result["manifest"]["skill"] == "zh"
    finally:
        await client.aclose()
        await other.aclose()


@pytest.mark.asyncio
async def test_v2_project_default_pages_and_crud():
    client = await _login_client("zhangsan")
    try:
        prj = (await client.post("/api/projects", json={"name": "MRI 扫描工作站"})).json()
        pid = prj["id"]
        pages = prj["pages"]
        assert len(pages) == 2
        screen_pages = [p for p in pages if p["page_type"] == "screen"]
        flow_pages = [p for p in pages if p["page_type"] == "flow"]
        assert len(screen_pages) == 1
        assert len(flow_pages) == 1
        assert screen_pages[0]["name"] == "页面 1"
        assert flow_pages[0]["name"] == "联调原型"

        p1_id = screen_pages[0]["id"]
        flow_id = flow_pages[0]["id"]

        # Create second screen page
        p2_resp = await client.post(f"/api/projects/{pid}/pages", json={"name": "规则编辑弹窗"})
        assert p2_resp.status_code == 201
        p2 = p2_resp.json()
        assert p2["page_type"] == "screen"
        assert p2["name"] == "规则编辑弹窗"

        # Rename second screen page
        ren = await client.patch(f"/api/pages/{p2['id']}", json={"name": "编辑规则弹窗"})
        assert ren.status_code == 200
        assert ren.json()["name"] == "编辑规则弹窗"

        # Cannot delete unique flow page
        del_flow = await client.delete(f"/api/pages/{flow_id}")
        assert del_flow.status_code == 400

        # Can delete p2 when >1 screen pages exist
        del_p2 = await client.delete(f"/api/pages/{p2['id']}")
        assert del_p2.status_code == 200

        # Cannot delete the last remaining screen page
        del_p1 = await client.delete(f"/api/pages/{p1_id}")
        assert del_p1.status_code == 400
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_v2_page_isolation_designs_versions_baseline_and_export():
    client = await _login_client("zhangsan")
    try:
        prj = (await client.post("/api/projects", json={"name": "多页面隔离验证"})).json()
        pid = prj["id"]
        p1_id = next(p["id"] for p in prj["pages"] if p["page_type"] == "screen")
        p2_id = (await client.post(f"/api/projects/{pid}/pages", json={"name": "详情页"})).json()["id"]

        # Upload isolated reference PNGs to Page 1 and Page 2
        d1 = await client.post(
            f"/api/pages/{p1_id}/designs",
            files=[("files", ("list_view.png", _make_png_bytes((255, 0, 0, 255)), "image/png"))],
        )
        assert d1.status_code == 201
        d2 = await client.post(
            f"/api/pages/{p2_id}/designs",
            files=[("files", ("detail_view.png", _make_png_bytes((0, 255, 0, 255)), "image/png"))],
        )
        assert d2.status_code == 201

        p1_designs = (await client.get(f"/api/pages/{p1_id}/designs")).json()
        p2_designs = (await client.get(f"/api/pages/{p2_id}/designs")).json()
        assert len(p1_designs) == 1 and p1_designs[0]["name"] == "list_view"
        assert len(p2_designs) == 1 and p2_designs[0]["name"] == "detail_view"

        class PageTagRunner(BaseAgentRunner):
            engine_name = "page_tag_mock"

            async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
                await emit("thinking", "running", f"page {ctx.page_id}", "", 5)
                (ctx.project_dir / "index.html").write_text(
                    f"<!DOCTYPE html><html><head><meta charset='UTF-8'><title>{ctx.prompt}</title></head>"
                    f"<body><main><h1>{ctx.prompt}</h1><p>ProtoForge Phase 4 v2.0 Page Isolation Prototype Content Block</p></main></body></html>",
                    encoding="utf-8",
                )
                return f"sess-{ctx.page_id}-{ctx.baseline_version}"

        runner = PageTagRunner()
        with patch("app.run_manager.get_agent_runner", return_value=runner):
            assert (await client.post(f"/api/pages/{p1_id}/runs", json={"prompt": "P1_V1"})).status_code == 202
            runs = await _wait_page_run(client, p1_id)
            assert runs[-1]["status"] == "success", f"Run failed: {runs[-1]}"

            assert (await client.post(f"/api/pages/{p1_id}/runs", json={"prompt": "P1_V2"})).status_code == 202
            runs = await _wait_page_run(client, p1_id)
            assert runs[-1]["status"] == "success", f"Run failed: {runs[-1]}"

            assert (await client.post(f"/api/pages/{p2_id}/runs", json={"prompt": "P2_V1"})).status_code == 202
            runs = await _wait_page_run(client, p2_id)
            assert runs[-1]["status"] == "success", f"Run failed: {runs[-1]}"

        v_p1 = (await client.get(f"/api/pages/{p1_id}/versions")).json()
        v_p2 = (await client.get(f"/api/pages/{p2_id}/versions")).json()
        assert [v["version_num"] for v in v_p1] == [2, 1]
        assert [v["version_num"] for v in v_p2] == [1]

        # Preview & ZIP export on Page 2 works directly without entering Flow
        prev2 = await client.get(f"/api/pages/{p2_id}/versions/1/preview")
        assert prev2.status_code == 200 and "P2_V1" in prev2.text

        exp2 = await client.get(f"/api/pages/{p2_id}/versions/1/export")
        assert exp2.status_code == 200 and "application/zip" in exp2.headers["content-type"]
        with zipfile.ZipFile(io.BytesIO(exp2.content), "r") as zf:
            assert "P2_V1" in zf.read("index.html").decode("utf-8")

        # Rollback Page 1 baseline to V1 does not affect Page 2
        bl = await client.post(f"/api/pages/{p1_id}/baseline", json={"version_num": 1})
        assert bl.status_code == 200
        assert bl.json()["baseline_version"] == 1
        pages_now = (await client.get(f"/api/projects/{pid}/pages")).json()
        p2_now = next(p for p in pages_now if p["id"] == p2_id)
        assert p2_now["current_version"] == 1 and p2_now["baseline_version"] == 1
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_design_pool_single_reference_retry_and_revision():
    client = await _login_client()
    try:
        project = (await client.post("/api/projects", json={"name": "单图重试"})).json()
        screen = next(page["id"] for page in project["pages"] if page["page_type"] == "screen")
        flow = next(page["id"] for page in project["pages"] if page["page_type"] == "flow")
        uploaded = await client.post(f"/api/pages/{screen}/designs", files=[
            ("files", ("a.png", _make_png_bytes(), "image/png")),
            ("files", ("b.png", _make_png_bytes(size=(90, 90)), "image/png")),
        ])
        first, second = [item["image_hash"] for item in uploaded.json()]
        runs = f"/api/pages/{screen}/runs"
        rejected = await client.post(runs, json={"prompt": "生成", "reference_image_hashes": [first, second]})
        assert rejected.status_code == 400
        for payload in [{}, {"reference_image_hash": first, "source_page_ids": [screen]}]:
            rejected = await client.post(f"/api/pages/{flow}/runs", json={"prompt": "联调", **payload})
            assert rejected.status_code == 400

        captured = []

        class ScreenRunner(BaseAgentRunner):
            async def run(self, ctx, emit):
                captured.append(ctx)
                (ctx.project_dir / "index.html").write_text(
                    "<html><body><main>患者列表工作站单页原型</main></body></html>", encoding="utf-8"
                )
                return "screen-session"

        with patch("app.run_manager.get_agent_runner", return_value=ScreenRunner()), patch(
            "app.run_manager.parse_harness", return_value=HarnessSettings(gen_v0_rsi_max_rounds=0)
        ):
            initial = await client.post(runs, json={"prompt": "还原", "reference_image_hashes": [first]})
            assert initial.status_code == 202
            assert (await _wait_page_run(client, screen))[-1]["status"] == "success"
            retry = await client.post(f"/api/runs/{initial.json()['id']}/retry", json={})
            assert retry.status_code == 202
            assert (await _wait_page_run(client, screen))[-1]["status"] == "success"
            revision = await client.post(runs, json={
                "prompt": "调整列表", "mode": "revise", "reference_image_hash": second, "reference_image_hashes": [second],
            })
            assert revision.status_code == 202
            assert (await _wait_page_run(client, screen))[-1]["status"] == "success"
        assert [ctx.generation_mode for ctx in captured] == ["single_page"] * 3
        assert [ctx.baseline_version for ctx in captured] == [0, 0, 2]
        assert [[ref["image_hash"] for ref in ctx.elements_manifest["reference_images"]] for ctx in captured] == [
            [first], [first], [second],
        ]
    finally:
        await client.aclose()


def test_flow_prefers_page_html_over_project_legacy_sources(tmp_path, monkeypatch):
    from app.config import settings
    from app.storage import (
        commit_html_to_nas_version, copy_nas_version_src, get_nas_version_src_dir,
        get_project_workdir, prepare_flow_source_snapshot, sync_baseline_to_workdir,
    )

    monkeypatch.setattr(settings, "storage_nas_dir", str(tmp_path / "nas"))
    monkeypatch.setattr(settings, "storage_work_dir", str(tmp_path / "work"))
    legacy = get_nas_version_src_dir("tester", "project", 1)
    legacy.mkdir(parents=True)
    business = "<script>window.legacyBusiness = true</script>"
    demo = '<script data-pf-runtime="1">document.addEventListener("submit", event => event.preventDefault())</script>'
    original = f"<body><button>确定</button>{business}{demo}</body>"
    (legacy / "index.html").write_text(original, encoding="utf-8")
    commit_html_to_nas_version("tester", "project", 1, "<body>page only</body>", page_id="screen")
    baseline = sync_baseline_to_workdir("tester", "project", 1, page_id="screen")
    assert (baseline / "index.html").read_text() == "<body>page only</body>"
    assert copy_nas_version_src("tester", "project", 1, 2, page_id="screen") is None
    mounted, _ = prepare_flow_source_snapshot("tester", "project", "flow", [
        {"page_id": "screen", "version_num": 1}, {"page_id": "migrated", "version_num": 1},
    ])
    root = get_project_workdir("tester", "project", page_id="flow")
    assert [item["source_kind"] for item in mounted] == ["single_html", "modular_src"]
    assert (root / mounted[0]["root_path"] / "index.html").read_text() == "<body>page only</body>"
    assert (root / mounted[1]["root_path"] / "index.html").read_text() == f"<body><button>确定</button>{business}</body>"
    assert (legacy / "index.html").read_text() == original


@pytest.mark.asyncio
async def test_v2_flow_assembly_source_mounting_asset_inheritance_and_deletion_independence():
    client = await _login_client("zhangsan")
    try:
        # Upload a shared element image to verify cross-page asset inheritance
        up = await client.post(
            "/api/elements/upload",
            files={"file": ("badge.png", _make_png_bytes((255, 165, 0, 255)), "image/png")},
        )
        assert up.status_code == 200
        img_hash = up.json()["image_hash"]

        prj = (await client.post("/api/projects", json={"name": "联调装配验证"})).json()
        pid = prj["id"]
        p1_id = next(p["id"] for p in prj["pages"] if p["page_type"] == "screen")
        flow_id = next(p["id"] for p in prj["pages"] if p["page_type"] == "flow")
        p2_id = (await client.post(f"/api/projects/{pid}/pages", json={"name": "弹窗页"})).json()["id"]
        p3_unhatched_id = (await client.post(f"/api/projects/{pid}/pages", json={"name": "未孵化页"})).json()["id"]

        # Hatch Page 1 with modular src/ referencing ./assets/<img_hash>.png
        class ModularP1Runner(BaseAgentRunner):
            engine_name = "mod_p1"

            async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
                await emit("thinking", "running", "hatch p1", "", 5)
                (ctx.project_dir / "views").mkdir(exist_ok=True)
                (ctx.project_dir / "views" / "list.js").write_text(
                    f"window.LIST_HTML = '<img src=\"./assets/{img_hash}.png\" />';",
                    encoding="utf-8",
                )
                (ctx.project_dir / "index.html").write_text(
                    "<!DOCTYPE html><html><head><title>P1</title></head>"
                    f'<body><div id="p1-root"><img src="./assets/{img_hash}.png"/></div>'
                    '<script src="./views/list.js"></script></body></html>',
                    encoding="utf-8",
                )
                return "sess-p1"

        with patch("app.run_manager.get_agent_runner", return_value=ModularP1Runner()):
            assert (await client.post(f"/api/pages/{p1_id}/runs", json={"prompt": "孵化列表页"})).status_code == 202
            runs = await _wait_page_run(client, p1_id)
            assert runs[-1]["status"] == "success", f"Run failed: {runs[-1]}"

        # Hatch Page 2 via single-file import-html (no src/ dir -> exercises index.html fallback)
        imp = await client.post(
            f"/api/pages/{p2_id}/import-html",
            json={
                "html": "<!DOCTYPE html><html><head><meta charset='UTF-8'><title>Modal</title></head><body>"
                        "<div id='modal'><h2>规则编辑弹窗</h2><p>弹窗内容区域，用于测试单文件降级挂载</p></div>"
                        "<script data-pf-runtime='1'>window.demo = true</script></body></html>",
                "summary": "导入弹窗页",
            },
        )
        assert imp.status_code == 201

        # Trying to assemble unhatched Page 3 into Flow -> 400
        bad_flow = await client.post(
            f"/api/pages/{flow_id}/runs",
            json={"prompt": "串联未孵化页面", "source_page_ids": [p1_id, p3_unhatched_id]},
        )
        assert bad_flow.status_code == 400

        # Assemble Page 1 + Page 2 into Flow
        captured_ctx: list[AgentRunContext] = []
        captured_manifest: list[dict] = []
        captured_mounted: list[dict] = []

        class FlowCaptureRunner(BaseAgentRunner):
            engine_name = "flow_capture"

            async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
                captured_ctx.append(ctx)
                manifest_path = ctx.project_dir / ".context" / "elements" / "manifest.json"
                manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
                captured_manifest.append(manifest_data)

                mounted_info = {}
                for sp in manifest_data.get("source_pages") or []:
                    sp_dir = ctx.project_dir / sp["root_path"]
                    assert "data-pf-runtime" not in (sp_dir / "index.html").read_text(encoding="utf-8")
                    mounted_info[sp["page_id"]] = {
                        "source_kind": sp["source_kind"],
                        "files": sorted(str(f.relative_to(sp_dir)) for f in sp_dir.rglob("*") if f.is_file()),
                    }
                captured_mounted.append(mounted_info)

                # Verify inherited asset file is present in .context/elements/
                assert (ctx.project_dir / ".context" / "elements" / f"{img_hash}.png").is_file()

                await emit("thinking", "running", "assemble flow", "", 10)
                (ctx.project_dir / "index.html").write_text(
                    "<!DOCTYPE html><html><head><title>Flow V1</title></head>"
                    f'<body><section class="pf-page-p1"><img src="./assets/{img_hash}.png"/></section>'
                    '<section class="pf-page-p2"><h2>规则编辑弹窗</h2><p>弹窗内容区域，支持列表与弹窗交互串联演示</p></section>'
                    '<script data-pf-runtime="1">window.demo = true</script></body></html>',
                    encoding="utf-8",
                )
                return "sess-flow-1"

        with patch("app.run_manager.get_agent_runner", return_value=FlowCaptureRunner()):
            ok_flow = await client.post(
                f"/api/pages/{flow_id}/runs",
                json={"prompt": "点击列表项打开弹窗页", "mode": "create", "source_page_ids": [p1_id, p2_id, p1_id]},
            )
            assert ok_flow.status_code == 202
            runs = await _wait_page_run(client, flow_id)
            assert runs[-1]["status"] == "success", f"Run failed: {runs[-1]}"

        assert len(captured_ctx) == 1
        fctx = captured_ctx[0]
        assert fctx.page_type == "flow"
        assert fctx.generation_mode == "multi_screen"

        # Check source_pages mounting: p1 used src/ (views/list.js + index.html), p2 used index.html fallback
        mounted = captured_mounted[0]
        assert mounted[p1_id]["source_kind"] == "modular_src"
        assert "views/list.js" in mounted[p1_id]["files"]
        assert "index.html" in mounted[p1_id]["files"]
        assert mounted[p2_id]["source_kind"] == "single_html"
        assert "index.html" in mounted[p2_id]["files"]

        # Check manifest inherited_asset_hashes
        assert img_hash in [a["image_hash"] for a in (captured_manifest[0].get("inherited_assets") or [])]

        # Check Generation prompt includes Flow assembly instructions
        cc_prompt = build_generation_prompt(fctx)
        assert ".context/source_pages/" in cc_prompt
        assert ".pf-page-" in cc_prompt
        assert "首次联调组装" in cc_prompt and "【本轮模式：重新设计】" not in cc_prompt
        assert "联调事件隔离" in cc_prompt
        assert len(captured_manifest[0]["source_pages"]) == 2
        assert "data-pf-runtime" in (await client.get(f"/api/pages/{p2_id}/versions/1/preview")).text

        # Flow V1 offline ZIP export includes the inherited asset PNG
        flow_zip = await client.get(f"/api/pages/{flow_id}/versions/1/export")
        assert flow_zip.status_code == 200
        with zipfile.ZipFile(io.BytesIO(flow_zip.content), "r") as zf:
            names = set(zf.namelist())
            assert "index.html" in names
            assert f"assets/{img_hash}.png" in names
            assert b"data-pf-runtime" not in zf.read("index.html")

        class FlowRevisionRunner(BaseAgentRunner):
            async def run(self, ctx, emit):
                assert ctx.baseline_version == 1
                assert "单文件联调增量迭代" in build_generation_prompt(ctx)
                assert not ctx.elements_manifest.get("source_pages")
                assert not list((ctx.project_dir / ".context/source_pages").iterdir())
                assert "规则编辑弹窗" in (ctx.project_dir / "index.html").read_text(encoding="utf-8")
                return "sess-flow-2"

        with patch("app.run_manager.get_agent_runner", return_value=FlowRevisionRunner()):
            revision = await client.post(f"/api/pages/{flow_id}/runs", json={"prompt": "调整跳转", "mode": "revise"})
            assert revision.status_code == 202
            assert (await _wait_page_run(client, flow_id))[-1]["status"] == "success"

        # Deleting Page 2 does NOT break Flow V1 preview or export!
        assert (await client.delete(f"/api/pages/{p2_id}")).status_code == 200
        flow_prev = await client.get(f"/api/pages/{flow_id}/versions/1/preview")
        assert flow_prev.status_code == 200 and "弹窗内容" in flow_prev.text
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_v2_legacy_project_migration_backfill():
    await init_db()
    async with async_session_factory() as db:
        import uuid
        uid = uuid.uuid4().hex[:8]
        legacy_pid = f"prj_legacy_backfill_{uid}"
        legacy_prj = Project(
            id=legacy_pid,
            owner_ldap="zhangsan",
            name="历史老项目",
            current_version=1,
            baseline_version=1,
            session_id="sess-legacy",
        )
        db.add(legacy_prj)
        await db.flush()
        db.add(
            ProjectVersion(
                id=f"ver_legacy_{uid}",
                project_id=legacy_pid,
                page_id=None,
                version_num=1,
                nas_path="versions/v1/index.html",
                prompt_summary="legacy v1",
            )
        )
        db.add(
            Run(
                id=f"run_legacy_{uid}",
                user_ldap="zhangsan",
                project_id=legacy_pid,
                page_id=None,
                prompt="legacy prompt",
                status="success",
            )
        )
        db.add(
            ProjectDesign(
                id=f"dsn_legacy_{uid}",
                project_id=legacy_pid,
                page_id=None,
                name="legacy_png",
                image_hash="a" * 64,
                width=800,
                height=600,
                sort_order=1,
            )
        )
        await db.commit()

    # Run migration twice to verify idempotency
    await _migrate_legacy_projects_to_pages()
    await _migrate_legacy_projects_to_pages()

    async with async_session_factory() as db:
        pages = (
            await db.execute(
                select(ProjectPage)
                .where(ProjectPage.project_id == legacy_pid)
                .order_by(ProjectPage.sort_order.asc())
            )
        ).scalars().all()
        assert len(pages) == 2
        screen_pg = next(p for p in pages if p.page_type == "screen")
        flow_pg = next(p for p in pages if p.page_type == "flow")
        assert screen_pg.current_version == 1
        assert screen_pg.session_id == "sess-legacy"
        assert flow_pg.current_version == 0

        ver = await db.get(ProjectVersion, f"ver_legacy_{uid}")
        run = await db.get(Run, f"run_legacy_{uid}")
        dsn = await db.get(ProjectDesign, f"dsn_legacy_{uid}")
        assert ver.page_id == screen_pg.id
        assert run.page_id == screen_pg.id
        assert dsn.page_id == screen_pg.id


@pytest.mark.asyncio
async def test_page_sfs_run_passes_page_id(monkeypatch):
    import app.sfs_manager as sfs_mod
    seen: list[str] = []

    class FakeSfs:
        async def run(self, ctx, _on_trace):
            seen.append((ctx.project_dir / "input" / "index.html").read_text(encoding="utf-8"))
            headings = sfs_mod._TOP_LEVEL_ORDER[sfs_mod._DEFAULT_SKILL] if isinstance(sfs_mod._TOP_LEVEL_ORDER, dict) else sfs_mod._TOP_LEVEL_ORDER
            draft = "\n\n".join(f"# {i}. {s}\nok" for i, s in enumerate(headings, 1)) + "\n"
            (ctx.project_dir / "SFS-draft.md").write_text(draft, encoding="utf-8")

    monkeypatch.setattr(sfs_mod, "get_agent_runner", lambda _n: FakeSfs())
    client = await _login_client()
    try:
        proj = (await client.post("/api/projects", json={"name": "SFS Page Fix"})).json()
        p2 = (await client.post(f"/api/projects/{proj['id']}/pages", json={"name": "P2"})).json()
        await client.post(f"/api/pages/{p2['id']}/import-html", json={"filename": "p2.html", "html": "<!doctype html><html><body><main>Page2 SFS Target</main></body></html>"})
        run = (await client.post(f"/api/pages/{p2['id']}/sfs-runs", json={"source": "latest", "include_session": False, "instruction": ""})).json()
        for _ in range(60):
            cur = (await client.get(f"/api/sfs-runs/{run['id']}")).json()
            if cur["status"] != "running":
                break
            await asyncio.sleep(0.05)
        assert cur["status"] == "success" and "Page2 SFS Target" in seen[0]
    finally:
        await client.aclose()
