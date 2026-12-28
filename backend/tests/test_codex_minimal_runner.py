from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.harness import build_minimal_codex_prompt, write_atomic_codex_config
from app.runners import CodexCLIRunner, get_agent_runner
from app.runners.base import AgentRunContext


def test_runner_registry_always_returns_codex() -> None:
    assert isinstance(get_agent_runner("codex_cli"), CodexCLIRunner)
    for engine in ("auto", "cc_cli", "direct_anthropic", "static_batch", "unknown"):
        assert isinstance(get_agent_runner(engine), CodexCLIRunner)
    assert get_agent_runner("codex_cli").engine_name == "codex_cli"


def test_isolated_codex_config_toml_has_responses_and_no_plaintext_key(tmp_path: Path) -> None:
    secret_key = "sk-codex-super-secret-key-999"
    codex_home = tmp_path / ".codex"
    for suffix in ("", "/", "/v1", "/v1/"):
        write_atomic_codex_config(codex_home, "https://ai-gw.example.com" + suffix)
        assert 'base_url = "https://ai-gw.example.com/v1"' in (codex_home / "config.toml").read_text()
    cfg_path = codex_home / "config.toml"
    assert cfg_path.exists()
    text = cfg_path.read_text(encoding="utf-8")
    assert 'approval_policy = "never"' in text
    assert 'sandbox_mode = "workspace-write"' in text
    assert 'model_provider = "protoforge"' in text
    assert 'base_url = "https://ai-gw.example.com/v1"' in text
    assert 'env_key = "OPENAI_API_KEY"' in text
    assert 'wire_api = "responses"' in text
    assert secret_key not in text


def test_minimal_codex_prompt_zero_harness_and_dynamic_context(tmp_path: Path) -> None:
    elem_dir = tmp_path / ".context" / "elements"
    elem_dir.mkdir(parents=True, exist_ok=True)
    (elem_dir / "reference_design.png").write_bytes(b"png")
    (elem_dir / "manifest.json").write_text("{}", encoding="utf-8")

    ctx = AgentRunContext(
        run_id="r_codex",
        project_id="prj_1",
        user_ldap="zhangsan",
        project_dir=tmp_path,
        prompt="做一个深色医疗监控页",
        session_id=None,
        baseline_version=0,
        pending_revert_note="已回退至 V1",
        viewport_width=1920,
        viewport_height=1200,
        mastergo_bundle_id="mgb_abc123",
        extra_prompt="LEGACY_EXTRA_PROMPT_SHOULD_NOT_APPEAR",
        file_layout="four_files",
        early_stop=True,
    )
    prompt = build_minimal_codex_prompt(ctx, [elem_dir / "reference_design.png"])
    assert "1920×1200" in prompt
    assert "index.html" in prompt
    assert "./assets/<hash>.(png|svg)" in prompt
    assert "npm install" in prompt
    assert "apply_patch" in prompt
    assert ".context/mastergo/index.json" in prompt
    assert ".context/mastergo/sections/chunk_*.json" in prompt
    assert "当前目录 `./assets/` 下" in prompt
    assert "-i" in prompt
    assert ".context/elements/manifest.json" in prompt
    assert "已回退至 V1" in prompt
    assert "【用户需求】\n做一个深色医疗监控页" in prompt

    # Verify ZERO legacy harness instructions leak in
    for legacy in (
        "LEGACY_EXTRA_PROMPT_SHOULD_NOT_APPEAR",
        "data.js",
        "app.js",
        "data-pf-logic",
        "运行时执行骨架",
        "收尾与单次纠错预算",
    ):
        assert legacy not in prompt


class _FakeStreamReader:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = list(lines)
        self._idx = 0

    def __aiter__(self):
        return self

    async def __anext__(self) -> bytes:
        if self._idx >= len(self._lines):
            raise StopAsyncIteration
        val = self._lines[self._idx]
        self._idx += 1
        return val

    async def read(self, _n: int = -1) -> bytes:
        if self._idx >= len(self._lines):
            return b""
        val = b"".join(self._lines[self._idx :])
        self._idx = len(self._lines)
        return val


class _FakeStdin:
    def __init__(self) -> None:
        self.written = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        self.written.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class _FakeProcess:
    def __init__(self, stdout_lines: list[bytes], returncode: int = 0) -> None:
        self.stdin = _FakeStdin()
        self.stdout = _FakeStreamReader(stdout_lines)
        self.stderr = _FakeStreamReader([])
        self.returncode = returncode
        self.pid = 42424

    async def wait(self) -> int:
        return self.returncode


@pytest.mark.asyncio
async def test_codex_cli_runner_exec_and_resume_ndjson_trace(tmp_path: Path) -> None:
    user_home = tmp_path / "home"
    proj_dir = tmp_path / "proj"
    ref_dir = proj_dir / ".context" / "elements"
    ref_dir.mkdir(parents=True, exist_ok=True)
    ref_png = ref_dir / "reference_design.png"
    ref_png.write_bytes(b"fake-png")

    ndjson_events = [
        {"type": "thread.started", "thread_id": "thr_codex_001"},
        {"type": "item.completed", "item": {"type": "reasoning", "text": "分析布局与配色"}},
        {"type": "item.completed", "item": {"type": "command_execution", "command": "ls -la", "exit_code": 0}},
        {"type": "item.completed", "item": {"type": "file_change", "changes": [{"path": "index.html"}]}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "已完成 index.html 生成"}},
    ]
    ndjson_events.append({"type": "turn.completed"})
    stdout_bytes = [(json.dumps(ev, ensure_ascii=False) + "\n").encode("utf-8") for ev in ndjson_events]

    captured_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def fake_create_subprocess_exec(*args: Any, **kwargs: Any) -> _FakeProcess:
        captured_calls.append((args, kwargs))
        return _FakeProcess(stdout_bytes, returncode=0)

    emitted: list[tuple[str, str, str, str]] = []

    async def fake_emit(card_type: str, card_status: str, title: str, detail: str = "", ms: int = 0) -> None:
        emitted.append((card_type, card_status, title, detail))

    runner = CodexCLIRunner()
    ctx_new = AgentRunContext(
        run_id="r1",
        project_id="p1",
        user_ldap="zhangsan",
        project_dir=proj_dir,
        prompt="生成首页",
        session_id=None,
        baseline_version=0,
        pending_revert_note=None,
        model_name="GPT-6.3-Astra",
        gateway_base_url="https://ai-gw.example.com",
        api_key="sk-secret-abc",
        user_home_dir=user_home,
        page_id="page_1",
        viewport_width=1920,
        viewport_height=1200,
    )

    with patch(
        "app.harness.codex_adapter.asyncio.create_subprocess_exec", side_effect=fake_create_subprocess_exec
    ):
        tid = await runner.run(ctx_new, fake_emit)

    assert tid == "thr_codex_001"
    args_new, kwargs_new = captured_calls[0]
    assert list(args_new[:4]) == [
        "codex",
        "exec",
        "--json",
        "--skip-git-repo-check",
    ]
    assert "--dangerously-bypass-approvals-and-sandbox" not in args_new
    assert "-i" in args_new and str(ref_png) in args_new
    assert args_new[-1] == "-"
    assert kwargs_new["env"]["OPENAI_API_KEY"] == "sk-secret-abc"
    assert kwargs_new["env"]["OPENAI_BASE_URL"] == "https://ai-gw.example.com/v1"
    home = Path(kwargs_new["env"]["CODEX_HOME"])
    assert home.is_relative_to(user_home / ".codex" / "pages")
    config = (home / "config.toml").read_text()
    assert "sk-secret-abc" not in config
    assert 'sandbox_mode = "workspace-write"' in config

    # Verify TraceCallback mapping
    card_types = [e[0] for e in emitted]
    assert "thinking" in card_types
    assert "read" in card_types
    assert "edit" in card_types

    # Test resume invocation when session_id is present & baseline_version > 0
    ctx_resume = AgentRunContext(
        run_id="r2",
        project_id="p1",
        user_ldap="zhangsan",
        project_dir=proj_dir,
        prompt="把按钮改成绿色",
        session_id="thr_codex_001",
        baseline_version=1,
        pending_revert_note=None,
        model_name="GPT-6.3-Astra",
        gateway_base_url="https://ai-gw.example.com",
        api_key="sk-secret-abc",
        user_home_dir=user_home,
        page_id="page_1",
    )
    with patch(
        "app.harness.codex_adapter.asyncio.create_subprocess_exec", side_effect=fake_create_subprocess_exec
    ):
        tid2 = await runner.run(ctx_resume, fake_emit)

    assert tid2 == "thr_codex_001"
    args_res, _ = captured_calls[1]
    assert list(args_res) == [
        "codex",
        "exec",
        "resume",
        "--json",
        "--skip-git-repo-check",
        "-m",
        "GPT-6.3-Astra",
        "-i", str(ref_png),
        "thr_codex_001",
        "-",
    ]


def test_sync_workdir_assets_to_project_crops_and_resolve_svg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    from app.config import settings
    from app.storage import (
        resolve_project_asset_image_path,
        sync_workdir_assets_to_project_crops,
    )

    nas_dir = tmp_path / "nas"
    work_dir = tmp_path / "workdir"
    assets_dir = work_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "storage_nas_dir", str(nas_dir))

    svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"><circle cx="12" cy="12" r="10"/></svg>'
    svg_hash = hashlib.sha256(svg_bytes).hexdigest()
    svg_file = assets_dir / f"{svg_hash}.svg"
    svg_file.write_bytes(svg_bytes)

    # Invalid filename & oversized asset should be skipped
    (assets_dir / "not-a-hash.svg").write_bytes(svg_bytes)
    oversized_hash = "b" * 64
    (assets_dir / f"{oversized_hash}.png").write_bytes(b"x" * (10 * 1024 * 1024 + 1))

    synced = sync_workdir_assets_to_project_crops("zhangsan", "prj_sync1", work_dir)
    assert synced == 1

    resolved = resolve_project_asset_image_path("zhangsan", "prj_sync1", svg_hash)
    assert resolved.exists()
    assert resolved.suffix == ".svg"
    assert resolved.read_bytes() == svg_bytes

    # Calling again is idempotent (already exists in crops/)
    assert sync_workdir_assets_to_project_crops("zhangsan", "prj_sync1", work_dir) == 0
    assert not resolve_project_asset_image_path("zhangsan", "prj_sync1", oversized_hash).exists()


@pytest.mark.asyncio
async def test_settings_api_reports_codex_engine_and_frozen_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    import httpx

    test_root = Path(__file__).resolve().parent / ".pytest_runtime"
    os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{(test_root / 'test.db').as_posix()}")
    os.environ.setdefault("STORAGE_WORK_DIR", str((test_root / "work").resolve()))
    os.environ.setdefault("STORAGE_NAS_DIR", str((test_root / "nas").resolve()))
    os.environ.setdefault("CC_HOME_ROOT", str((test_root / "cc_home").resolve()))
    os.environ.setdefault("AUTH_LDAP_ENABLED", "false")
    os.environ.setdefault("LDAP_MODE", "mock")

    from app.database import init_db
    from app.main import app
    from app.runners.codex_cli import CODEX_FROZEN_PROMPT_CONTRACT

    await init_db()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        login = await client.post("/api/auth/login", json={"username": "zhangsan", "password": "123456"})
        assert login.status_code == 200

        monkeypatch.setattr("app.main.settings.protoforge_runner_engine", "codex_cli")
        resp = await client.get("/api/settings")
        assert resp.status_code == 200
        data = resp.json()
        assert data["engine_type"] == "codex_cli"
        assert data["gen_default_rules_prompt"] == ""
        assert data["gen_contract_prompt"] == CODEX_FROZEN_PROMPT_CONTRACT
        assert "Codex CLI 零 Harness 冻结模式" in data["gen_contract_prompt"]
        assert "view_image" in data["gen_contract_prompt"]
        assert "npm install" in data["gen_contract_prompt"]
        assert "apply_patch" in data["gen_contract_prompt"]

        monkeypatch.setattr("app.main.settings.protoforge_runner_engine", "cc_cli")
        resp_cc = await client.get("/api/settings")
        assert resp_cc.status_code == 200
        data_cc = resp_cc.json()
        assert data_cc["engine_type"] == "codex_cli"
        assert data_cc["gen_default_rules_prompt"] == ""

        resp_rt = await client.get("/api/config/runtime")
        assert resp_rt.status_code == 200
        assert resp_rt.json()["engine_type"] == "codex_cli"


def test_settings_loads_runner_engine_from_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings

    monkeypatch.delenv("PROTOFORGE_RUNNER_ENGINE", raising=False)
    env_file = tmp_path / ".env.test"
    env_file.write_text("PROTOFORGE_RUNNER_ENGINE=cc_cli\nLLM_DEFAULT_ENGINE=cc_cli\n", encoding="utf-8")
    loaded = Settings(_env_file=str(env_file))
    assert loaded.llm_default_engine == "codex_cli"
    assert loaded.protoforge_runner_engine == "codex_cli"

    env_default = tmp_path / ".env.empty"
    env_default.write_text("", encoding="utf-8")
    loaded_default = Settings(_env_file=str(env_default))
    assert loaded_default.protoforge_runner_engine == "codex_cli"
    assert loaded_default.codex_model_id == "uih-oa-6.3"


def test_humanize_error_classifies_concurrency_and_rate_limit() -> None:
    from app.sanitizer import humanize_error

    for raw in (
        "APIError: Concurrency limit exceeded for account",
        "HTTP 429 rate limit reached",
        "gateway_concurrency_limit",
    ):
        msg = humanize_error(raw)
        assert "并发数已达上限" in msg
        assert "无法连接至内网" not in msg


@pytest.mark.asyncio
async def test_auto_mode_routes_plain_and_mastergo_v1_to_codex_with_codex_model_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    import httpx

    test_root = Path(__file__).resolve().parent / ".pytest_runtime"
    os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{(test_root / 'test.db').as_posix()}")
    os.environ.setdefault("STORAGE_WORK_DIR", str((test_root / "work").resolve()))
    os.environ.setdefault("STORAGE_NAS_DIR", str((test_root / "nas").resolve()))
    os.environ.setdefault("CC_HOME_ROOT", str((test_root / "cc_home").resolve()))
    os.environ.setdefault("AUTH_LDAP_ENABLED", "false")
    os.environ.setdefault("LDAP_MODE", "mock")

    from app.config import settings as app_settings
    from app.crypto import encrypt_api_key, mask_api_key
    from app.database import async_session_factory, init_db
    from app.main import app
    from app.models import MasterGoBundle, UserSetting, utcnow
    from app.runners.base import BaseAgentRunner, TraceCallback

    await init_db()
    monkeypatch.setattr(app_settings, "protoforge_runner_engine", "auto")
    monkeypatch.setattr(app_settings, "codex_model_id", "GPT-6.3-Astra-Auto")

    recorded: list[tuple[str, str, str]] = []

    class _FakeRunner(BaseAgentRunner):
        def __init__(self, name: str) -> None:
            self.engine_name = name

        async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
            recorded.append((self.engine_name, ctx.model_name, ctx.mastergo_bundle_id or ""))
            (ctx.project_dir / "index.html").write_text(
                "<!doctype html><html><head><title>Auto Route</title></head>"
                "<body><main><h1>自动路由测试页面完整标题内容</h1></main>"
                "<script>document.body.dataset.ready='1';</script></body></html>",
                encoding="utf-8",
            )
            return "sess-auto"

    def _fake_get_runner(engine_type: str) -> BaseAgentRunner:
        return _FakeRunner(engine_type)

    async with async_session_factory() as db:
        us = await db.get(UserSetting, "zhangsan")
        if not us:
            us = UserSetting(
                user_ldap="zhangsan",
                api_key_encrypted=encrypt_api_key("sk-test-auto-route-123456"),
                api_key_masked=mask_api_key("sk-test-auto-route-123456"),
            )
            db.add(us)
        us.preferred_model = "claude-user-custom"
        await db.commit()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (await client.post("/api/auth/login", json={"username": "zhangsan", "password": "123456"})).status_code == 200
        # 1) /api/settings in auto mode reports the resolved Codex engine
        st = (await client.get("/api/settings")).json()
        assert st["engine_type"] == "codex_cli"
        assert st["gen_default_rules_prompt"] == ""

        proj = (await client.post("/api/projects", json={"name": "Auto Route Proj"})).json()
        pid = proj["id"]
        page_plain = next(p for p in proj["pages"] if p["page_type"] == "screen")
        page_mg = (await client.post(f"/api/projects/{pid}/pages", json={"name": "MG 页"})).json()

        # Seed a READY MasterGoBundle for page_mg
        import uuid

        from app.mastergo_pipeline import get_nas_mastergo_bundle_dir

        bid = f"mgb_auto_{uuid.uuid4().hex[:10]}"
        bdir = get_nas_mastergo_bundle_dir("zhangsan", pid, bid)
        bdir.mkdir(parents=True, exist_ok=True)
        (bdir / "index.json").write_text(
            json.dumps(
                {
                    "schema": "protoforge.design-ir/v1",
                    "bundle_id": bid,
                    "canvas": {"width": 1920, "height": 1080, "background": "#101010"},
                    "sections": [],
                    "localized_assets": [],
                    "missing_fonts": [],
                    "required_texts": [],
                }
            ),
            encoding="utf-8",
        )
        async with async_session_factory() as db:
            db.add(
                MasterGoBundle(
                    id=bid,
                    project_id=pid,
                    page_id=page_mg["id"],
                    user_ldap="zhangsan",
                    state="READY",
                    file_id="123",
                    layer_id="0:1",
                    frame_name="测试画板",
                    canvas_width=1920,
                    canvas_height=1080,
                    reference_source="none",
                    section_count=0,
                    asset_count=0,
                    asset_hashes_json="[]",
                    missing_fonts_json="[]",
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
            )
            await db.commit()

        with patch("app.run_manager.get_agent_runner", side_effect=_fake_get_runner), patch(
            "app.run_manager.run_mastergo_preflight",
            return_value=type("PF", (), {"ok": True, "errors": []})(),
        ):
            # Non-MasterGo run -> codex_cli with user's Claude preferred_model
            r1 = (
                await client.post(
                    f"/api/pages/{page_plain['id']}/runs",
                    json={"prompt": "普通生成", "element_ids": []},
                )
            ).json()
            for _ in range(60):
                runs_list = (await client.get(f"/api/pages/{page_plain['id']}/runs")).json()
                cur = next((x for x in runs_list if x["id"] == r1["id"]), None)
                if cur and cur["status"] != "running":
                    break
                await asyncio.sleep(0.05)

            # 1) MasterGo V1 run with preferred_model configured -> codex_cli uses preferred_model
            r2 = (
                await client.post(
                    f"/api/pages/{page_mg['id']}/runs",
                    json={
                        "prompt": "MasterGo 生成",
                        "element_ids": [],
                        "mode": "create",
                        "mastergo_bundle_id": bid,
                    },
                )
            ).json()
            for _ in range(60):
                runs_list2 = (await client.get(f"/api/pages/{page_mg['id']}/runs")).json()
                cur2 = next((x for x in runs_list2 if x["id"] == r2["id"]), None)
                if cur2 and cur2["status"] != "running":
                    break
                await asyncio.sleep(0.05)

            # 2) Clear preferred_model -> MasterGo V1 falls back to settings.codex_model_id
            page_mg2 = (await client.post(f"/api/projects/{pid}/pages", json={"name": "MG 页 2"})).json()
            bid2 = f"mgb_auto_{uuid.uuid4().hex[:10]}"
            bdir2 = get_nas_mastergo_bundle_dir("zhangsan", pid, bid2)
            bdir2.mkdir(parents=True, exist_ok=True)
            (bdir2 / "index.json").write_text((bdir / "index.json").read_text(encoding="utf-8"), encoding="utf-8")
            async with async_session_factory() as db:
                us2 = await db.get(UserSetting, "zhangsan")
                assert us2 is not None
                us2.preferred_model = None
                db.add(
                    MasterGoBundle(
                        id=bid2,
                        project_id=pid,
                        page_id=page_mg2["id"],
                        user_ldap="zhangsan",
                        state="READY",
                        file_id="123",
                        layer_id="0:2",
                        frame_name="测试画板 2",
                        canvas_width=1920,
                        canvas_height=1080,
                        reference_source="none",
                        section_count=0,
                        asset_count=0,
                        asset_hashes_json="[]",
                        missing_fonts_json="[]",
                        created_at=utcnow(),
                        updated_at=utcnow(),
                    )
                )
                await db.commit()

            r3 = (
                await client.post(
                    f"/api/pages/{page_mg2['id']}/runs",
                    json={
                        "prompt": "MasterGo 回落模型生成",
                        "element_ids": [],
                        "mode": "create",
                        "mastergo_bundle_id": bid2,
                    },
                )
            ).json()
            for _ in range(60):
                runs_list3 = (await client.get(f"/api/pages/{page_mg2['id']}/runs")).json()
                cur3 = next((x for x in runs_list3 if x["id"] == r3["id"]), None)
                if cur3 and cur3["status"] != "running":
                    break
                await asyncio.sleep(0.05)

    assert ("codex_cli", "claude-user-custom", "") in recorded
    assert ("codex_cli", "claude-user-custom", bid) in recorded
    assert ("codex_cli", "GPT-6.3-Astra-Auto", bid2) in recorded


def test_codex_trace_event_localization_and_filtering() -> None:
    from app.harness import StreamEvent
    from app.runners.codex_cli import _format_trace_event

    assert _format_trace_event(StreamEvent("thread", "started", "thread.started", "", 10)) is None
    assert _format_trace_event(StreamEvent("turn", "started", "turn.started", "", 12)) is None
    assert _format_trace_event(StreamEvent("turn", "completed", "turn.completed", "", 500)) is None
    assert _format_trace_event(StreamEvent("error", "failed", "error", "", 15)) is None

    read_cmd = _format_trace_event(StreamEvent("item", "completed", "command_execution", "ls -la", 30))
    assert read_cmd == ("read", "success", "执行命令", "ls -la")

    write_cmd = _format_trace_event(
        StreamEvent("item", "completed", "command_execution", "cat >> styles.css <<'EOF'\nbody{}\nEOF", 40)
    )
    assert write_cmd is not None and write_cmd[0] == "edit" and write_cmd[2] == "修改文件（命令）"

    img_tool = _format_trace_event(StreamEvent("item", "completed", "tool_call", "view_image", 50))
    assert img_tool == ("read", "success", "查看本地图片（view_image）", "view_image")

    msg = _format_trace_event(StreamEvent("item", "completed", "agent_message", "已完成页面还原", 60))
    assert msg == ("thinking", "success", "阶段说明", "已完成页面还原")


def test_snapshot_rsi_files_cleans_internal_symlink_and_rejects_escape(tmp_path: Path) -> None:
    from app.run_manager import _snapshot_rsi_files

    work = tmp_path / "work"
    ctx_dir = work / ".context" / "elements"
    ctx_dir.mkdir(parents=True)
    (work / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")

    # 1. Benign intra-workspace symlink (`assets -> .context/elements`) is cleaned up instead of failing
    assets_link = work / "assets"
    try:
        assets_link.symlink_to(ctx_dir, target_is_directory=True)
    except OSError:
        pytest.skip("OS does not permit creating symlinks without elevated privileges")

    snap = _snapshot_rsi_files(work)
    assert "index.html" in snap
    assert not assets_link.exists() and not assets_link.is_symlink()

    # 2. Escaping symlink pointing outside workdir MUST still be rejected
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    escape_link = work / "leak.txt"
    escape_link.symlink_to(outside)
    with pytest.raises(ValueError, match="符号链接"):
        _snapshot_rsi_files(work)

