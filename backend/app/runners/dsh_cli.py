from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Optional

import yaml

from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback
from app.sanitizer import sanitize_text

_PROTOCOL_MAP = {
    "chat-completions": "openai-completions",
    "responses": "openai-responses",
    "anthropic-messages": "anthropic-messages",
}

_READ_TOOLS = {"read", "read_image", "glob", "grep", "ls", "list", "working_directory"}


def _build_dsh_patch_yaml(ctx: AgentRunContext) -> str:
    """
    Build a per-run Cordis patch overlay for `@deepseek-ai/dsh --profile headless`.
    - Routes LLM calls to the configured gateway & model via `llm-pi-ai` (API key passed via env only).
    - Strictly disables bash/pwsh/web/jobs/subagent/workflow tools & telemetry so DSH only uses
      sandboxed filesystem tools (`tool-fs`, `tool-fs-search`) inside `workspace-write`.
    """
    api_proto = _PROTOCOL_MAP.get(ctx.protocol, "openai-completions")
    input_caps = ["text", "image"] if ctx.supports_vision else ["text"]

    patch_entries: list[dict[str, Any]] = [
        {
            "id": "llm-pi-ai",
            "config": {
                "providers": {
                    "protoforge-gw": {
                        "apiKeyEnv": "PROTOFORGE_LLM_API_KEY",
                        "api": api_proto,
                        "baseURL": ctx.gateway_base_url,
                        "headers": {
                            "User-Agent": "AI-Proto-Workbench/1.0",
                        },
                        "timeoutMs": max(ctx.timeout_seconds * 1000, 180000),
                        "streamIdleTimeoutMs": 150000,
                        "models": [
                            {
                                "id": ctx.model_name,
                                "name": ctx.model_name,
                                "contextWindow": 1000000,
                                "maxTokens": max(65536, min(ctx.max_tokens, 65536)),
                                "input": input_caps,
                            }
                        ],
                    }
                }
            },
        },
        {
            "id": "agent-default-model",
            "config": {
                "provider": "protoforge-gw",
                "model": ctx.model_name,
            },
        },
        # Hardened security whitelist: disable shell, web, jobs, subagents, workflows, telemetry
        {"id": "tool-bash", "disabled": True},
        {"id": "tool-pwsh", "disabled": True},
        {"id": "tool-web", "disabled": True},
        {"id": "tool-jobs", "disabled": True},
        {"id": "tool-subagent", "disabled": True},
        {"id": "tool-subagent-fork", "disabled": True},
        {"id": "tool-agent-team", "disabled": True},
        {"id": "tool-workflow", "disabled": True},
        {"id": "session-telemetry-otel", "disabled": True},
    ]
    return yaml.safe_dump(patch_entries, sort_keys=False, allow_unicode=True)


def _build_dsh_prompt(ctx: AgentRunContext) -> str:
    parts: list[str] = [
        (
            "你是 ProtoForge 高保真企业级交互原型架构师。你的任务是在当前工作区中创建或迭代 "
            "可直接点击演示的精品交互原型（入口为 `index.html`）。"
        ),
        (
            "【抗截断模块化写入规范（极其重要，务必严格遵守）】\n"
            "1. **严禁把所有 CSS/数据/JS 塞进单次 `write(index.html)`**！新建原型时，必须拆分成 4 个精炼小文件分别调用 `write` 落盘：\n"
            "   - `styles.css`：全部布局、主题配色、组件样式与动效（约 120~220 行）\n"
            "   - `data.js`：结构化中文业务/医学示例数据（4~8 条高质量数据即可，严禁硬编码大量重复文本）\n"
            "   - `app.js`：DOM 渲染、交互状态、弹窗/抽屉/滑块联动，以及复杂图形的 `<canvas>` 2D 程序化绘制（约 150~260 行）\n"
            "   - `index.html`：干净的 HTML5 文档结构，通过 `<link rel=\"stylesheet\" href=\"styles.css\">` 和 `<script src=\"data.js\"></script><script src=\"app.js\"></script>` 引入上述本地文件（约 60~140 行）。\n"
            "   （宿主系统在提交前会自动将同目录的本地 `.css` / `.js` 无损内联打包为 100% 离线单文件 HTML，无需你手动合并！）\n"
            "2. **严禁手写超长原始 `<svg>` 路径**：图标用简洁几何 SVG；遇到医疗影像（如 MRI/CT 切片、定位线、窗宽窗位）、复杂数据图表或波形图时，**优先使用 `<canvas>` 2D API 在 `app.js` 中程序化渲染**，既更逼真交互强，又彻底杜绝 token 爆炸。\n"
            "3. **严格离线零外链**：禁止任何 `http://`、`https://` 或 `//` 外部脚本、样式、字体或图片链接；禁止留下 `<!--BODY-->`、`/*SCRIPT*/`、`TODO` 等骨架占位符。\n"
            "4. **视觉与交互品味**：按目标视口 "
            f"`{ctx.viewport_width}x{ctx.viewport_height}` 设计专业级界面（清晰层级、真实中文业务数据、完整的筛选/弹窗/Tab/参数滑块实时反馈，且无 JS 运行时报错）。\n"
            "5. **落盘即结束**：写完这几个文件后，**立刻输出 2~3 句简短中文总结并结束本轮任务**，无需再调用 `read`/`grep` 回读刚写完的文件。"
        ),
    ]

    if ctx.profile_skill_prompt:
        parts.append(f"【本轮实验配置包规范（Profile: {ctx.profile_id}）】\n{ctx.profile_skill_prompt}")

    if ctx.mode == "redesign":
        parts.append(
            "【本轮模式：重新设计（Redesign）】请从零重构整体视觉布局与交互架构，直接覆盖写入上述 4 个文件。"
        )
    else:
        parts.append(
            "【本轮模式：增量迭代（Revise）】如果当前目录已存在代码文件，请先读取需要修改的文件，再使用 `edit` 局部精准修改；如果是空项目则直接按上述 4 文件结构创建。"
        )

    if ctx.pending_revert_note:
        parts.append(f"【系统回滚基准锚定】\n{ctx.pending_revert_note}")

    if ctx.elements_manifest and ctx.elements_manifest.get("elements"):
        elem_lines = []
        for item in ctx.elements_manifest["elements"]:
            elem_lines.append(
                f"- 图元「{item.get('name')}」({item.get('category')}): {item.get('description')} "
                f"| 本地快照: `{item.get('local_path')}` | 若需直接展示图片请用 `<img src=\"assets/{item.get('image_hash')}.png\">`"
            )
        parts.append(
            "【本轮选中的团队共享图元】\n"
            "你可以读取 `.context/elements/manifest.json` 了解详情，并在原型中忠实体现以下图元：\n"
            + "\n".join(elem_lines)
        )

    parts.append(f"【用户需求】\n{ctx.prompt}")
    return "\n\n".join(parts)


class DeepSeekHarnessCLIRunner(BaseAgentRunner):
    """
    Real Headless DeepSeek Harness (`@deepseek-ai/dsh --profile headless --json`) subprocess runner.
    - Runs isolated inside the project's fixed local SSD workdir with hardened Cordis patch overlay.
    - Uses multi-file modular generation (auto-bundled into single-file offline HTML by validator.py).
    - Automatically recovers once via `--session-id` resume if DSH hits `max-tokens`.
    """

    engine_name = "dsh_cli"

    async def _invoke_dsh_once(
        self,
        *,
        dsh_bin: str,
        patch_path: Path,
        ctx: AgentRunContext,
        prompt_text: str,
        session_id: Optional[str],
        t_start: float,
        emit: TraceCallback,
    ) -> tuple[Optional[str], int, Optional[str], Optional[str], str]:
        cmd = [
            dsh_bin,
            "--profile",
            "headless",
            "--patch",
            str(patch_path),
            "--json",
            "--permission-mode",
            "workspace-write",
            "--approval-policy",
            "never",
        ]
        if session_id and session_id.startswith("session-"):
            cmd.extend(["--session-id", session_id])
        cmd.append("-")

        user_dsh_home = (ctx.user_home_dir / ".dsh") if ctx.user_home_dir else None
        if user_dsh_home:
            user_dsh_home.mkdir(parents=True, exist_ok=True)
        env = {
            **os.environ,
            "PROTOFORGE_LLM_API_KEY": ctx.api_key,
            "DSH_PERMISSION_MODE": "workspace-write",
            "DSH_TELEMETRY_MODE": "OFF",
            **({"DSH_HOME": str(user_dsh_home), "HOME": str(ctx.user_home_dir)} if user_dsh_home and ctx.user_home_dir else {}),
        }

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(ctx.project_dir),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=8 * 1024 * 1024,
        )

        assert proc.stdin is not None
        proc.stdin.write(prompt_text.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        captured_session_id: Optional[str] = session_id
        call_meta: dict[str, tuple[str, str]] = {}
        final_kind: Optional[str] = None
        final_error_reason: Optional[str] = None

        async def _consume() -> None:
            nonlocal captured_session_id, final_kind, final_error_reason
            assert proc.stdout is not None
            async for raw_line in proc.stdout:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                elapsed = int((time.monotonic() - t_start) * 1000)
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue

                ev_type = ev.get("type")

                if ev_type == "session":
                    sid = ev.get("sessionId")
                    if sid:
                        captured_session_id = str(sid)
                    await emit(
                        "thinking",
                        "success",
                        f"DSH 会话已建立（{str(sid)[:18]}…）",
                        "工作区隔离模式：workspace-write | 引擎：@deepseek-ai/dsh（多文件拆写防截断）",
                        elapsed,
                    )

                elif ev_type == "thinking":
                    text = str(ev.get("text") or "").strip()
                    if text:
                        await emit(
                            "thinking",
                            "success",
                            "DSH 架构推演与方案思考",
                            sanitize_text(text, 1600),
                            elapsed,
                        )

                elif ev_type == "tool_call":
                    call_id = str(ev.get("callId") or "")
                    tool = str(ev.get("tool") or "tool")
                    inp = ev.get("input") or {}
                    target = (
                        inp.get("file_path")
                        or inp.get("path")
                        or inp.get("pattern")
                        or ("工作区" if tool in _READ_TOOLS else "index.html")
                    )
                    target_name = Path(str(target)).name if target else str(target)
                    call_meta[call_id] = (tool, target_name)

                    if tool in _READ_TOOLS:
                        await emit(
                            "read",
                            "running",
                            f"DSH 检索工作区（{tool}: {target_name}）",
                            sanitize_text(json.dumps(inp, ensure_ascii=False), 500),
                            elapsed,
                        )
                    else:
                        content_len = len(str(inp.get("content") or inp.get("new_string") or ""))
                        detail = (
                            f"目标文件：{target_name}（写入约 {content_len} 字符）"
                            if content_len
                            else sanitize_text(json.dumps(inp, ensure_ascii=False), 500)
                        )
                        await emit(
                            "edit",
                            "running",
                            f"DSH 正在修改文件（{tool}: {target_name}）",
                            detail,
                            elapsed,
                        )

                elif ev_type == "tool_result":
                    call_id = str(ev.get("callId") or "")
                    tool, target_name = call_meta.get(call_id, ("tool", "工作区"))
                    res_status = "success" if ev.get("status") == "completed" else "error"
                    card = "read" if tool in _READ_TOOLS else "edit"
                    res_text = sanitize_text(str(ev.get("result") or ""), 600)
                    await emit(
                        card,
                        res_status,
                        f"DSH 完成 {tool}（{target_name}）",
                        res_text or "工具调用执行完成。",
                        elapsed,
                    )

                elif ev_type == "final":
                    sid = ev.get("sessionId")
                    if sid:
                        captured_session_id = str(sid)
                    reason = ev.get("reason") or {}
                    final_kind = reason.get("kind") if isinstance(reason, dict) else str(reason)
                    if final_kind and final_kind != "completed":
                        final_error_reason = sanitize_text(json.dumps(reason, ensure_ascii=False), 600)
                        if final_kind != "max-tokens":
                            await emit(
                                "thinking",
                                "error",
                                f"DSH 非正常结束（{final_kind}）",
                                final_error_reason,
                                elapsed,
                            )
                    else:
                        summary = str(ev.get("text") or "").strip()
                        await emit(
                            "thinking",
                            "success",
                            "DSH 本轮代码生成完毕",
                            sanitize_text(summary or "已完成原型代码编写，即将自动内联打包并执行 PF-003 验收。", 1200),
                            elapsed,
                        )

                elif ev_type == "error":
                    err_msg = sanitize_text(str(ev.get("message") or ev.get("error") or ev), 800)
                    raise RuntimeError(f"DSH 运行时错误：{err_msg}")

        remaining = max(30, int(ctx.timeout_seconds - (time.monotonic() - t_start)))
        try:
            await asyncio.wait_for(_consume(), timeout=remaining)
            rc = await proc.wait()
            stderr_data = await proc.stderr.read() if proc.stderr else b""
            stderr_txt = sanitize_text(stderr_data.decode("utf-8", errors="replace").strip(), 600)
            return captured_session_id, rc, final_kind, final_error_reason, stderr_txt
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            raise TimeoutError(f"DSH CLI 任务超过 {ctx.timeout_seconds} 秒硬超时限制，进程已强杀并回滚工作区")
        except asyncio.CancelledError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            raise

    async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
        dsh_bin = shutil.which("dsh")
        if not dsh_bin:
            raise RuntimeError(
                "未在当前运行环境 PATH 中检测到官方 DSH CLI (`dsh`)。请在 Docker 容器中运行，或在「模型配置」中切换为「DSH 网关内置引擎」。"
            )

        ctx_dir = ctx.project_dir / ".context"
        ctx_dir.mkdir(parents=True, exist_ok=True)
        patch_path = ctx_dir / "dsh_patch.yml"
        patch_path.write_text(_build_dsh_patch_yaml(ctx), encoding="utf-8")

        prompt_text = _build_dsh_prompt(ctx)
        t_start = time.monotonic()

        await emit(
            "thinking",
            "running",
            f"正在启动官方 DSH 无头进程（{ctx.model_name}）",
            "已启用多文件模块化拆写与后端自动单文件内联打包；Cordis Patch 已禁用 Bash/联网/子代理工具。",
            0,
        )

        init_sid = ctx.session_id if (ctx.session_id and ctx.session_id.startswith("session-")) else None
        sid, rc, final_kind, final_err, stderr_txt = await self._invoke_dsh_once(
            dsh_bin=dsh_bin,
            patch_path=patch_path,
            ctx=ctx,
            prompt_text=prompt_text,
            session_id=init_sid,
            t_start=t_start,
            emit=emit,
        )

        # Automatic self-healing recovery on max-tokens truncation (1 resume retry)
        if rc != 0 and final_kind == "max-tokens":
            elapsed = int((time.monotonic() - t_start) * 1000)
            await emit(
                "thinking",
                "running",
                "检测到单次输出触达长度上限，正在自动拆分续写恢复…",
                "已复用当前 DSH 会话并指令拆分为 styles.css / data.js / app.js / index.html 四个精炼小文件分别写入。",
                elapsed,
            )
            recovery_prompt = (
                "上一轮因单次写入内容过长触发 max-tokens 截断未能落盘。"
                "请立刻改为**严格分 4 个小文件**分别调用 `write` 落盘，每个文件不超过 200 行：\n"
                "1. `styles.css`（紧凑样式）\n"
                "2. `data.js`（精炼示例数据）\n"
                "3. `app.js`（交互逻辑与 `<canvas>` 程序化绘图，切勿手写长 SVG）\n"
                "4. `index.html`（引入上述 3 个本地文件）\n"
                "写完后立刻用 2 句话总结结束，不要回读文件。"
            )
            sid, rc, final_kind, final_err, stderr_txt = await self._invoke_dsh_once(
                dsh_bin=dsh_bin,
                patch_path=patch_path,
                ctx=ctx,
                prompt_text=recovery_prompt,
                session_id=sid,
                t_start=t_start,
                emit=emit,
            )

        if rc != 0:
            if final_kind == "max-tokens":
                raise RuntimeError("单次模型输出仍超出长度上限（max-tokens），建议适当精简需求范围或分两轮迭代生成")
            detail = final_err or stderr_txt or "进程返回非零状态码"
            raise RuntimeError(f"DSH CLI 非零退出（code={rc}）：{detail}")

        return sid or ctx.session_id or f"dsh_{ctx.run_id}"
