from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import settings
from app.main import app
from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback
from app.runners.cc_cli import _build_cc_prompt
from app.storage import archive_nas_version_snapshot, get_project_workdir, sync_baseline_to_workdir


def _login(client: TestClient, username: str = "zhangsan", password: str = "123456") -> None:
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text


def _make_png(w: int = 300, h: int = 200) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (15, 25, 45)).save(buf, format="PNG")
    return buf.getvalue()


def test_clear_workdir_preserves_history_and_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "storage_work_dir", str(tmp_path / "work"))
    monkeypatch.setattr(settings, "storage_nas_dir", str(tmp_path / "nas"))

    workdir = get_project_workdir("zhangsan", "prj_hist", page_id="pag_hist")
    (workdir / "index.html").write_text("<html><body>old</body></html>", encoding="utf-8")
    ctx_file = workdir / ".context" / "keep.txt"
    ctx_file.parent.mkdir(parents=True, exist_ok=True)
    ctx_file.write_text("ctx", encoding="utf-8")
    hist_file = workdir / ".history" / "redesign_run1" / "index.html"
    hist_file.parent.mkdir(parents=True, exist_ok=True)
    hist_file.write_text("<html>v1 archived</html>", encoding="utf-8")

    # Syncing baseline=0 wipes generated source files but MUST preserve .context and .history
    sync_baseline_to_workdir("zhangsan", "prj_hist", 0, page_id="pag_hist")
    assert not (workdir / "index.html").exists()
    assert ctx_file.is_file()
    assert hist_file.is_file()


def test_redesign_in_place_and_element_kind_preserved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "storage_work_dir", str(tmp_path / "work"))
    monkeypatch.setattr(settings, "storage_nas_dir", str(tmp_path / "nas"))
    monkeypatch.setattr(settings, "require_byok", False)
    monkeypatch.setattr(settings, "llm_api_key", "sk-test-dummy-key")

    seen_contexts: list[AgentRunContext] = []
    seen_prompts: list[str] = []

    class FakeRunner(BaseAgentRunner):
        engine_name = "cc_cli"

        async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
            seen_contexts.append(ctx)
            seen_prompts.append(_build_cc_prompt(ctx))
            marker = f"run-{len(seen_contexts)}-{ctx.mode}"
            (ctx.project_dir / "index.html").write_text(
                f"<!doctype html><html><body><main><h1>{marker}</h1></main></body></html>",
                encoding="utf-8",
            )
            return f"sess_{len(seen_contexts)}"

    def _wait_run(client: TestClient, page_id: str, run_id: str) -> dict:
        import time
        for _ in range(80):
            runs = client.get(f"/api/pages/{page_id}/runs").json()
            row = next(r for r in runs if r["id"] == run_id)
            if row["status"] != "running":
                return row
            time.sleep(0.05)
        raise AssertionError("Run did not finish in time")

    from app.visual_rsi import RenderAuditResult

    with patch("app.run_manager.get_agent_runner", return_value=FakeRunner()), patch(
        "app.run_manager.render_html_to_png_and_metrics",
        return_value=RenderAuditResult(available=False, error="mocked disabled in unit test"),
    ):
        with TestClient(app) as client:
            _login(client)
            proj = client.post("/api/projects", json={"name": "Redesign & Kind Test"}).json()
            pid = proj["id"]
            page_id = next(p["id"] for p in proj["pages"] if p["page_type"] == "screen")

            # Upload source image + crop a private texture element
            up = client.post(
                f"/api/projects/{pid}/deconstruct/image",
                files={"file": ("design.png", _make_png(), "image/png")},
            )
            assert up.status_code == 200, up.text
            source_hash = up.json()["source_hash"]

            crop = client.post(
                f"/api/projects/{pid}/deconstruct/crop",
                json={
                    "source_hash": source_hash,
                    "items": [
                        {
                            "temp_id": "t1",
                            "name": "患者头像插画",
                            "category": "临床场景",
                            "rect": {"x": 10, "y": 10, "w": 80, "h": 80},
                            "appearance_desc": "人物立绘",
                            "effect_desc": "",
                            "interaction_desc": "",
                            "base_width": 80,
                            "base_height": 80,
                            "element_kind": "texture",
                        }
                    ],
                },
            )
            assert crop.status_code == 200, crop.text
            crop_item = crop.json()["crops"][0]

            # 1. Create V1 with texture private_asset
            r1 = client.post(
                f"/api/pages/{page_id}/runs",
                json={
                    "prompt": "按设计稿生成 V1",
                    "mode": "create",
                    "auto_match_elements": False,
                    "reference_image_hash": source_hash,
                    "private_assets": [
                        {
                            "crop_hash": crop_item["crop_hash"],
                            "name": crop_item["name"],
                            "category": crop_item["category"],
                            "appearance_desc": crop_item["appearance_desc"],
                            "effect_desc": "",
                            "interaction_desc": "",
                            "base_width": 80,
                            "base_height": 80,
                            "bbox_rel": crop_item["bbox_rel"],
                            "element_kind": "texture",
                        }
                    ],
                },
            )
            assert r1.status_code == 202, r1.text
            done1 = _wait_run(client, page_id, r1.json()["id"])
            assert done1["status"] == "success"
            assert done1["result_version"] == 1
            assert done1["mode"] == "create"

            # Verify P0 fix: texture element_kind survived all the way into manifest & prompt!
            manifest_els = seen_contexts[0].elements_manifest["elements"]
            assert manifest_els[0]["element_kind"] == "texture"
            assert "[贴图] 图元「患者头像插画」" in seen_prompts[0]
            assert "[控件] 图元「患者头像插画」" not in seen_prompts[0]

            # 2. Redesign V1 in-place (clean slate, session_id=None, archives old V1 in .history/)
            r2 = client.post(
                f"/api/pages/{page_id}/runs",
                json={
                    "prompt": "重新按设计稿重构 V1",
                    "mode": "redesign",
                    "auto_match_elements": False,
                    "reference_image_hash": source_hash,
                },
            )
            assert r2.status_code == 202, r2.text
            r2_id = r2.json()["id"]
            done2 = _wait_run(client, page_id, r2_id)
            assert done2["status"] == "success"
            assert done2["result_version"] == 1
            assert done2["mode"] == "redesign"
            assert seen_contexts[1].session_id is None
            assert seen_contexts[1].baseline_version == 0

            # Only 1 version exists (V1 replaced in-place)
            vers = client.get(f"/api/pages/{page_id}/versions").json()
            assert [v["version_num"] for v in vers] == [1]

            # Archived snapshot exists in .history/redesign_<run_id>
            workdir = get_project_workdir("zhangsan", pid, page_id=page_id)
            archive_html = workdir / ".history" / f"redesign_{r2_id}" / "index.html"
            assert archive_html.is_file()
            assert "run-1-create" in archive_html.read_text(encoding="utf-8")

            # 3. Iterate to V2 — .history archive MUST survive sync_baseline_to_workdir, and redesign is now blocked (409)
            r3 = client.post(
                f"/api/pages/{page_id}/runs",
                json={"prompt": "迭代到 V2", "mode": "revise", "auto_match_elements": False},
            )
            assert r3.status_code == 202
            done3 = _wait_run(client, page_id, r3.json()["id"])
            assert done3["status"] == "success"
            assert done3["result_version"] == 2
            assert archive_html.is_file()

            r4 = client.post(
                f"/api/pages/{page_id}/runs",
                json={"prompt": "尝试再次重构 V1", "mode": "redesign", "auto_match_elements": False},
            )
            assert r4.status_code == 409
