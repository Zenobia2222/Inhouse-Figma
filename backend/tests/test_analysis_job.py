from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.analysis_job import PHASES, AnalysisJob, Decision, JobError  # noqa: E402


def _job() -> AnalysisJob:
    return AnalysisJob(job_id="job1", version_id="v1")


def _scope_decision(decision_id: str = "d1") -> Decision:
    return Decision(
        decision_id=decision_id,
        kind="scope",
        question="保存按钮是否属于 SFS 范围",
        options=["属于", "部分属于", "不属于", "待确认"],
    )


def test_all_phases_start_pending() -> None:
    job = _job()
    assert [p.name for p in job.phases] == list(PHASES)
    assert all(p.status == "pending" for p in job.phases)


def test_phase_lifecycle_records_events_in_order() -> None:
    job = _job()
    job.start_phase("准备输入")
    job.finish_phase("准备输入", "已复制快照")
    job.start_phase("读取 HTML")
    snap = job.snapshot()
    assert [e["message"] for e in snap["events"]] == ["开始", "已复制快照", "开始"]
    assert snap["phases"][0]["status"] == "done"
    assert snap["phases"][1]["status"] == "running"


def test_cannot_finish_phase_that_is_not_running() -> None:
    job = _job()
    with pytest.raises(JobError):
        job.finish_phase("准备输入")


def test_finished_phase_cannot_restart() -> None:
    job = _job()
    job.start_phase("准备输入")
    job.finish_phase("准备输入")
    with pytest.raises(JobError):
        job.start_phase("准备输入")


def test_unknown_phase_is_rejected() -> None:
    with pytest.raises(JobError):
        _job().start_phase("不存在的阶段")


def test_intermediate_findings_are_visible_in_snapshot() -> None:
    job = _job()
    job.start_phase("识别界面")
    job.record_finding("识别界面", "正常扫描界面")
    job.record_finding("识别界面", "规则配置界面")
    assert job.snapshot()["findings"]["识别界面"] == ["正常扫描界面", "规则配置界面"]


def test_pending_decision_blocks_document_generation() -> None:
    job = _job()
    job.request_decision(_scope_decision())
    assert not job.can_generate_document()
    assert job.snapshot()["pending_decision_ids"] == ["d1"]
    assert job.phases[8].status == "waiting_decision"


def test_answering_decision_unblocks_generation() -> None:
    job = _job()
    job.request_decision(_scope_decision())
    job.answer_decision("d1", "属于", "与保存链路有关")
    assert job.can_generate_document()
    assert job.phases[8].status == "done"


def test_decision_cannot_be_overwritten() -> None:
    job = _job()
    job.request_decision(_scope_decision())
    job.answer_decision("d1", "属于")
    with pytest.raises(JobError):
        job.answer_decision("d1", "不属于")


def test_answer_must_be_one_of_options() -> None:
    job = _job()
    job.request_decision(_scope_decision())
    with pytest.raises(JobError):
        job.answer_decision("d1", "随便写")


def test_duplicate_decision_id_is_rejected() -> None:
    job = _job()
    job.request_decision(_scope_decision())
    with pytest.raises(JobError):
        job.request_decision(_scope_decision())


def test_decision_without_options_is_rejected() -> None:
    job = _job()
    with pytest.raises(JobError):
        job.request_decision(Decision("d2", "scope", "q", []))


def test_cancelled_job_refuses_new_phases() -> None:
    job = _job()
    job.cancel()
    assert not job.can_generate_document()
    with pytest.raises(JobError):
        job.start_phase("准备输入")


def test_incremental_events_after_sequence() -> None:
    job = _job()
    job.start_phase("准备输入")
    job.finish_phase("准备输入")
    job.start_phase("读取 HTML")
    later = job.snapshot(after_seq=2)
    assert [e["seq"] for e in later["events"]] == [3]


def test_reported_candidates_are_stored_separately_from_findings() -> None:
    job = _job()
    job.start_phase("识别界面")
    job.report_candidates([
        {"key": "body > button:nth-of-type(1)", "label": "下一位", "action": "next"},
        {"key": "body > button:nth-of-type(2)", "label": "历史扫描", "action": "history"},
    ])
    snap = job.snapshot()
    assert [c["label"] for c in snap["candidates"]] == ["下一位", "历史扫描"]
    assert snap["findings"] == {}


def test_reporting_candidates_again_replaces_the_list() -> None:
    job = _job()
    job.report_candidates([{"key": "a", "label": "A", "action": ""}])
    job.report_candidates([{"key": "b", "label": "B", "action": ""}])
    assert [c["key"] for c in job.snapshot()["candidates"]] == ["b"]
