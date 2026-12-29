"""End-to-end trusted assembly rebuild through the normal run manager."""

from __future__ import annotations

import hashlib
import json

import pytest
from sqlalchemy import select
from test_assembly_api import HTML, ready
from test_assembly_api import bench as bench
from test_mvp_suite import setup_test_env as setup_test_env

from app.database import async_session_factory
from app.harness.profiles import (
    compile_codex_prompt,
    generation_kind,
    resolve_model_profile,
)
from app.models import ProjectVersion, Run
from app.run_manager import run_manager
from app.storage import get_nas_version_root

pytestmark = pytest.mark.asyncio


class Runner:
    async def run(self, ctx, emit):
        kind = generation_kind(ctx)
        assert kind == (
            "assembly_iterate" if ctx.baseline_version else "assembly_create"
        )
        context = ctx.project_dir / ".context" / "assembly_context"
        first, second = json.loads((context / "plan.json").read_bytes())[
            "source_instance_ids"
        ]
        prompt = compile_codex_prompt(ctx, resolve_model_profile(ctx.model_name), [])
        assert first in prompt and "assembly_flow.json" in prompt
        for iid in (first, second):
            source = context / iid / "published.html"
            assert "data-pf-id" in source.read_text(encoding="utf8")
            source.write_bytes(b"tampered")
        output = ctx.project_dir / "assembly_flow.json"
        if ctx.baseline_version:
            flow = json.loads(output.read_bytes())
            flow["transitions"].append(
                {
                    "id": "next",
                    "from": first,
                    "trigger": {"text": "Continue"},
                    "actions": [{"type": "navigate", "target": second}],
                }
            )
        else:
            flow = {"entry": first, "title": "Demo", "transitions": []}
        output.write_text(json.dumps(flow), encoding="utf8")
        (ctx.project_dir / "index.html").write_bytes(b"<h1>REDRAWN BY AI</h1>")
        return "mock"


async def version(run_id):
    task = run_manager._tasks.get(run_id)
    if task:
        await task
    async with async_session_factory() as db:
        run = await db.get(Run, run_id)
        assert run.status == "success", run.error_detail_safe
        assert run.run_kind == "assembly"
        row = await db.scalar(
            select(ProjectVersion).where(
                ProjectVersion.run_id == run_id, ProjectVersion.is_deleted.is_(False)
            )
        )
        return get_nas_version_root(
            run.user_ldap,
            run.project_id,
            row.version_num,
            run.page_id,
            nas_path=row.nas_path,
        )


async def test_trusted_rebuild_and_iterate(bench, monkeypatch):
    b = bench
    monkeypatch.setattr("app.run_manager.get_agent_runner", lambda engine: Runner())
    plan = await ready(b, monkeypatch)
    result = await b.client.post(
        f"/api/assembly-plans/{plan['id']}/confirm",
        json={"expected_revision": plan["revision"], "idempotency_key": "first"},
    )
    assert result.status_code == 200, result.text
    page = "/api/pages/" + result.json()["page_id"]
    first = await version(result.json()["run_id"])

    def hashes(root):
        return {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (root / "src/pages").glob("*.html")
        }

    expected = hashes(first)
    assert len(expected) == 2
    for name in ("assembly_flow.json", "assembly_manifest.json", "index.html"):
        assert (first / "src" / name).is_file()
    for i, iid in enumerate(b.ids):
        assert "Original screen " + str(i) in (
            first / "src/pages" / f"{iid}.html"
        ).read_text(encoding="utf8")
    result = await b.client.post(page + "/runs", json={"prompt": "add navigation"})
    assert result.status_code == 202, result.text
    second = await version(result.json()["id"])
    assert hashes(second) == expected
    assert (
        json.loads((second / "src/assembly_flow.json").read_bytes())["transitions"][0][
            "actions"
        ][0]["target"]
        == b.ids[1]
    )
    for n in (1, 2):
        preview = await b.client.get(f"{page}/versions/{n}/preview")
        assert preview.status_code == 200
        assert 'data-pf-assembly-host="1"' in preview.text
        assert "REDRAWN BY AI" not in preview.text and "tampered" not in preview.text
        assert (
            "Original screen 0" in preview.text and "Original screen 1" in preview.text
        )
        assert preview.text.count("linear-gradient") >= 2
    for path, body in [
        ("/runs", {"mode": "redesign", "prompt": "redesign"}),
        ("/versions/2/visual-patch", {"patches": [{"pf_id": "button", "text": "hi"}]}),
        ("/import-html", {"html": HTML.format(0)}),
    ]:
        result = await b.client.post(page + path, json=body)
        assert result.status_code == 409, result.text
