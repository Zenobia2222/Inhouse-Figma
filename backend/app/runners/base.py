from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Literal, Optional

from app.config import settings
from app.harness import DEFAULT_OUTPUT_TOKENS

CardType = Literal["thinking", "read", "edit", "validate"]
CardStatus = Literal["running", "success", "error"]
TraceCallback = Callable[[CardType, CardStatus, str, str, int], Awaitable[None]]


@dataclass
class AgentRunContext:
    run_id: str
    project_id: str
    user_ldap: str
    project_dir: Path
    prompt: str
    session_id: Optional[str]
    baseline_version: int
    pending_revert_note: Optional[str]
    elements_manifest: dict = field(default_factory=dict)
    protocol: str = "openai-responses"
    model_name: str = field(default_factory=lambda: settings.codex_model_id)
    gateway_base_url: str = "http://localhost:3000/v1"
    api_key: str = ""
    allowed_tools: str = "Read,Write,Edit,Glob,Grep"
    supports_vision: bool = True
    max_tokens: int = DEFAULT_OUTPUT_TOKENS
    temperature: Optional[float] = 0.4
    timeout_seconds: int = 1800
    max_steps: int = 10
    mode: str = "auto"
    viewport_width: int = 1920
    viewport_height: int = 1200
    profile_id: str = "clinical-dark"
    plugin_dir: Optional[Path] = None
    profile_skill_prompt: str = ""
    user_home_dir: Optional[Path] = None
    # --- User-tunable harness knobs (per-user, from Settings > Harness) ---
    file_layout: str = "four_files"
    early_stop: bool = True
    thinking_tokens: int = 0
    small_model: str = ""
    extra_prompt: str = ""
    target_components: list[dict] = field(default_factory=list)
    task_kind: str = "prototype"
    run_kind: Literal["prototype", "assembly"] = "prototype"
    origin_kind: Literal["manual", "assembly"] = "manual"
    assembly_plan: Optional[dict] = None
    # --- Phase 4 v2.0 Page & Multi-Screen Flow Harness context ---
    page_id: str = ""
    page_type: Literal["screen", "flow"] = "screen"
    generation_mode: Literal["single_page", "multi_screen"] = "single_page"
    has_modular_src: bool = False
    # --- Phase 5: Explicit MasterGo V1 bundle binding (never inferred from filesystem) ---
    mastergo_bundle_id: Optional[str] = None
    prompt_override: Optional[str] = None
    refine_baseline: Optional[str] = None
    refinement_unchanged: bool = False
    refinement_feedback: str = ""


class SafeWorkspaceTools:
    """
    Positive-whitelist workspace file tools (PF-002 / US-09):
    - ONLY read/write/edit/list inside the project's fixed workspace directory.
    - STRICTLY NO Bash/Shell execution, NO network tools, NO parent directory escape.
    - Read-only protection on `.context/` so element snapshots & sessions cannot be tampered with.
    """

    ALLOWED_TOOL_NAMES = ("list_files", "read_file", "write_file", "edit_file")

    def __init__(self, project_dir: Path):
        self.root = project_dir.resolve()

    def _resolve_rel(self, rel_path: str, allow_context_read: bool = True, write: bool = False) -> Path:
        cleaned = (rel_path or "").strip().lstrip("/\\")
        if not cleaned or cleaned == ".":
            if write:
                raise PermissionError("不能直接写入目录路径")
            return self.root
        if ".." in Path(cleaned).parts:
            raise PermissionError("禁止访问工作目录以外的路径（目录穿越拦截）")
        target = (self.root / cleaned).resolve()
        try:
            rel = target.relative_to(self.root)
        except ValueError:
            raise PermissionError("禁止访问工作目录以外的路径（越权拦截）")

        first_part = rel.parts[0] if rel.parts else ""
        if write and first_part == ".context":
            raise PermissionError(".context 目录为只读快照区域，禁止写入修改")
        if not allow_context_read and first_part == ".context":
            raise PermissionError("禁止访问内部上下文目录")
        if first_part == ".context" and len(rel.parts) >= 2 and rel.parts[1] == "sessions":
            raise PermissionError("禁止读取内部会话历史文件")
        return target

    def list_files(self) -> str:
        items: list[str] = []
        for p in sorted(self.root.rglob("*")):
            rel = p.relative_to(self.root)
            if ".context" in rel.parts and "sessions" in rel.parts:
                continue
            if p.name.startswith(".tmp_"):
                continue
            kind = "dir" if p.is_dir() else f"file ({p.stat().st_size} bytes)"
            items.append(f"- {rel.as_posix()} [{kind}]")
        return "\n".join(items) if items else "(工作区当前为空，尚无 index.html)"

    def read_file(self, rel_path: str) -> str:
        target = self._resolve_rel(rel_path, allow_context_read=True, write=False)
        if not target.exists() or not target.is_file():
            return f"文件不存在：{rel_path}"
        if target.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
            return f"[图片文件 {rel_path}，大小 {target.stat().st_size} bytes，已通过视觉多模态上下文提供]"
        content = target.read_text(encoding="utf-8", errors="replace")
        if len(content) > 60000:
            return content[:60000] + "\n<!-- truncated -->"
        return content

    def write_file(self, rel_path: str, content: str) -> str:
        if not content or not content.strip():
            raise ValueError("写入内容不能为空，请提供完整的 HTML 文档代码")
        target = self._resolve_rel(rel_path, write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"已成功写入 {rel_path}（{len(content)} 字符）"

    def edit_file(self, rel_path: str, old_text: str, new_text: str) -> str:
        target = self._resolve_rel(rel_path, write=True)
        if not target.exists() or not target.is_file():
            return f"编辑失败：文件 {rel_path} 不存在，请改用 write_file 创建。"
        original = target.read_text(encoding="utf-8")
        if old_text not in original:
            return f"编辑失败：在 {rel_path} 中未找到完全匹配的 old_text，请先 read_file 核对内容或改用 write_file 重写。"
        updated = original.replace(old_text, new_text, 1)
        target.write_text(updated, encoding="utf-8")
        return f"已成功增量更新 {rel_path}（当前总计 {len(updated)} 字符）"


class BaseAgentRunner(ABC):
    """Unified AgentRunner interface for headless Claude Code CLI execution."""

    engine_name: str = "base"

    @abstractmethod
    async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
        """
        Execute a generation/iteration task in ctx.project_dir.
        Must emit standardized trace events via `emit(card_type, status, title, detail, duration_ms)`.
        Returns the resulting session_id to persist on the project.
        """
        raise NotImplementedError
