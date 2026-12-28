"""Exercise the adapter with a real local process and synthetic JSONL."""

from __future__ import annotations

import asyncio
import json
import os
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

import app.harness as harness
from app.harness import (
    Attachment,
    CodexAdapter,
    FailureCategory,
    SessionBinding,
    SessionPolicy,
    TaskProfile,
    TaskSpec,
    UsageStats,
    resolve_codex_home,
)

FIXTURES = Path(__file__).parent / "fixtures" / "codex_jsonl"
STUB = r"""#!/usr/bin/env python3
import json, os, signal, subprocess, sys, time
from pathlib import Path

home = Path(os.environ["CODEX_HOME"])
mode = Path("mode").read_text() if Path("mode").exists() else ""
if mode != "blocked":
    prompt = sys.stdin.buffer.read().decode()
if mode in {"blocked", "timeout", "cancel"}:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    def reap(*args):
        child.wait()
        if mode != "timeout":
            sys.exit(0)
    signal.signal(signal.SIGTERM, reap)
    Path("pids").write_text(f"{os.getpid()} {child.pid}")
    time.sleep(60)
time.sleep(0.025)
Path("capture").write_text(json.dumps(dict(
    argv=sys.argv[1:], env=dict(os.environ), prompt=prompt,
    config=(home / "config.toml").read_text(),
)))
if mode:
    print(mode, os.environ["OPENAI_API_KEY"], file=sys.stderr)
    sys.exit(2)
# Expand a compact fixture beyond asyncio's default 64 KiB line limit.
sys.stdout.buffer.write(Path("events").read_bytes().replace(b"LARGE_OUTPUT", b"x"*1024**2))
"""


@pytest.fixture
def spec(tmp_path, monkeypatch):
    cli = tmp_path / "codex"
    cli.write_text(STUB)
    cli.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    workspace = tmp_path / "work"
    workspace.mkdir()
    (workspace / "events").write_bytes(
        (FIXTURES / "success_with_usage.jsonl").read_bytes()
    )
    return TaskSpec(
        "r1",
        "visual_refine",
        workspace,
        " 精修\r\n保留空白 \n",
        "model",
        "https://gateway.invalid",
        "stub-secret",
        user_ldap="alice",
        page_id="p1",
        codex_home_root=tmp_path / "homes",
    )


def capture(spec):
    return json.loads((spec.workspace_dir / "capture").read_text())


def test_compatibility():
    from app.harness import settings

    for name in (
        "SAFE_CC_TOOLS DEFAULT_CC_TOOLS DEFAULT_FIDELITY_TARGET DEFAULT_OUTPUT_TOKENS "
        "MAX_OUTPUT_TOKENS DEFAULT_RSI_ROUNDS MAX_RSI_ROUNDS HarnessSettings parse_harness "
        "merge_harness clean_gateway_url resolve_deconstruct"
    ).split():
        assert getattr(harness, name) is getattr(settings, name)
    assert (
        harness.parse_harness(
            '{"gen_allowed_tools":"Bash,Read,Read"}'
        ).gen_allowed_tools
        == "Read"
    )


def test_profiles():
    profile = TaskProfile("visual_refine", "refine", "v1", "Contract\nContext\n")
    a, b = profile.compile("one"), profile.compile("two")
    assert a.stable_prefix == b.stable_prefix
    assert a.full_text == a.stable_prefix + "one"
    assert a.content_hash == b.content_hash
    for change in (
        dict(template_version="v2"),
        dict(template_id="other"),
        dict(stable_prefix="new"),
    ):
        assert replace(profile, **change).compile("one").content_hash != a.content_hash
    assert not harness.resolve_model_profile("unknown").supports_tools
    assert harness.resolve_model_profile("uih-oa-6.3").supports_vision


@pytest.mark.asyncio
async def test_resume_images_prompt_and_binding(spec):
    spec = replace(
        spec,
        attachments=(Attachment(Path("a b.png")), Attachment(Path("c.png"), "diff")),
    )
    adapter = CodexAdapter()
    for mode in ("new", "resume"):
        result = await adapter.run(
            replace(spec, session_policy=SessionPolicy(mode, "thread-1"))
        )
        assert result.ok, result
        actual = capture(spec)
        args = actual["argv"]
        assert args[0] == "exec" and ("resume" in args) == (mode == "resume")
        if mode == "resume":
            assert args[-2:] == ["thread-1", "-"]
        assert "--last" not in args
        assert [args[i + 1] for i, arg in enumerate(args) if arg == "-i"] == [
            "a b.png",
            "c.png",
        ]
        assert actual["prompt"] == spec.prompt
    assert (
        spec.api_key
        not in (resolve_codex_home(spec) / "session_binding.json").read_text()
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        "unbound",
        "thread",
        "model_name",
        "gateway_base_url",
        "engine",
        "corrupt",
        "user_ldap",
        "page_id",
    ],
)
async def test_reject_stale_resume(spec, change):
    adapter = CodexAdapter()
    if change != "unbound":
        assert (await adapter.run(spec)).ok
    thread = "legacy-claude-uuid" if change in {"unbound", "thread"} else "thread-1"
    binding = None
    if change == "engine":
        binding = SessionBinding(
            "alice", "p1", spec.gateway_base_url, "model", "cc_cli"
        )
    elif change == "corrupt":
        (resolve_codex_home(spec) / "session_binding.json").write_text("{")
    elif change in {"model_name", "gateway_base_url", "user_ldap", "page_id"}:
        spec = replace(spec, **{change: "https://other.invalid"})
    result = await adapter.run(
        replace(spec, session_policy=SessionPolicy("resume", thread, binding))
    )
    assert result.ok
    assert not {"resume", "--last", thread}.intersection(capture(spec)["argv"])


@pytest.mark.asyncio
async def test_concurrent_homes_and_environment(spec, monkeypatch):
    forbidden = "DATABASE_URL JWT_SECRET KEY_ENCRYPTION_SECRET AUTH_LDAP_BIND_PASSWORD LANGFUSE_SECRET_KEY ANTHROPIC_API_KEY".split()
    for key in forbidden:
        monkeypatch.setenv(key, "must-not-leak")
    specs = []
    for index, mode in enumerate(["new", "new", "ephemeral", "ephemeral", "new"]):
        workspace = spec.workspace_dir.parent / str(index)
        workspace.mkdir()
        (workspace / "events").write_bytes((spec.workspace_dir / "events").read_bytes())
        specs.append(
            replace(
                spec,
                workspace_dir=workspace,
                page_id=f"p{index % 2}",
                run_id=str(index),
                gateway_base_url=f"https://g{index}.invalid",
                session_policy=SessionPolicy(mode),
                extra_env={
                    "JWT_SECRET": "bad",
                    "PATH": "bad",
                    "HOME": "bad",
                    "OPENAI_API_KEY": "bad",
                    "TZ": "UTC",
                },
            )
        )
    results = await asyncio.gather(*(CodexAdapter().run(s) for s in specs))
    assert all(r.ok for r in results), results
    homes = []
    for task in specs:
        actual = capture(task)
        env = actual["env"]
        assert not set(forbidden).intersection(env)
        assert env["TZ"] == "UTC" and env["OPENAI_API_KEY"] == spec.api_key
        assert env["HOME"] == env["CODEX_HOME"]
        home = Path(env["CODEX_HOME"])
        homes.append(home)
        assert home.exists() == (task.session_policy.mode == "new")
        assert "--dangerously-bypass-approvals-and-sandbox" not in actual["argv"]
        config = tomllib.loads(actual["config"])
        assert spec.api_key not in actual["config"]
        assert config["sandbox_mode"] == "workspace-write"
        assert config["approval_policy"] == "never"
        assert (
            config["model_providers"]["protoforge"]["base_url"]
            == task.gateway_base_url + "/v1"
        )
    assert len(set(homes[:4])) == 4 and homes[0] == homes[4]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fixture,category",
    [
        ("success_with_usage", FailureCategory.NONE),
        ("success_no_usage", FailureCategory.NONE),
        ("turn_failed_rate_limit", FailureCategory.RATE_LIMIT),
        ("no_terminal_event", FailureCategory.NO_TERMINAL_EVENT),
        ("large_line_and_tools", FailureCategory.NONE),
        ("retry", FailureCategory.NONE),
    ],
)
async def test_replay(spec, fixture, category):
    (spec.workspace_dir / "events").write_bytes(
        (FIXTURES / f"{fixture}.jsonl").read_bytes()
    )
    cards = []

    async def collect(card):
        cards.append(card)

    result = await CodexAdapter().run(spec, collect)
    assert result.failure_category == category
    assert result.ok == result.turn_completed == (category == FailureCategory.NONE)
    assert result.events_count == len(cards) > 0
    assert spec.api_key not in repr((result, cards))
    if fixture == "success_with_usage":
        assert result.thread_id == "thread-1" and result.final_message == "Done"
        assert result.usage == UsageStats(120, 80, 25, 0, result.usage.raw_usage)
        assert result.usage.raw_usage["details"]["api_key"] == "[REDACTED]"
    elif fixture == "retry":
        assert result.usage.input_tokens == 10 and result.usage.output_tokens is None
    elif fixture == "large_line_and_tools":
        assert result.tool_calls == 2 and len(cards) == 4
    else:
        assert result.usage == UsageStats()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["timeout", "cancel", "blocked"])
async def test_stop_process_group(spec, mode):
    (spec.workspace_dir / "mode").write_text(mode)
    pids = spec.workspace_dir / "pids"
    task = asyncio.create_task(
        CodexAdapter().run(
            replace(
                spec,
                prompt="x" * 8_000_000 if mode == "blocked" else spec.prompt,
                timeout_seconds=1 if mode == "timeout" else 10,
            )
        )
    )
    async with asyncio.timeout(5):
        while not pids.exists() or not pids.read_text():
            await asyncio.sleep(0.01)
        if mode != "timeout":
            task.cancel()
        result = await task
    assert result.failure_category == (
        FailureCategory.TIMEOUT if mode == "timeout" else FailureCategory.CANCELLED
    )
    assert result.returncode is not None
    for pid in map(int, pids.read_text().split()):
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode,category",
    [
        ("HTTP 401", FailureCategory.AUTH),
        ("403", FailureCategory.AUTH),
        ("sandbox denied", FailureCategory.SANDBOX),
        ("other", FailureCategory.PROCESS_ERROR),
    ],
)
async def test_nonzero(spec, mode, category):
    (spec.workspace_dir / "mode").write_text(mode)
    result = await CodexAdapter().run(spec)
    assert result.failure_category == category and result.returncode == 2
    assert spec.api_key not in result.error_message


@pytest.mark.asyncio
async def test_missing_cli_and_output(spec):
    result = await CodexAdapter("missing-codex-binary").run(spec)
    assert result.failure_category == FailureCategory.CLI_MISSING
    result = await CodexAdapter().run(
        replace(spec, output_last_message_path=Path("out"))
    )
    assert result.failure_category == FailureCategory.OUTPUT_MISSING
