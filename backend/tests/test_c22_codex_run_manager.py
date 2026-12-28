"""Exercise actual Codex argv, event parsing, publication and telemetry offline."""

from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import select

import app.run_manager as runs
from app.config import settings
from app.database import async_session_factory, init_db
from app.harness import HarnessTelemetry, UsageStats, trace_id_for_run
from app.main import app
from app.mastergo_pipeline import get_nas_mastergo_bundle_dir
from app.models import MasterGoBundle, ProjectPage, ProjectVersion
from app.rendering.css_calibrator import MicroCalibrationResult
from app.runners import AgentRunContext, CodexCLIRunner
from app.storage import get_nas_version_root, get_project_workdir
from app.visual_rsi import PixelFidelityResult, RenderAuditResult, VisualCritiqueResult

STUB = r"""
import json, os, sys
from pathlib import Path
log = Path(__file__).with_suffix(".jsonl")
n = len(log.read_text().splitlines()) + 1 if log.exists() else 1
prompt = sys.stdin.read()
with log.open("a") as out:
    print(json.dumps(dict(argv=sys.argv, prompt=prompt, home=os.environ["CODEX_HOME"],
        leaked=os.getenv("SENTINEL_SECRET"), pages=[str(p) for p in Path(".context/source_pages").glob("*/index.html")])), file=out)
if "FAIL_LIMIT" in prompt:
    print(json.dumps(dict(type="turn.failed", error=dict(message="429"))))
    sys.exit(1)
print(json.dumps(dict(type="thread.started", thread_id=f"thread-{n}")))
Path("index.html").write_text(f'<!doctype html><html><head><link rel="stylesheet" href="styles.css"></head><body><main>ORIGINAL_CONTENT_{n}</main></body></html>')
Path("styles.css").write_text(f"main {{ padding: {n}px; }}")
for name in ["assets/sample.bin", "styles/base.css", "components/base.js"] + (["views/home.js"] if "1:1" in prompt else []):
    p = Path(name)
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(bytes([255,0,n]))
if n == 2:
    Path("components/extra.js").write_text("bad")
    Path("styles/base.css").unlink()
    Path("junk/nested").mkdir(parents=True)
    Path("junk/nested/debug.txt").write_text("bad")
print(json.dumps(dict(type="item.completed", item=dict(type="command_execution", command="secret-command"))))
print(json.dumps(dict(type="turn.completed", usage=dict(input_tokens=15, output_tokens=6,
    input_tokens_details=dict(cached_tokens=7), output_tokens_details=dict(reasoning_tokens=3),
    **({"cached_input_tokens":0} if n == 2 else {})))))
"""


@pytest.fixture
def cli(tmp_path, monkeypatch):
    binary = tmp_path / "codex"
    binary.write_text(f"#!{sys.executable}\n" + STUB)
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("SENTINEL_SECRET", "sensitive")
    return lambda: [
        json.loads(line)
        for line in binary.with_suffix(".jsonl").read_text().splitlines()
    ]


@pytest_asyncio.fixture
async def project(cli, monkeypatch):
    await init_db()
    monkeypatch.setattr(settings, "protoforge_runner_engine", "auto")
    monkeypatch.setattr(settings, "run_timeout_seconds", 300)
    monkeypatch.setattr(runs, "schedule_ai_commit_suggestion", Mock())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (
            await client.post(
                "/api/auth/login", json={"username": "lisi", "password": "123456"}
            )
        ).is_success
        response = await client.put(
            "/api/user/api-key",
            json={
                "api_key": "sk-private-test-123456",
                "preferred_model": "uih-oa-6.3",
                "deconstruct_model": "offline-critic",
                "deconstruct_api_key": "sk-critic-123456",
                "harness": {"gen_v0_rsi_max_rounds": 2, "gen_v0_rsi_target_score": 90},
            },
        )
        assert response.is_success, response.text
        proj = (await client.post("/api/projects", json={"name": "Offline C22"})).json()
        screen = next(p["id"] for p in proj["pages"] if p["page_type"] == "screen")
        yield client, proj, screen


async def execute(client, page, **body):
    url = f"/api/pages/{page}/runs"
    response = await client.post(
        url,
        json={"prompt": "PRIVATE_REQUEST 仅静态", "auto_match_elements": False, **body},
    )
    assert response.status_code == 202, response.text
    rid = response.json()["id"]
    async with asyncio.timeout(15):
        while True:
            row = next(r for r in (await client.get(url)).json() if r["id"] == rid)
            if row["status"] != "running":
                assert row["status"] == (
                    "failed" if body.get("prompt") == "FAIL_LIMIT" else "success"
                ), row
                return row
            await asyncio.sleep(0.03)


async def reference(client, pid):
    buf = io.BytesIO()
    Image.new("RGB", (160, 100), "blue").save(buf, format="PNG")
    up = await client.post(
        f"/api/projects/{pid}/deconstruct/image",
        files={"file": ("d.png", buf.getvalue(), "image/png")},
    )
    return up.json()["source_hash"]


@pytest.mark.asyncio
async def test_create_redesign_resume_images_revert_and_legacy(project, cli):
    client, proj, page = project
    await execute(client, page, mode="create")
    await execute(client, page, mode="redesign")
    await execute(
        client,
        page,
        mode="revise",
        reference_image_hash=await reference(client, proj["id"]),
    )
    await execute(client, page, mode="revise", base_version=1)
    async with async_session_factory() as db:
        pg = await db.get(ProjectPage, page)
        pg.session_id = str(uuid.uuid4())
        await db.commit()
    await execute(client, page, mode="revise")
    turns = cli()
    assert [("resume" in t["argv"]) for t in turns] == [
        False,
        False,
        True,
        False,
        False,
    ]
    argv = turns[2]["argv"]
    assert "thread-2" in argv and argv[argv.index("-i") + 1].endswith(
        "reference_design.png"
    )
    assert "基线回退" in turns[3]["prompt"]
    assert all(not t["leaked"] for t in turns)
    assert len({t["home"] for t in turns}) == 1


@pytest.mark.asyncio
async def test_mastergo_then_iteration_and_two_screen_flow(project, cli, monkeypatch):
    client, proj, page = project
    pid = proj["id"]
    bid = "mgb_" + uuid.uuid4().hex
    folder = get_nas_mastergo_bundle_dir("lisi", pid, bid)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.json").write_text(
        '{"canvas":{"width":1920,"height":1200},"sections":[]}'
    )
    async with async_session_factory() as db:
        db.add(
            MasterGoBundle(
                id=bid, user_ldap="lisi", project_id=pid, page_id=page, state="READY"
            )
        )
        await db.commit()
    monkeypatch.setattr(
        runs, "run_mastergo_preflight", Mock(return_value=Mock(ok=True, errors=[]))
    )
    await execute(client, page, mode="create", mastergo_bundle_id=bid)
    async with async_session_factory() as db:
        assert (await db.get(ProjectPage, page)).session_id is None
    await execute(client, page, mode="revise")
    second = (
        await client.post(f"/api/projects/{pid}/pages", json={"name": "Second screen"})
    ).json()["id"]
    await execute(client, second)
    flow = next(p["id"] for p in proj["pages"] if p["page_type"] == "flow")
    await execute(client, flow, mode="create", source_page_ids=[page, second])
    first, next_turn, other, assembled = cli()
    assert ".context/mastergo/index.json" in first["prompt"]
    assert (
        "resume" not in next_turn["argv"]
        and ".context/mastergo" not in next_turn["prompt"]
    )
    assert len({first["home"], other["home"], assembled["home"]}) == 3
    assert len(assembled["pages"]) == 2
    assert (
        ".pf-page-<slug>" in assembled["prompt"]
        and ".context/source_pages/" in assembled["prompt"]
    )


@pytest.mark.asyncio
async def test_structured_rate_limit(project, monkeypatch):
    client, _, page = project
    reporter = Mock()
    monkeypatch.setattr(runs, "telemetry", reporter)
    row = await execute(client, page, prompt="FAIL_LIMIT")
    assert row["error_code"] == "CONCURRENCY_LIMIT"
    assert (
        reporter.record_trace.call_args.kwargs["metadata"]["failure_category"]
        == "rate_limit"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario", ["pass", "rollback", "calibrate", "unavailable", "export_failure"]
)
async def test_rsi_publication_and_export(project, cli, monkeypatch, scenario):
    client, proj, page = project
    pid = proj["id"]
    ref = await reference(client, pid)
    sdk = Mock()
    sdk.start_observation.side_effect = lambda **kw: Mock(id="span-" + kw["name"])
    config = settings.model_copy(
        update=dict(
            langfuse_enabled=True,
            langfuse_host="http://localhost",
            langfuse_public_key="test",
            langfuse_secret_key="secret",
            langfuse_queue_maxsize=128,
        )
    )
    reporter = HarnessTelemetry(config, client_factory=lambda **kw: sdk)
    monkeypatch.setattr(runs, "telemetry", reporter)
    scores = Mock(wraps=reporter.record_score)
    monkeypatch.setattr(reporter, "record_score", scores)
    if scenario == "export_failure":
        monkeypatch.setattr(
            reporter, "record_trace", Mock(side_effect=RuntimeError("offline"))
        )
        scores.side_effect = RuntimeError("offline")

    async def render(html, out_png, **kw):
        Image.new("RGB", (10, 10), "green").save(out_png)
        return RenderAuditResult(visible_text_len=50)

    def pixel(ref_png, rendered, *, diff_out_png, **kw):
        diff_out_png.write_bytes(b"diff")
        return PixelFidelityResult(
            available=True, pixel_score=96 if "calibrated" in rendered.name else 82
        )

    async def critic(**kw):
        assert (
            kw["model_id"] == "offline-critic" and kw["api_key"] == "sk-critic-123456"
        )
        score = (
            96
            if scenario in {"pass", "export_failure"}
            or "calibrated" in kw["rendered_png"].name
            else (82 if "r1" in kw["rendered_png"].name else 60)
        )
        return VisualCritiqueResult(
            available=scenario != "unavailable",
            fidelity_score=score,
            overall_score=score,
            converged=score >= 90,
            usage=UsageStats(input_tokens=42),
        )

    async def calibrate(**kw):
        return MicroCalibrationResult(
            applied=scenario == "calibrate", css_block="main{color:cyan}"
        )

    monkeypatch.setattr(runs, "render_html_to_png_and_metrics", render)
    monkeypatch.setattr(runs, "compute_pixel_fidelity", pixel)
    monkeypatch.setattr(runs, "run_visual_critic", critic)
    monkeypatch.setattr(
        "app.rendering.css_calibrator.run_css_micro_calibration", calibrate
    )
    reporter.startup()
    try:
        options = {}
        if scenario == "pass":
            options["prompt"] = "PRIVATE_REQUEST 验证交互"
            monkeypatch.setattr(
                "app.prototype.generate",
                AsyncMock(
                    return_value={
                        "status": "verified",
                        "actions": [],
                        "passed": True,
                        "initial_unchanged": True,
                    }
                ),
            )
        row = await execute(
            client, page, mode="create", reference_image_hash=ref, **options
        )
    finally:
        await reporter.shutdown()
    turns = cli()
    work = get_project_workdir("lisi", pid, page_id=page)
    async with async_session_factory() as db:
        version = (
            await db.scalars(select(ProjectVersion).filter_by(page_id=page))
        ).one()
        root = get_nas_version_root(
            "lisi", pid, 1, page_id=page, nas_path=version.nas_path
        )
    assert "ORIGINAL_CONTENT_1" in (root / "index.html").read_text()
    assert (work / "index.html").read_bytes() == (root / "src/index.html").read_bytes()
    assert len(turns) == (1 if scenario in {"pass", "export_failure"} else 2)
    if scenario == "export_failure":
        reporter.record_trace.assert_called_once()
        return
    observations = [call.kwargs for call in sdk.start_observation.call_args_list]
    exported = [call.kwargs for call in sdk.create_score.call_args_list]
    summary = next(o for o in observations if o["name"] == "prototype.run")
    assert summary["trace_context"]["trace_id"] == trace_id_for_run(row["id"])
    assert (
        summary["metadata"]["task_kind"] == "design_rebuild"
        and summary["metadata"]["result_version"] == 1
    )
    assert summary["metadata"]["template_profile"] == "minimal"
    assert summary["metadata"]["ok"] and summary["metadata"]["page_id"] == page
    gens = [o for o in observations if o["name"] == "codex.exec"]
    assert len(gens) == len(turns)
    assert gens[0]["usage_details"] == dict(
        input=15, output=6, cached_input=7, reasoning_output=3
    )
    assert gens[0]["metadata"]["tool_calls"] == 1
    critique = next(o for o in observations if o["name"] == "visual_critic")
    assert critique["trace_context"]["parent_span_id"] == "span-codex.exec"
    assert critique["usage_details"]["input"] == 42
    terminal = {o["name"]: o["value"] for o in exported if not o["observation_id"]}
    assert terminal == dict(
        selected_fidelity=96 if scenario in {"pass", "calibrate"} else 82,
        artifact_valid=True,
        commit_success=True,
        target_reached=scenario in {"pass", "calibrate"},
    )
    assert not any(
        s in str(sdk.mock_calls)
        for s in (
            "PRIVATE_REQUEST",
            "sk-private",
            "sk-critic",
            "secret-command",
            "ORIGINAL_CONTENT",
        )
    )
    if scenario == "pass":
        observed = {
            o["name"]: o["value"]
            for o in exported
            if o["observation_id"] == "span-codex.exec"
        }
        assert observed == dict(
            pixel_fidelity=82,
            critic_fidelity=96,
            overall_fidelity=96,
            interaction_verified=True,
            candidate_accepted=True,
        )
    if scenario == "unavailable":
        assert not any(o["name"] == "critic_fidelity" for o in exported)
        assert [
            c.kwargs["value"]
            for c in scores.call_args_list
            if c.kwargs["name"] == "critic_fidelity"
        ] == [None, None]
    if scenario == "calibrate":
        assert "color:cyan" in (root / "index.html").read_text()
        assert "color:cyan" in (work / "styles.css").read_text()
        assert any(o["name"] == "micro_calibration" for o in observations)
    if scenario == "rollback":
        assert gens[1]["usage_details"]["cached_input"] == 0
        argv = turns[1]["argv"]
        assert "resume" in argv and "thread-1" in argv
        assert {"reference_design.png", "v0_render_r1.png", "v0_diff_r1.png"} <= {
            Path(a).name for a in argv
        }
        assert (
            "v0_render_r1.png" in turns[1]["prompt"]
            and "PRIVATE_REQUEST" not in turns[1]["prompt"]
        )
        assert (
            not (work / "junk").exists() and not (work / "components/extra.js").exists()
        )
        assert runs._snapshot_rsi_files(work) == runs._snapshot_rsi_files(root / "src")
        for path in (
            "assets/sample.bin",
            "styles/base.css",
            "components/base.js",
            "views/home.js",
        ):
            assert (work / path).read_bytes() == bytes([255, 0, 1])
        assert [o["value"] for o in exported if o["name"] == "candidate_accepted"] == [
            True,
            False,
        ]


@pytest.mark.asyncio
async def test_full_override_sfs_and_multiple_attachments(tmp_path, cli):
    work = tmp_path / "workspace"
    refs = work / ".context/elements"
    refs.mkdir(parents=True)
    for name in ("reference_design.png", "ref_02.png"):
        (refs / name).write_bytes(b"image")
    ctx = AgentRunContext(
        run_id="run",
        project_id="project",
        page_id="screen",
        user_ldap="user",
        project_dir=work,
        user_home_dir=tmp_path / "home",
        prompt="full request",
        model_name="unknown",
        baseline_version=0,
        session_id=None,
        pending_revert_note=None,
        elements_manifest={
            "reference_image_path": ".context/elements/reference_design.png"
        },
    )
    runner = CodexCLIRunner()
    ctx.session_id = await runner.run(ctx, AsyncMock())
    assert runner.last_run_result is ctx.last_run_result
    assert ctx.last_run_result.ok and ctx.last_run_result.tool_calls == 1
    ctx.prompt_override = "  exact override\n  "
    await runner.run(ctx, AsyncMock())
    ctx.prompt_override = None
    ctx.task_kind = "sfs"
    ctx.prompt = "SFS passthrough"
    await runner.run(ctx, AsyncMock())
    full, refine, sfs = cli()
    assert "V0 静态还原" in full["prompt"] and "full request" in full["prompt"]
    assert refine["prompt"] == "  exact override\n  " and "resume" in refine["argv"]
    assert full["argv"].count("-i") == refine["argv"].count("-i") == 2
    assert sfs["prompt"] == ctx.prompt and "--ephemeral" in sfs["argv"]
    assert not Path(sfs["home"]).exists()


def test_snapshot_preserves_private_state_and_handles_file_directory_swaps(tmp_path):
    protected = [
        ".context",
        ".tmp_run",
        ".cc_home",
        ".codex_home",
        ".codex",
        "__pycache__",
    ]
    for name in protected:
        (tmp_path / name).mkdir()
        (tmp_path / name / "state").write_bytes(b"private")
    (tmp_path / "entry").write_bytes(b"\xff")
    snap = runs._snapshot_rsi_files(tmp_path)
    assert snap == {"entry": b"\xff"}
    (tmp_path / "entry").unlink()
    (tmp_path / "entry").mkdir()
    (tmp_path / "entry" / "junk").write_text("junk")
    runs._restore_rsi_files(tmp_path, snap)
    assert runs._snapshot_rsi_files(tmp_path) == snap
    assert all(
        (tmp_path / name / "state").read_bytes() == b"private" for name in protected
    )
