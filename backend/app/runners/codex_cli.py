"""Bridge the legacy runner interface to the isolated Codex transport."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from app.harness import (
    Attachment,
    CodexAdapter,
    FailureCategory,
    RunResult,
    SessionPolicy,
    StreamEvent,
    TaskSpec,
    resolve_model_profile,
)
from app.harness.profiles import (
    CODEX_FROZEN_PROMPT_CONTRACT as CODEX_FROZEN_PROMPT_CONTRACT,
)
from app.harness.profiles import compile_codex_prompt, generation_kind
from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback


@dataclass
class PrototypeRunContext(AgentRunContext):
    """Per-turn state owned by the prototype orchestrator."""

    last_run_result: RunResult | None = None
    refine_images: tuple[Attachment, ...] = ()


class CodexRunError(RuntimeError):
    def __init__(self, result: RunResult):
        self.failure_category = result.failure_category
        super().__init__(f"{result.failure_category.value}: {result.error_message}")


def _reference_images(workspace: Path) -> list[Path]:
    folder = workspace / ".context" / "elements"
    paths = [folder / "reference_design.png", *sorted(folder.glob("ref_*.png"))]
    return list(
        dict.fromkeys(
            p.resolve()
            for p in paths
            if p.is_file() and p.resolve().is_relative_to(workspace.resolve())
        )
    )


_IGNORED_TRACE_EVENTS = frozenset({"thread.started", "turn.started", "turn.completed"})
_WRITE_CMD_MARKERS = (
    "cat >",
    "cat >>",
    "cat <<",
    "write_text(",
    "write_bytes(",
    "tee ",
    "sed -i",
    "open('index.html'",
    'open("index.html"',
    "open('styles.css'",
    'open("styles.css"',
)


def _format_trace_event(event: StreamEvent) -> tuple[str, str, str, str] | None:
    """Translate raw Codex JSONL StreamEvent into a user-friendly Chinese Trace card."""
    raw_title = (event.title or "").strip()
    detail = (event.detail or "").strip()
    if raw_title in _IGNORED_TRACE_EVENTS:
        return None
    if raw_title == "error" and not detail:
        return None

    status = {"completed": "success", "failed": "error"}.get(event.status, "running")
    if raw_title == "file_change":
        return ("edit", status, "修改文件", detail[:400])
    if raw_title == "command_execution":
        is_write = any(marker in detail for marker in _WRITE_CMD_MARKERS)
        return (
            "edit" if is_write else "read",
            status,
            "修改文件（命令）" if is_write else "执行命令",
            detail[:400],
        )
    if raw_title == "tool_call":
        label = "查看本地图片（view_image）" if "view_image" in detail else "调用工具"
        return ("read", status, label, detail[:400])
    if raw_title == "mcp_tool_call":
        return ("read", status, "调用 MCP 工具", detail[:400])
    if raw_title == "web_search":
        return ("read", status, "检索信息", detail[:400])
    if raw_title == "reasoning":
        return ("thinking", status, "思考分析", detail[:400])
    if raw_title == "agent_message":
        return ("thinking", status, "阶段说明", detail[:400])
    if raw_title in ("error", "turn.failed"):
        return ("thinking", "error", "执行异常", detail[:400])
    return ("thinking", status, raw_title, detail[:400])


class CodexCLIRunner(BaseAgentRunner):
    """Preserve the session-ID return contract and expose structured results."""

    engine_name = "codex_cli"
    last_run_result: RunResult | None = None

    async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
        refs = _reference_images(ctx.project_dir)
        kind = generation_kind(ctx)
        refine = bool(ctx.prompt_override and kind == "design_rebuild")
        resume = ctx.session_id and (
            refine
            or (
                ctx.baseline_version > 0
                and ctx.mode in ("auto", "revise")
                and not ctx.pending_revert_note
                and kind != "mastergo"
            )
        )
        policy = SessionPolicy("resume", ctx.session_id) if resume else SessionPolicy()
        if kind == "sfs":
            policy = SessionPolicy("ephemeral")
        spec = TaskSpec(
            run_id=ctx.run_id,
            task_kind="visual_refine" if refine else kind,
            workspace_dir=ctx.project_dir,
            prompt=compile_codex_prompt(
                ctx, resolve_model_profile(ctx.model_name), refs
            ),
            model_name=ctx.model_name,
            gateway_base_url=ctx.gateway_base_url,
            api_key=ctx.api_key,
            attachments=tuple(Attachment(path) for path in refs)
            + getattr(ctx, "refine_images", ()),
            session_policy=policy,
            timeout_seconds=ctx.timeout_seconds,
            codex_home_root=ctx.user_home_dir / ".codex" if ctx.user_home_dir else None,
            user_ldap=ctx.user_ldap,
            page_id=ctx.page_id,
        )

        async def forward(event: StreamEvent) -> None:
            mapped = _format_trace_event(event)
            if mapped is None:
                return
            card, status, title, detail = mapped
            await emit(card, status, title, detail, event.duration_ms)

        result = await CodexAdapter().run(spec, forward)
        self.last_run_result = ctx.last_run_result = result
        if not result.ok:
            if result.failure_category == FailureCategory.CANCELLED:
                raise asyncio.CancelledError
            if result.failure_category == FailureCategory.TIMEOUT:
                raise TimeoutError(result.error_message)
            raise CodexRunError(result)
        return result.thread_id or ""
