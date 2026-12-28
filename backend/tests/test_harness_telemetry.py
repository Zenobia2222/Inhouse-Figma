"""Exercise the harness telemetry boundary without a Langfuse server."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import threading
import time
from importlib.metadata import version
from unittest.mock import AsyncMock, Mock, create_autospec

import langfuse
import pytest

from app.config import settings
from app.harness import (
    HarnessTelemetry,
    UsageStats,
    sanitize_telemetry_payload,
    trace_id_for_run,
)


def configured(factory, **overrides):
    config = settings.model_copy(
        update={
            "langfuse_enabled": True,
            "langfuse_host": "http://localhost:3000",
            "langfuse_public_key": "public-test",
            "langfuse_secret_key": "private-test",
            "langfuse_queue_maxsize": 128,
            "langfuse_flush_timeout_seconds": 1.0,
            **overrides,
        }
    )
    return HarnessTelemetry(config, client_factory=factory)


def submit(reporter, index):
    if index % 3 == 0:
        reporter.record_trace("run", name="prototype.run")
    elif index % 3 == 1:
        reporter.record_generation(
            "run", name="codex.exec", usage=UsageStats(input_tokens=12)
        )
    else:
        reporter.record_score("run", name="quality", value=0.5)


def test_sdk_and_trace_id():
    assert version("langfuse").startswith("3.")
    run = "run_0123456789abcdef"
    trace_id = trace_id_for_run(run)
    assert re.fullmatch("[0-9a-f]{32}", trace_id)
    assert int(trace_id, 16) != 0
    assert trace_id == trace_id_for_run(run) != trace_id_for_run("other")
    assert trace_id == langfuse.Langfuse.create_trace_id(seed=run)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"langfuse_enabled": False},
        {"langfuse_host": " "},
        {"langfuse_secret_key": ""},
        {"langfuse_public_key": ""},
    ],
)
async def test_noop(overrides):
    factory = Mock()
    reporter = configured(factory, **overrides)
    tasks = asyncio.all_tasks()
    reporter.startup()
    for i in range(3):
        submit(reporter, i)
    assert tasks == asyncio.all_tasks()
    await reporter.shutdown()
    factory.assert_not_called()
    assert not reporter.enabled and not reporter.active
    assert reporter.queued_count == reporter.error_count == reporter.dropped_count == 0


def test_sanitize():
    class Entity:
        def __str__(self):
            raise AssertionError("ORM objects must never be stringified")

    private = dict.fromkeys(
        [
            "Api_Key",
            "PASSWORD",
            "clientSecret",
            "Authorization",
            "Cookie",
            "accessToken",
            "html",
            "source_html",
            "raw_html",
            "screenshot",
            "base64",
            "image_bytes",
            "raw_prompt",
        ],
        "hidden",
    )
    payload = {
        "nested": [
            private,
            "prefix confidential",
            Entity(),
            b"bytes",
            "<main>hidden</main>",
            "data:image/png;base64,hidden",
            "Bearer hidden",
            "sk-hidden",
        ],
        "long": "long prose " * 500,
        "ok": True,
    }
    payload["cycle"] = payload
    result = sanitize_telemetry_payload(payload, extra_secrets=("confidential",))
    assert result["ok"] is True and len(result["long"]) == 2048
    assert set(result["nested"][0].values()) == {"[REDACTED]"}
    assert result["nested"][1:] == ["[REDACTED]"] * 7
    assert "hidden" not in json.dumps(result)
    assert "confidential" not in json.dumps(result)
    assert private["Api_Key"] == "hidden"


@pytest.mark.asyncio
async def test_sdk_contract():
    factory = create_autospec(langfuse.Langfuse)
    client = factory.return_value
    root, generation, child, unknown = [
        create_autospec(langfuse.LangfuseSpan, instance=True) for _ in range(4)
    ]
    generation.id = "0123456789abcdef"
    client.start_observation.side_effect = [root, generation, child, unknown]
    reporter = configured(factory)
    reporter.startup()
    reporter.startup()
    factory.assert_called_once_with(
        host="http://localhost:3000",
        public_key="public-test",
        secret_key="private-test",
    )
    reporter.record_score("r", name="critic", value=None)
    reporter.record_score("r", name="invalid", value=float("nan"))
    assert reporter.queued_count == 0
    reporter.record_trace(
        "r",
        name="run",
        user_ldap="alice",
        tags=["prototype"],
        project_id="p",
        page_id="pg",
        task_kind="edit",
        ok=True,
        duration_ms=12,
        metadata={"run_id": "spoof", "detail": "prefix private-test"},
    )
    reporter.record_generation(
        "r",
        name="model",
        model="example",
        observation_id="round",
        usage=UsageStats(
            input_tokens=12,
            output_tokens=0,
            cached_input_tokens=-1,
            reasoning_output_tokens=True,
            raw_usage={"source_html": "hidden"},
        ),
    )
    reporter.record_generation(
        "r",
        name="child",
        parent_observation_id="round",
        ok=False,
        failure_category="timeout",
        usage=UsageStats(),
    )
    reporter.record_generation("r", name="unknown", usage=None)
    reporter.record_score(
        "r", name="quality", value=0, observation_id="round", comment="private-test"
    )
    reporter.record_score("r", name="success", value=True)
    assert reporter.queued_count == 6
    await reporter.shutdown()
    await reporter.shutdown()
    assert not reporter.active and reporter.error_count == reporter.dropped_count == 0
    trace_id = trace_id_for_run("r")
    trace, gen, nested, missing = [
        c.kwargs for c in client.start_observation.call_args_list
    ]
    assert trace["trace_context"] == {"trace_id": trace_id}
    assert trace["metadata"]["run_id"] == "r"
    assert trace["metadata"]["duration_ms"] == 12
    root.update_trace.assert_called_once_with(
        name="run", user_id="alice", tags=["prototype"], metadata=trace["metadata"]
    )
    assert gen["as_type"] == "generation" and gen["model"] == "example"
    assert (
        gen["usage_details"]
        == gen["metadata"]["usage_details"]
        == {"input": 12, "output": 0}
    )
    assert nested["trace_context"] == {
        "trace_id": trace_id,
        "parent_span_id": generation.id,
    }
    assert (
        nested["level"] == "ERROR"
        and nested["metadata"]["failure_category"] == "timeout"
    )
    assert "usage_details" not in nested and "usage_details" not in missing
    for span in (root, generation, child, unknown):
        span.end.assert_called_once_with()
    quality, success = [c.kwargs for c in client.create_score.call_args_list]
    assert quality["observation_id"] == generation.id and quality["value"] == 0
    assert success["observation_id"] is None and success["data_type"] == "BOOLEAN"
    assert all(
        score["trace_id"] == trace_id and score["metadata"]["run_id"] == "r"
        for score in (quality, success)
    )
    assert "private-test" not in str(client.mock_calls)
    assert "hidden" not in str(client.mock_calls)
    client.shutdown.assert_called_once_with()


@pytest.mark.asyncio
async def test_saturation(caplog):
    client = Mock()
    reporter = configured(lambda **kwargs: client, langfuse_queue_maxsize=16)
    tasks = asyncio.all_tasks()
    reporter.startup()
    for i in range(100):
        submit(reporter, i)
    assert len(asyncio.all_tasks() - tasks) == 1
    assert reporter.queued_count == 16 and reporter.dropped_count == 84
    assert caplog.text.count("queue full") == 1
    assert not client.mock_calls
    await reporter.shutdown()
    assert client.start_observation.call_count + client.create_score.call_count == 16


@pytest.mark.asyncio
async def test_unreachable(caplog):
    client = Mock()
    client.start_observation.side_effect = TimeoutError("private-test")
    client.create_score.side_effect = ConnectionRefusedError("private-test")
    client.shutdown.side_effect = TimeoutError("private-test")
    reporter = configured(lambda **kwargs: client)
    reporter.startup()
    start = time.perf_counter()
    for i in range(100):
        submit(reporter, i)
    elapsed = time.perf_counter() - start
    assert elapsed < 0.05
    start = time.perf_counter()
    await reporter.shutdown()
    assert time.perf_counter() - start < 1
    assert reporter.error_count == 101 and reporter.dropped_count == 0
    assert not reporter.active and reporter.queued_count == 0
    assert caplog.text.count("SDK delivery failed") == 1
    assert "private-test" not in caplog.text


@pytest.mark.asyncio
async def test_startup_failure():
    reporter = configured(Mock(side_effect=RuntimeError))
    reporter.startup()
    submit(reporter, 0)
    await reporter.shutdown()
    assert reporter.enabled and not reporter.active and reporter.error_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["start_observation", "shutdown"])
async def test_deadline(method):
    client = Mock()
    release = threading.Event()
    getattr(client, method).side_effect = lambda **kwargs: release.wait(2)
    reporter = configured(lambda **kwargs: client, langfuse_flush_timeout_seconds=0.1)
    tasks = asyncio.all_tasks()
    reporter.startup()
    submit(reporter, 0)
    submit(reporter, 1)
    try:
        start = time.perf_counter()
        await reporter.shutdown()
        assert time.perf_counter() - start < 0.25
        assert reporter.error_count > 0 and not reporter.active
        assert asyncio.all_tasks() == tasks
    finally:
        release.set()


@pytest.mark.asyncio
async def test_lifespan(monkeypatch):
    from app import main

    reporter = configured(Mock())
    monkeypatch.setattr(main, "telemetry", reporter)
    monkeypatch.setattr(main, "shutdown_logging", Mock())
    for obj, method in [
        (main, "init_db"),
        (main.run_manager, "recover_orphaned_runs"),
        (main.sfs_manager, "recover_orphaned_runs"),
        (main.deconstruct_manager, "recover_orphaned_jobs"),
        (main, "cleanup_expired_and_finished_bundles"),
        (main, "seed_preset_elements"),
    ]:
        monkeypatch.setattr(obj, method, AsyncMock())
    monkeypatch.setattr(main.settings, "seed_demo_byok_user", "")
    async with main.lifespan(main.app):
        assert reporter.active
    assert not reporter.active
    with pytest.raises(RuntimeError, match="exit"):
        async with main.lifespan(main.app):
            assert reporter.active
            raise RuntimeError("exit")
    assert not reporter.active


def test_raw_base64_redaction():
    safe = {
        "input_sha256": "abcdef01" * 8,
        "source_hash": "0" * 64,
        "model": "gpt-5.1-codex",
        "url": "https://example.com/api/" + "abc" * 40,
        "url_query": "https://example.com/api/items?cursor=" + "AbCdEf0123456789" * 6 + "&limit=50",
        "path": "/home/user/projects/" + "folder/" * 12 + "report.txt",
        "camel_path": "/home/zeno/code/RequirementPlatform/frontend/src/components/VeryLongCamelCaseDeconstructModalComponentNameForPathCheck.tsx",
        "directory": "/abc" * 20,
        "run_id": "405ef38f-a0c2-4e12-a003-6ae3b6314991",
        "trace_id": trace_id_for_run("run"),
        "message": "A normal sentence that describes the generated prototype. " * 3,
    }
    slash_b64 = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/AbCdEfGhIjKlMnOpQrSt"
    for raw in (b"some payload" * 12, bytes(range(256)), bytes(48), bytes(96)):
        blob = base64.b64encode(raw).decode()
        for wrapped in (blob, f"prefix:{blob}", f"{blob}.", f"note: {blob}."):
            assert sanitize_telemetry_payload({**safe, "note": wrapped}) == {
                **safe,
                "note": "[REDACTED]",
            }
    assert sanitize_telemetry_payload({**safe, "note": slash_b64}) == {
        **safe,
        "note": "[REDACTED]",
    }
