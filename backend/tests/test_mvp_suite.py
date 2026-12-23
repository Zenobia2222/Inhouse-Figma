from __future__ import annotations

import asyncio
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

# Point storage & DB to an isolated temp test directory BEFORE importing app modules
TEST_ROOT = Path(__file__).resolve().parent / ".pytest_runtime"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{(TEST_ROOT / 'test.db').as_posix()}"
os.environ["STORAGE_WORK_DIR"] = str((TEST_ROOT / "work").resolve())
os.environ["STORAGE_NAS_DIR"] = str((TEST_ROOT / "nas").resolve())
os.environ["CC_HOME_ROOT"] = str((TEST_ROOT / "cc_home").resolve())
os.environ["AUTH_LDAP_ENABLED"] = "false"
os.environ["LDAP_MODE"] = "mock"
os.environ["REQUIRE_BYOK"] = "true"
os.environ["RUN_TIMEOUT_SECONDS"] = "60"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings
from app.crypto import encrypt_api_key, mask_api_key
from app.database import init_db, async_session_factory, engine
from app.main import app
from app.models import UserSetting
from app.runners.base import AgentRunContext, BaseAgentRunner, SafeWorkspaceTools, TraceCallback
from app.run_manager import run_manager
from app.sanitizer import sanitize_text
from app.seed_elements import seed_preset_elements
from app.validator import validate_html_artifact


def _make_png_bytes(color=(99, 102, 241, 255)) -> bytes:
    img = Image.new("RGBA", (120, 80), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class SlowMockRunner(BaseAgentRunner):
    """Deterministic async runner used for concurrency, rollback, revert, and SSE tests."""

    engine_name = "mock_slow"

    def __init__(self, delay: float = 0.25, html: str | None = None, fail_exc: Exception | None = None):
        self.delay = delay
        self.html = html
        self.fail_exc = fail_exc
        self.seen_contexts: list[AgentRunContext] = []

    async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
        self.seen_contexts.append(ctx)
        await emit("thinking", "running", f"规划项目 {ctx.project_id}", f"Key check sk-secret123456789012", 10)
        await asyncio.sleep(self.delay * 0.4)
        await emit("read", "success", "读取工作区与图元", f"elements={len(ctx.elements_manifest.get('elements', []))}", 15)
        await asyncio.sleep(self.delay * 0.6)
        if self.fail_exc:
            raise self.fail_exc
        html_to_write = self.html or (
            "<!DOCTYPE html><html><head><meta charset='UTF-8'><title>Demo</title>"
            "<style>body{font-family:sans-serif;}</style></head>"
            f"<body><main data-project='{ctx.project_id}'><h1>{ctx.prompt}</h1>"
            "<svg xmlns='http://www.w3.org/2000/svg' width='24' height='24'><circle cx='12' cy='12' r='10'/></svg>"
            "<button onclick=\"document.body.dataset.clicked='1'\">Click</button></main></body></html>"
        )
        tools = SafeWorkspaceTools(ctx.project_dir)
        tools.write_file("index.html", html_to_write)
        await emit("edit", "success", "写入 index.html", f"wrote {len(html_to_write)} chars", 20)
        return ctx.session_id or f"sess_{ctx.project_id}"


@pytest_asyncio.fixture(scope="module", autouse=True)
async def setup_test_env():
    import shutil

    await engine.dispose()
    if TEST_ROOT.exists():
        shutil.rmtree(TEST_ROOT, ignore_errors=True)
    TEST_ROOT.mkdir(parents=True, exist_ok=True)
    await init_db()
    await run_manager.recover_orphaned_runs()
    async with async_session_factory() as db:
        await seed_preset_elements(db)
        # Seed per-user BYOK keys for run/concurrency tests; keep admin unconfigured for BYOK tests
        for demo_uid in ("zhangsan", "lisi", "wangwu"):
            if not await db.get(UserSetting, demo_uid):
                dummy_key = f"sk-test-{demo_uid}-1234567890"
                db.add(
                    UserSetting(
                        user_ldap=demo_uid,
                        api_key_encrypted=encrypt_api_key(dummy_key),
                        api_key_masked=mask_api_key(dummy_key),
                    )
                )
        await db.commit()
    yield
    await engine.dispose()
    shutil.rmtree(TEST_ROOT, ignore_errors=True)


async def _login_client(username: str, password: str = "123456") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    resp = await client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return client


@pytest.mark.asyncio
async def test_us01_auth_and_unauthenticated_blocking():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as anon:
        for path in ["/api/auth/me", "/api/projects", "/api/elements", "/api/config/runtime", "/api/user/api-key"]:
            r = await anon.get(path)
            assert r.status_code == 401

        bad = await anon.post("/api/auth/login", json={"username": "zhangsan", "password": "wrong"})
        assert bad.status_code == 401
        assert "Traceback" not in bad.text

        ok = await anon.post("/api/auth/login", json={"username": "zhangsan", "password": "123456"})
        assert ok.status_code == 200
        assert ok.json()["ldap_username"] == "zhangsan"

        me = await anon.get("/api/auth/me")
        assert me.status_code == 200

        await anon.post("/api/auth/logout")
        me2 = await anon.get("/api/auth/me")
        assert me2.status_code == 401


@pytest.mark.asyncio
async def test_us02_multi_user_isolation_and_workspace_security():
    c_a = await _login_client("zhangsan")
    c_b = await _login_client("lisi")
    try:
        r = await c_a.post("/api/projects", json={"name": "张三的机密原型"})
        assert r.status_code == 201
        pid = r.json()["id"]

        # User B must NOT be able to view, rename, delete, or run User A's project
        assert (await c_b.get(f"/api/projects/{pid}")).status_code == 404
        assert (await c_b.patch(f"/api/projects/{pid}", json={"name": "hack"})).status_code == 404
        assert (await c_b.delete(f"/api/projects/{pid}")).status_code == 404
        assert (await c_b.post(f"/api/projects/{pid}/runs", json={"prompt": "hi"})).status_code == 404

        # SafeWorkspaceTools blocks path traversal and .context writes
        tools = SafeWorkspaceTools(TEST_ROOT / "work" / "zhangsan" / pid)
        with pytest.raises(PermissionError):
            tools.read_file("../../secrets.txt")
        with pytest.raises(PermissionError):
            tools.write_file(".context/elements/manifest.json", "tampered")
    finally:
        await c_a.aclose()
        await c_b.aclose()


@pytest.mark.asyncio
async def test_concurrency_same_project_multi_tab_race_and_delete_lock():
    """
    多开并发核心测试 1：
    对同一个项目瞬间并发发起 12 个生成请求（模拟多标签页狂点/多开并发），
    必须严格只有 1 个请求拿到原子锁返回 202，其余 11 个全部被 409 拦截；
    且运行中尝试删除该项目必须返回 409！
    """
    client = await _login_client("zhangsan")
    runner = SlowMockRunner(delay=0.35)
    try:
        proj = (await client.post("/api/projects", json={"name": "并发互斥测试项目"})).json()
        pid = proj["id"]

        with patch("app.run_manager.get_agent_runner", return_value=runner):
            responses = await asyncio.gather(
                *[
                    client.post(f"/api/projects/{pid}/runs", json={"prompt": f"并发请求 #{i}"})
                    for i in range(12)
                ]
            )
            codes = [r.status_code for r in responses]
            assert codes.count(202) == 1, f"Expected exactly 1 winner, got {codes}"
            assert codes.count(409) == 11, f"Expected 11 conflicts, got {codes}"

            # While running, delete MUST be blocked with 409
            del_resp = await client.delete(f"/api/projects/{pid}")
            assert del_resp.status_code == 409

            # Wait for winner to finish
            winner_run_id = [r.json()["id"] for r in responses if r.status_code == 202][0]
            for _ in range(40):
                p_now = (await client.get(f"/api/projects/{pid}")).json()
                if not p_now["is_running"]:
                    break
                await asyncio.sleep(0.05)

            p_final = (await client.get(f"/api/projects/{pid}")).json()
            assert p_final["is_running"] is False
            assert p_final["current_version"] == 1

            # Verify Trace redaction (sk-secret123456789012 MUST be scrubbed)
            report = await client.get(f"/api/runs/{winner_run_id}/error-report")
            assert report.status_code == 200
            assert "sk-secret123456789012" not in report.text
            assert "[REDACTED_API_KEY]" in report.text
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_concurrency_multi_user_multi_project_parallel_execution():
    """
    多开并发核心测试 2：
    3 个不同 LDAP 用户同时在 5 个独立项目上并行运行 AI 生成任务，
    验证真正并发执行、零串数据、零版本冲突、各自独立落盘 V1！
    """
    c1 = await _login_client("zhangsan")
    c2 = await _login_client("lisi")
    c3 = await _login_client("wangwu")
    runner = SlowMockRunner(delay=0.25)
    try:
        pairs = [
            (c1, (await c1.post("/api/projects", json={"name": "并发项目A1"})).json()["id"], "需求A1"),
            (c1, (await c1.post("/api/projects", json={"name": "并发项目A2"})).json()["id"], "需求A2"),
            (c2, (await c2.post("/api/projects", json={"name": "并发项目B1"})).json()["id"], "需求B1"),
            (c2, (await c2.post("/api/projects", json={"name": "并发项目B2"})).json()["id"], "需求B2"),
            (c3, (await c3.post("/api/projects", json={"name": "并发项目C1"})).json()["id"], "需求C1"),
        ]

        with patch("app.run_manager.get_agent_runner", return_value=runner):
            starts = await asyncio.gather(
                *[c.post(f"/api/projects/{pid}/runs", json={"prompt": prompt}) for c, pid, prompt in pairs]
            )
            assert all(r.status_code == 202 for r in starts)

            # Wait for all 5 parallel runs to complete
            for _ in range(50):
                states = await asyncio.gather(*[c.get(f"/api/projects/{pid}") for c, pid, _ in pairs])
                if all(not s.json()["is_running"] for s in states):
                    break
                await asyncio.sleep(0.05)

            for c, pid, prompt in pairs:
                p = (await c.get(f"/api/projects/{pid}")).json()
                assert p["is_running"] is False
                assert p["current_version"] == 1
                html = (await c.get(f"/api/projects/{pid}/versions/1/preview")).text
                assert prompt in html
                assert f"data-project='{pid}'" in html
    finally:
        await c1.aclose()
        await c2.aclose()
        await c3.aclose()


@pytest.mark.asyncio
async def test_sse_afterseq_replay_and_concurrent_subscribers():
    """
    多开并发核心测试 3（US-07）：
    模拟多标签页同时订阅同一个任务的 SSE 流 + 刷新后带 afterSeq 补推，
    验证事件 seq 严格递增无遗漏无重复！
    """
    client = await _login_client("zhangsan")
    runner = SlowMockRunner(delay=0.2)
    try:
        pid = (await client.post("/api/projects", json={"name": "SSE补推测试"})).json()["id"]
        with patch("app.run_manager.get_agent_runner", return_value=runner):
            run_id = (await client.post(f"/api/projects/{pid}/runs", json={"prompt": "SSE流测试"})).json()["id"]

            async def collect(after_seq: int) -> list[int]:
                seqs = []
                async for item in run_manager.stream_events(run_id, after_seq=after_seq):
                    if item["event"] == "trace":
                        seqs.append(json.loads(item["data"])["seq"])
                    elif item["event"] == "done":
                        break
                return seqs

            # Two concurrent live subscribers + one delayed afterSeq=2 subscriber
            async def delayed_collect():
                await asyncio.sleep(0.12)
                return await collect(after_seq=2)

            s1, s2, s3 = await asyncio.gather(collect(0), collect(0), delayed_collect())
            assert len(s1) >= 4
            assert s1 == sorted(set(s1))
            assert s1 == s2
            assert all(seq > 2 for seq in s3)
            assert s3 == [x for x in s1 if x > 2]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_us03_us04_us08_shared_elements_permissions_soft_delete_and_zip_export():
    c_a = await _login_client("zhangsan")
    c_b = await _login_client("lisi")
    try:
        # 6 preset elements seeded
        presets = (await c_a.get("/api/elements")).json()
        assert len(presets) >= 6

        # Upload PNG -> immutable SHA-256 hash
        up = await c_a.post(
            "/api/elements/upload",
            files={"file": ("demo.png", _make_png_bytes((34, 211, 238, 255)), "image/png")},
        )
        assert up.status_code == 200
        img_hash = up.json()["image_hash"]

        # User A creates shared element
        created = (
            await c_a.post(
                "/api/elements",
                json={
                    "name": "自定义审批徽章",
                    "category": "流程审批",
                    "description": "展示审批状态的自定义控件示意图",
                    "image_hash": img_hash,
                },
            )
        ).json()
        eid = created["id"]

        # User B can read it, but CANNOT edit or delete it (403)
        b_list = (await c_b.get("/api/elements")).json()
        assert any(e["id"] == eid and e["can_edit"] is False for e in b_list)
        assert (await c_b.put(f"/api/elements/{eid}", json={"name": "篡改"})).status_code == 403
        assert (await c_b.delete(f"/api/elements/{eid}")).status_code == 403

        # User A generates a prototype referencing this element PNG
        prj_a = (await c_a.post("/api/projects", json={"name": "含图元导出测试"})).json()
        pid = prj_a["id"]
        page_id_a = next(pg["id"] for pg in prj_a["pages"] if pg["page_type"] == "screen")
        html_with_img = (
            "<!DOCTYPE html><html><head><meta charset='UTF-8'><title>WithAsset</title></head>"
            f"<body><h1>企业级图元展示原型 Demo</h1><img src='./assets/{img_hash}.png' alt='badge'/></body></html>"
        )
        runner = SlowMockRunner(delay=0.05, html=html_with_img)
        with patch("app.run_manager.get_agent_runner", return_value=runner):
            r = await c_a.post(f"/api/projects/{pid}/runs", json={"prompt": "使用徽章图元", "element_ids": [eid]})
            assert r.status_code == 202
            for _ in range(40):
                if not (await c_a.get(f"/api/projects/{pid}")).json()["is_running"]:
                    break
                await asyncio.sleep(0.05)

        # Verify .context/elements/manifest.json snapshot was written for Agent
        manifest_file = settings.work_path / "zhangsan" / pid / "pages" / page_id_a / ".context" / "elements" / "manifest.json"
        assert manifest_file.exists()
        mdata = json.loads(manifest_file.read_text(encoding="utf-8"))
        assert mdata["elements"][0]["image_hash"] == img_hash

        # Soft delete element -> disappears from list, BUT historical preview & ZIP export still work!
        assert (await c_a.delete(f"/api/elements/{eid}")).status_code == 200
        assert all(e["id"] != eid for e in (await c_a.get("/api/elements")).json())

        # Preview inlines Base64 data URI so sandboxed iframe never breaks
        prev_html = (await c_a.get(f"/api/projects/{pid}/versions/1/preview")).text
        assert "data:image/png;base64," in prev_html

        # Offline Export returns ZIP with index.html (with offline CSP) + assets/<hash>.png
        exp = await c_a.get(f"/api/projects/{pid}/versions/1/export")
        assert exp.status_code == 200
        assert "application/zip" in exp.headers["content-type"]
        with zipfile.ZipFile(io.BytesIO(exp.content), "r") as zf:
            names = set(zf.namelist())
            assert "index.html" in names
            assert f"assets/{img_hash}.png" in names
            idx_html = zf.read("index.html").decode("utf-8")
            assert "Content-Security-Policy" in idx_html
    finally:
        await c_a.aclose()
        await c_b.aclose()


@pytest.mark.asyncio
async def test_us05_us06_validation_gate_rollback_revert_and_timeout():
    client = await _login_client("zhangsan")
    try:
        prj_b = (await client.post("/api/projects", json={"name": "校验回滚与Revert测试"})).json()
        pid = prj_b["id"]
        page_id_b = next(pg["id"] for pg in prj_b["pages"] if pg["page_type"] == "screen")

        # 1. Valid V1 (no external assets -> single HTML offline export)
        r1 = SlowMockRunner(delay=0.05, html="<!DOCTYPE html><html><head><title>V1</title></head><body><h1>VERSION_ONE</h1></body></html>")
        with patch("app.run_manager.get_agent_runner", return_value=r1):
            await client.post(f"/api/projects/{pid}/runs", json={"prompt": "生成V1"})
            for _ in range(40):
                if not (await client.get(f"/api/projects/{pid}")).json()["is_running"]:
                    break
                await asyncio.sleep(0.05)

        p1 = (await client.get(f"/api/projects/{pid}")).json()
        assert p1["current_version"] == 1
        orig_session = p1["session_id"]
        assert orig_session

        # Unified offline ZIP export check (even without image assets -> index.html inside ZIP)
        exp_v1 = await client.get(f"/api/projects/{pid}/versions/1/export")
        assert exp_v1.status_code == 200
        assert "application/zip" in exp_v1.headers["content-type"]
        with zipfile.ZipFile(io.BytesIO(exp_v1.content)) as zf:
            assert "index.html" in zf.namelist()
            exported_html = zf.read("index.html").decode("utf-8")
            assert "Content-Security-Policy" in exported_html
            assert "VERSION_ONE" in exported_html

        # 2. Invalid external CDN HTML -> validation FAILS -> auto rollback to V1!
        bad_html = "<!DOCTYPE html><html><head><script src='https://cdn.evil.com/x.js'></script></head><body>BAD</body></html>"
        r_bad = SlowMockRunner(delay=0.05, html=bad_html)
        with patch("app.run_manager.get_agent_runner", return_value=r_bad):
            await client.post(f"/api/projects/{pid}/runs", json={"prompt": "带外链的坏版本"})
            for _ in range(40):
                if not (await client.get(f"/api/projects/{pid}")).json()["is_running"]:
                    break
                await asyncio.sleep(0.05)

        p_after_bad = (await client.get(f"/api/projects/{pid}")).json()
        assert p_after_bad["current_version"] == 1
        page_html = settings.work_path / "zhangsan" / pid / "pages" / page_id_b / "index.html"
        assert "VERSION_ONE" in page_html.read_text(encoding="utf-8")

        # 3. Valid V2
        r2 = SlowMockRunner(delay=0.05, html="<!DOCTYPE html><html><head><title>V2</title></head><body><h1>VERSION_TWO</h1></body></html>")
        with patch("app.run_manager.get_agent_runner", return_value=r2):
            await client.post(f"/api/projects/{pid}/runs", json={"prompt": "升级到V2"})
            for _ in range(40):
                if not (await client.get(f"/api/projects/{pid}")).json()["is_running"]:
                    break
                await asyncio.sleep(0.05)
        assert (await client.get(f"/api/projects/{pid}")).json()["current_version"] == 2

        # 4. Revert baseline to V1 -> retains session_id + sets pending_revert_note + restores workdir to V1
        rev = (await client.post(f"/api/projects/{pid}/baseline", json={"version_num": 1})).json()
        assert rev["baseline_version"] == 1
        assert rev["session_id"] == orig_session
        assert rev["pending_revert_note"] and "V1" in rev["pending_revert_note"]
        assert "VERSION_ONE" in page_html.read_text(encoding="utf-8")

        # 5. Iterate from reverted baseline -> runner sees preserved session_id + revert anchor -> commits V3
        r3 = SlowMockRunner(delay=0.05, html="<!DOCTYPE html><html><head><title>V3</title></head><body><h1>VERSION_THREE</h1></body></html>")
        with patch("app.run_manager.get_agent_runner", return_value=r3):
            await client.post(f"/api/projects/{pid}/runs", json={"prompt": "基于V1继续改V3"})
            for _ in range(40):
                if not (await client.get(f"/api/projects/{pid}")).json()["is_running"]:
                    break
                await asyncio.sleep(0.05)

        assert r3.seen_contexts[0].session_id == orig_session
        assert r3.seen_contexts[0].pending_revert_note is not None
        assert (await client.get(f"/api/projects/{pid}")).json()["current_version"] == 3

        # 6. Hard timeout auto-rollback test
        old_timeout = settings.run_timeout_seconds
        settings.run_timeout_seconds = 1
        r_hang = SlowMockRunner(delay=5.0)
        try:
            with patch("app.run_manager.get_agent_runner", return_value=r_hang):
                run_t = (await client.post(f"/api/projects/{pid}/runs", json={"prompt": "模拟超时"})).json()
                for _ in range(60):
                    if not (await client.get(f"/api/projects/{pid}")).json()["is_running"]:
                        break
                    await asyncio.sleep(0.05)
                runs = (await client.get(f"/api/projects/{pid}/runs")).json()
                t_run = [x for x in runs if x["id"] == run_t["id"]][0]
                assert t_run["status"] == "timeout"
                assert "VERSION_THREE" in page_html.read_text(encoding="utf-8")
        finally:
            settings.run_timeout_seconds = old_timeout
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_locked_sonnet_runtime_and_byok_masking():
    client = await _login_client("admin", "admin123")
    try:
        from app.config import settings as app_settings

        runtime = (await client.get("/api/config/runtime")).json()
        assert runtime["engine_type"] == app_settings.protoforge_runner_engine
        assert runtime["engine_type"] in ("auto", "codex_cli", "cc_cli")
        assert runtime["locked_model"]

        # Verify per-user BYOK save only returns masked key and never leaks plaintext
        put_res = await client.put("/api/user/api-key", json={"api_key": "sk-test-byok-secret-123456"})
        assert put_res.status_code == 200
        body = put_res.json()
        assert body["configured"] is True
        assert body["engine_type"] == app_settings.protoforge_runner_engine
        assert "api_key_encrypted" not in body
        assert "sk-test-byok-secret-123456" not in json.dumps(body)

        get_res = (await client.get("/api/user/api-key")).json()
        assert get_res["configured"] is True
        assert "sk-test-byok-secret-123456" not in json.dumps(get_res)

        del_res = await client.delete("/api/user/api-key")
        assert del_res.status_code == 200
        assert (await client.get("/api/user/api-key")).json()["configured"] is False
    finally:
        await client.aclose()


def test_validator_and_sanitizer_unit():
    # Inline SVG XML namespace MUST be allowed (with substantive body text)
    good = "<!DOCTYPE html><html><body><h1>企业级研发发布审批工作台</h1><svg xmlns='http://www.w3.org/2000/svg'><rect width='10' height='10'/></svg></body></html>"
    assert validate_html_artifact(good).ok is True

    # External CDN script/link MUST be blocked
    bad_cdn = "<!DOCTYPE html><html><head><link rel='stylesheet' href='https://cdn.tailwindcss.com'></head><body><h1>hello world demo</h1></body></html>"
    assert validate_html_artifact(bad_cdn).ok is False

    # Unreplaced skeleton placeholder comments MUST be blocked
    skeleton = "<!DOCTYPE html><html><head><style>body{background:#000}</style></head><body><!--BODY--><script>/*SCRIPT*/</script></body></html>"
    assert validate_html_artifact(skeleton).ok is False

    # Sanitizer scrubs keys & paths
    s = sanitize_text("Bearer sk-abcdef1234567890123 at E:\\MVP2\\secret\\file.txt")
    assert "sk-abcdef" not in s
    assert "E:\\MVP2" not in s


@pytest.mark.asyncio
async def test_import_existing_html():
    client = await _login_client("zhangsan")
    try:
        pid = (await client.post("/api/projects", json={"name": "HTML导入测试项目"})).json()["id"]

        # Invalid external CDN HTML must be rejected with 400
        bad = await client.post(
            f"/api/projects/{pid}/import-html",
            json={
                "filename": "bad.html",
                "html": "<!DOCTYPE html><html><head><script src='https://cdn.example.com/a.js'></script></head><body><h1>外部脚本测试页面</h1></body></html>",
            },
        )
        assert bad.status_code == 400

        # Valid standalone offline HTML commits V1 cleanly
        good_html = "<!DOCTYPE html><html><head><meta charset='UTF-8'><title>导入台账</title><style>body{margin:0;font-family:sans-serif}</style></head><body><main><h1>已导入的设备管理高保真原型</h1><button>新增设备</button></main></body></html>"
        ok = await client.post(
            f"/api/projects/{pid}/import-html",
            json={"filename": "legacy_demo.html", "html": good_html},
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["project"]["current_version"] == 1
        assert body["version"]["version_num"] == 1
        assert "legacy_demo.html" in body["version"]["prompt_summary"]

        prev = await client.get(f"/api/projects/{pid}/versions/1/preview")
        assert prev.status_code == 200
        assert "已导入的设备管理高保真原型" in prev.text
    finally:
        await client.aclose()
