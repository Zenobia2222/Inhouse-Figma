from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.analysis_job import AnalysisJob  # noqa: E402
from app.analysis_runner import run_static_analysis  # noqa: E402


def _version(tmp_path: Path, html: str) -> Path:
    root = tmp_path / "v"
    root.mkdir()
    (root / "index.html").write_text(html, encoding="utf-8")
    return root


def test_self_contained_version_completes_without_decisions(tmp_path: Path) -> None:
    root = _version(tmp_path, "<p>hi</p>")
    job = AnalysisJob(job_id="j1", version_id="v1")
    run_static_analysis(job, root, "index.html")
    assert job.decisions == []
    assert job.can_generate_document()
    statuses = {p.name: p.status for p in job.phases}
    assert statuses["准备输入"] == "done"
    assert statuses["形成 SFS 结构"] == "done"
    assert statuses["等待决策"] == "done"


def test_network_dependency_creates_decision_that_blocks_document(tmp_path: Path) -> None:
    root = _version(tmp_path, '<script>fetch("/api/rules")</script>')
    job = AnalysisJob(job_id="j2", version_id="v1")
    run_static_analysis(job, root, "index.html")
    assert len(job.decisions) == 1
    assert job.decisions[0].kind == "scope"
    assert not job.can_generate_document()
    assert job.snapshot()["pending_decision_ids"] == ["scope:index.html"]


def test_answering_decision_unblocks_document(tmp_path: Path) -> None:
    root = _version(tmp_path, '<script>fetch("/api/rules")</script>')
    job = AnalysisJob(job_id="j3", version_id="v1")
    run_static_analysis(job, root, "index.html")
    job.answer_decision("scope:index.html", "排除出 SFS 范围", "仅用于原型")
    assert job.can_generate_document()
    assert job.decisions[0].answer == "排除出 SFS 范围"


def test_missing_entry_fails_prepare_phase(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    job = AnalysisJob(job_id="j4", version_id="v1")
    run_static_analysis(job, root, "index.html")
    statuses = {p.name: p.status for p in job.phases}
    assert statuses["准备输入"] == "failed"
    assert statuses["读取 HTML"] == "pending"
    assert job.decisions == []


def test_progress_events_are_recorded_in_order(tmp_path: Path) -> None:
    root = _version(tmp_path, "<p>hi</p>")
    job = AnalysisJob(job_id="j5", version_id="v1")
    run_static_analysis(job, root, "index.html")
    phases = [e.phase for e in job.events]
    assert phases.index("准备输入") < phases.index("读取 HTML") < phases.index("形成 SFS 结构")


def test_missing_asset_is_reported_as_finding(tmp_path: Path) -> None:
    root = _version(tmp_path, '<img src="img/none.png">')
    job = AnalysisJob(job_id="j6", version_id="v1")
    run_static_analysis(job, root, "index.html")
    assert any("img/none.png" in item for item in job.findings.get("识别界面", []))
