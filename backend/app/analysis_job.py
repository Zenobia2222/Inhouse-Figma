from __future__ import annotations

from dataclasses import asdict, dataclass, field
import logging
from typing import Literal

logger = logging.getLogger(__name__)

PHASES: tuple[str, ...] = (
    "准备输入",
    "读取 HTML",
    "识别界面",
    "识别状态",
    "识别元素",
    "建立状态关联",
    "分析交互链路",
    "形成 SFS 结构",
    "等待决策",
    "生成文档",
    "保存快照",
)

PhaseStatus = Literal["pending", "running", "done", "waiting_decision", "failed"]
DecisionKind = Literal["scope", "name_mapping", "object_relation", "business_rule"]


class JobError(ValueError):
    pass


@dataclass
class Decision:
    decision_id: str
    kind: DecisionKind
    question: str
    options: list[str]
    answer: str | None = None
    note: str = ""


@dataclass
class PhaseRecord:
    name: str
    status: PhaseStatus = "pending"
    detail: str = ""


@dataclass
class Event:
    seq: int
    phase: str
    message: str


@dataclass
class AnalysisJob:
    job_id: str
    version_id: str
    phases: list[PhaseRecord] = field(default_factory=lambda: [PhaseRecord(p) for p in PHASES])
    decisions: list[Decision] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    findings: dict[str, list[str]] = field(default_factory=dict)
    candidates: list[dict[str, str]] = field(default_factory=list)
    cancelled: bool = False

    def _phase(self, name: str) -> PhaseRecord:
        for record in self.phases:
            if record.name == name:
                return record
        raise JobError(f"未知阶段：{name}")

    def _log(self, phase: str, message: str) -> None:
        self.events.append(Event(seq=len(self.events) + 1, phase=phase, message=message))

    def start_phase(self, name: str, detail: str = "") -> None:
        if self.cancelled:
            raise JobError("任务已取消")
        record = self._phase(name)
        if record.status in {"done", "failed"}:
            raise JobError(f"阶段已结束，不能重新开始：{name}")
        record.status = "running"
        record.detail = detail
        self._log(name, detail or "开始")

    def finish_phase(self, name: str, detail: str = "") -> None:
        record = self._phase(name)
        if record.status != "running":
            raise JobError(f"阶段未在运行：{name}")
        record.status = "done"
        self._log(name, detail or "完成")

    def fail_phase(self, name: str, reason: str) -> None:
        record = self._phase(name)
        record.status = "failed"
        self._log(name, f"失败：{reason}")
        logger.error("AnalysisJob failed: job_id=%s phase=%s reason=%s", self.job_id, name, reason)

    def report_candidates(self, items: list[dict[str, str]]) -> None:
        self.candidates = [{"key": i["key"], "label": i["label"], "action": i.get("action", "")} for i in items]
        self._log("识别界面", f"候选元素 {len(self.candidates)} 个")

    def record_finding(self, phase: str, item: str) -> None:
        self._phase(phase)
        self.findings.setdefault(phase, []).append(item)
        self._log(phase, f"识别：{item}")

    def request_decision(self, decision: Decision) -> None:
        if any(d.decision_id == decision.decision_id for d in self.decisions):
            raise JobError(f"决策点重复：{decision.decision_id}")
        if not decision.options:
            raise JobError("决策点必须提供选项")
        self.decisions.append(decision)
        record = self._phase("等待决策")
        if record.status != "waiting_decision":
            record.status = "waiting_decision"
        self._log("等待决策", f"待确认：{decision.question}")

    def answer_decision(self, decision_id: str, answer: str, note: str = "") -> None:
        for decision in self.decisions:
            if decision.decision_id == decision_id:
                if decision.answer is not None:
                    raise JobError("该决策已回答，不能覆盖")
                if answer not in decision.options:
                    raise JobError("回答不在可选项内")
                decision.answer = answer
                decision.note = note
                self._log("等待决策", f"已确认：{decision.question} → {answer}")
                if not self.pending_decisions():
                    self._phase("等待决策").status = "done"
                return
        raise JobError(f"决策点不存在：{decision_id}")

    def pending_decisions(self) -> list[Decision]:
        return [d for d in self.decisions if d.answer is None]

    def can_generate_document(self) -> bool:
        return not self.pending_decisions() and not self.cancelled

    def cancel(self) -> None:
        self.cancelled = True
        self._log("准备输入", "用户取消任务")

    def snapshot(self, after_seq: int = 0) -> dict:
        return {
            "job_id": self.job_id,
            "version_id": self.version_id,
            "cancelled": self.cancelled,
            "phases": [asdict(p) for p in self.phases],
            "decisions": [asdict(d) for d in self.decisions],
            "findings": self.findings,
            "candidates": self.candidates,
            "events": [asdict(e) for e in self.events if e.seq > after_seq],
            "pending_decision_ids": [d.decision_id for d in self.pending_decisions()],
        }
