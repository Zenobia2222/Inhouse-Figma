"""Exercise Codex settings and runtime probes through the public API."""

from __future__ import annotations

import json

import httpx
import pytest
from test_mvp_suite import setup_test_env as setup_test_env

from app.config import Settings, settings
from app.database import async_session_factory
from app.harness.profiles import render_codex_frozen_contract
from app.harness.settings import HarnessSettings, resolve_deconstruct
from app.main import app
from app.models import UserSetting
from app.routers import system


@pytest.mark.asyncio
async def test_settings_preserve_legacy_preferences(monkeypatch):
    monkeypatch.setattr(settings, "codex_model_id", "uih-oa-6.3")
    monkeypatch.setattr(settings, "deconstruct_model_id", "server-model")
    monkeypatch.setattr(settings, "deconstruct_api_key", "server-key")
    monkeypatch.setattr(settings, "protoforge_runner_engine", "auto")
    legacy = {
        "gen_small_model": "old-model",
        "gen_thinking_tokens": 4096,
        "gen_timeout_seconds": 7200,
        "old_option": {"enabled": True},
    }
    async with async_session_factory() as db:
        row = await db.get(UserSetting, "zhangsan")
        row.harness_json = json.dumps(legacy)
        row.preferred_model = None
        row.deconstruct_model = None
        row.gateway_base_url = None
        row.deconstruct_api_key_encrypted = None
        await db.commit()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        login = await client.post("/api/auth/login", json={"username": "zhangsan", "password": "123456"})
        assert login.status_code == 200
        data = (await client.get("/api/settings")).json()
        assert data["runner_engine"] == data["engine_type"] == "codex_cli"
        assert data["codex_frozen_prompt_contract"] == data["gen_contract_prompt"] == render_codex_frozen_contract()
        assert data["preferred_model"] is None
        assert data["effective_settings"] == {
            "explicit_model": None,
            "explicit_deconstruct_model": None,
            "default_deconstruct_model": "server-model",
            "effective_deconstruct_model": "server-model",
            "effective_model": settings.codex_model_id,
            "default_model": settings.codex_model_id,
            "capabilities": data["capabilities"],
        }
        assert data["capabilities"]["supports_vision"] and data["capabilities"]["supports_tools"]
        assert data["harness"]["gen_small_model"] == "old-model"
        assert data["harness"]["gen_timeout_seconds"] == 3600
        assert "old_option" not in data["harness"]
        saved = await client.put("/api/user/api-key", json={
            "api_key": "test-new-key", "harness": {"gen_early_stop": False, "old_option": None},
        })
        assert saved.status_code == 200
        assert saved.json()["preferred_model"] is None
        custom = (await client.put("/api/settings", json={"preferred_model": " custom "})).json()
        assert custom["locked_model"] == settings.codex_model_id
        effective = custom["effective_settings"]
        assert effective["explicit_model"] == effective["effective_model"] == custom["preferred_model"] == "custom"
        assert effective["default_model"] == settings.codex_model_id
        assert effective["capabilities"] == custom["capabilities"]
        assert not custom["capabilities"]["supports_vision"]
        override = (await client.put("/api/settings", json={"deconstruct_model": " custom-dc "})).json()
        assert override["effective_settings"]["explicit_deconstruct_model"] == "custom-dc"
        assert override["effective_settings"]["default_deconstruct_model"] == "server-model"
        cleared = (await client.put("/api/settings", json={"preferred_model": "", "deconstruct_model": ""})).json()
        assert cleared["deconstruct_model"] == "server-model"
        assert cleared["effective_settings"] == data["effective_settings"]

    async with async_session_factory() as db:
        row = await db.get(UserSetting, "zhangsan")
        assert row.deconstruct_model is None
        assert resolve_deconstruct(row, HarnessSettings(), "main")[1] == "server-key"
        stored = json.loads(row.harness_json)
        assert all(stored[key] == value for key, value in legacy.items())
        assert stored["gen_early_stop"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("codex,chromium", [(True, False), (False, True)])
async def test_runtime_probes(monkeypatch, codex, chromium):
    monkeypatch.setattr(system.shutil, "which", lambda name: "/bin/codex" if codex and name == "codex" else None)
    monkeypatch.setattr(system, "discover_chromium_executable", lambda: "/bin/chromium" if chromium else None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        login = await client.post("/api/auth/login", json={"username": "zhangsan", "password": "123456"})
        assert login.status_code == 200
        for path in ("/api/health", "/api/config/runtime", "/api/ops/metrics"):
            response = await client.get(path)
            assert response.status_code == 200
            data = response.json()
            assert data["codex_cli_available"] is codex
            assert data["chromium_available"] is chromium
            if path == "/api/health":
                assert data["status"] == "ok"
            else:
                assert data["engine_type"] == "codex_cli"
                assert data["locked_model"] == settings.codex_model_id
            if path == "/api/ops/metrics":
                assert data["claude_cli_available"] is False


@pytest.mark.parametrize("engine", ["cc_cli", "cc_required", "direct_anthropic", "static_batch"])
def test_retired_engine_environment(monkeypatch, engine):
    monkeypatch.setenv("PROTOFORGE_RUNNER_ENGINE", engine)
    monkeypatch.setenv("LLM_DEFAULT_ENGINE", engine)
    monkeypatch.setenv("CODEX_MODEL_ID", "  custom-default  ")
    monkeypatch.delenv("LOCKED_MODEL_ID", raising=False)
    loaded = Settings(_env_file=None)
    assert loaded.protoforge_runner_engine == loaded.llm_default_engine == "codex_cli"
    assert loaded.locked_model_id == loaded.codex_model_id == "custom-default"
    monkeypatch.setenv("PROTOFORGE_RUNNER_ENGINE", "auto")
    assert Settings(_env_file=None).protoforge_runner_engine == "auto"


@pytest.mark.parametrize(("dc", "main", "expected"), [
    ("", None, "server"),
    ("https://custom", None, "user"),
    ("", "https://custom", "user"),
    ("https://trusted", "https://custom", "server"),
])
def test_deconstruct_gateway_key(monkeypatch, dc, main, expected):
    monkeypatch.setattr(settings, "llm_gateway_base_url", "https://trusted/")
    monkeypatch.setattr(settings, "deconstruct_model_id", "dc")
    monkeypatch.setattr(settings, "deconstruct_api_key", "server")
    row = UserSetting(gateway_base_url=main)
    harness = HarnessSettings(dc_gateway_base_url=dc)
    assert resolve_deconstruct(row, harness, "user") == ("dc", expected, dc or main or "https://trusted")


@pytest.mark.asyncio
async def test_probe_route_never_sends_server_key_to_custom_gateway(monkeypatch):
    from app.routers import auth as auth_router

    captured: list[tuple[str, str]] = []

    async def fake_list(gw: str, key: str):
        captured.append((gw, key))
        return ["m1"]

    monkeypatch.setattr(settings, "llm_gateway_base_url", "https://trusted/")
    monkeypatch.setattr(settings, "llm_api_key", "server-main")
    monkeypatch.setattr(settings, "deconstruct_model_id", "dc")
    monkeypatch.setattr(settings, "deconstruct_api_key", "server-dc")
    monkeypatch.setattr(settings, "require_byok", False)
    monkeypatch.setattr(auth_router, "list_gateway_models", fake_list)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        login = await client.post("/api/auth/login", json={"username": "lisi", "password": "123456"})
        assert login.status_code == 200
        await client.delete("/api/user/api-key")
        resp = await client.post(
            "/api/user/models/probe",
            json={"target": "deconstruct", "gateway_base_url": "https://untrusted.example"},
        )
        assert resp.status_code == 200
        assert resp.json()["ok"] is False
        assert captured == []

        resp_gen = await client.post(
            "/api/user/models/probe",
            json={"target": "generation", "gateway_base_url": "https://untrusted.example"},
        )
        assert resp_gen.status_code == 200
        assert resp_gen.json()["ok"] is False
        assert captured == []

        resp_ok = await client.post(
            "/api/user/models/probe",
            json={"target": "deconstruct", "gateway_base_url": "https://trusted"},
        )
        assert resp_ok.status_code == 200
        assert resp_ok.json()["ok"] is True

        resp_default_gen = await client.post(
            "/api/user/models/probe",
            json={"target": "generation"},
        )
        assert resp_default_gen.status_code == 200
        assert resp_default_gen.json()["ok"] is True
        assert captured == [
            ("https://trusted", "server-dc"),
            ("https://trusted", "server-main"),
        ]
