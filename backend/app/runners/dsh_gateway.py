from __future__ import annotations

import base64
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from app.runners.base import AgentRunContext, BaseAgentRunner, SafeWorkspaceTools, TraceCallback
from app.sanitizer import sanitize_text
from app.storage import atomic_write_text, get_project_sessions_dir
from app.validator import validate_html_artifact


SYSTEM_PROMPT = """你是公司内网「AI 交互原型工作台」的首席交互原型工程师，运行在严格安全沙箱的 Harness 环境中。
你的任务是根据用户需求和（可选的）团队共享图元参考，直接在工作区中编写或迭代高质量、可真实点击交互的离线单文件 HTML 原型 `index.html`。

【绝对红线（违反将触发系统校验失败并回滚）】
1. 禁止任何外部网络依赖！严禁出现任何 `http://`、`https://` 或 `//` 开头的 `<script src>`、`<link href>`、`<img src>`、`@import` 或 CSS `url(...)`（包括 Google Fonts、CDN Tailwind、CDN 图标库等全部禁用！）。
2. 所有 CSS 样式、JavaScript 交互逻辑、SVG 图标（允许内联 `<svg xmlns="http://www.w3.org/2000/svg">`）必须 100% 内联写在 `index.html` 中，确保断网双击即可运行。
3. 只能使用工作区白名单工具（`list_files`、`read_file`、`write_file`、`edit_file`），严禁尝试 Shell 或联网。
4. 若本轮挂载了共享图元，其文字说明与示意图已直接附在用户消息中；如需在页面中直接嵌入示意图请使用其 `export_asset_path`（如 `./assets/<hash>.png`）。

【高效执行策略（重要）】
- 如果是新建原型（工作区尚无 `index.html`），**不要浪费轮次调用 `list_files` 或 `read_file`**，请直接在第 1 步调用 `write_file("index.html", ...)` **一次性**输出完整、可运行的单文件 HTML 原型！
- **严禁分步写骨架或留占位符**（绝对禁止写 `<!--BODY-->`、`<!--TOPBAR-->`、`/*SCRIPT*/` 等占位注释或空文件！）。请控制 CSS 精炼紧凑（约 60~90 行），把完整可见的 HTML 页面结构 + 真实中文示例数据 + 完整可点击 JS 交互全部一次性写进 `index.html`（总计约 220~340 行，确保美观、完整、不截断）。
- 如果是迭代已有版本或回滚基线，先调用 `read_file("index.html")` 确认当前基线，再调用 `edit_file` 或 `write_file` 更新。

【界面美学与交互品质标准】
- 精致现代的企业级产品设计品味：统一设计变量、清晰留白、柔和卡片边框阴影、tabular-nums 数据排版、流畅交互动效。
- 必须可真实点击体验：搜索筛选即时过滤、点击列表行打开右侧详情抽屉、审批通过/驳回实时更新状态并弹出 Toast、内联 SVG 趋势图/步骤条，使用贴合业务的真实中文示例数据，并自适应桌面/平板/手机宽度。
"""


OPENAI_TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "列出当前项目安全工作区内的文件（包含 index.html 与 .context/elements/ 只读图元快照）",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取工作区内的文本文件内容，例如 index.html 或 .context/elements/manifest.json",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "相对工作区根目录的文件路径"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "创建或完整重写工作区内的文件（主要用于生成或重构 index.html）",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对路径，如 index.html"},
                    "content": {"type": "string", "description": "完整文件内容（必须是无外链的完整 HTML5 文档）"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "对工作区已有文件进行局部精准替换（适合迭代微调 index.html）",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对路径，如 index.html"},
                    "old_text": {"type": "string", "description": "要替换的精确原文本片段"},
                    "new_text": {"type": "string", "description": "替换后的新文本片段"},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
]


def _extract_html_from_markdown(text: str) -> str | None:
    m = re.search(r"```html\s*([\s\S]*?)```", text, re.IGNORECASE)
    if m and "<html" in m.group(1).lower():
        return m.group(1).strip()
    if "<!doctype html" in text.lower() or "<html" in text.lower():
        start = text.lower().find("<!doctype html")
        if start == -1:
            start = text.lower().find("<html")
        end = text.lower().rfind("</html>")
        if start != -1 and end != -1 and end > start:
            return text[start : end + 7].strip()
    return None


async def _stream_chat_completion(
    client: httpx.AsyncClient,
    endpoint: str,
    headers: dict[str, str],
    payload: dict[str, Any],
) -> tuple[str, str, list[dict[str, Any]]]:
    """
    Call OpenAI-compatible chat/completions with `stream=True` so tokens flow continuously
    without triggering idle HTTP ReadTimeout on long HTML generations.
    Returns (reasoning_content, text_content, assembled_tool_calls).
    """
    stream_payload = {**payload, "stream": True}
    reasoning_parts: list[str] = []
    content_parts: list[str] = []
    tool_calls_map: dict[int, dict[str, Any]] = {}

    async with client.stream("POST", endpoint, headers=headers, json=stream_payload) as resp:
        if resp.status_code >= 400:
            raw_err = (await resp.aread()).decode("utf-8", errors="replace")
            raise RuntimeError(f"Gateway HTTP {resp.status_code}: {sanitize_text(raw_err, 600)}")

        async for line in resp.aiter_lines():
            line = line.strip()
            if not line or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue

            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}

            rc = delta.get("reasoning_content")
            if rc:
                reasoning_parts.append(str(rc))

            c = delta.get("content")
            if c:
                content_parts.append(str(c))

            for tc in delta.get("tool_calls") or []:
                idx = int(tc.get("index", 0))
                entry = tool_calls_map.setdefault(
                    idx,
                    {
                        "id": tc.get("id") or f"call_{idx}",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    },
                )
                if tc.get("id"):
                    entry["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    entry["function"]["name"] += str(fn["name"])
                if fn.get("arguments"):
                    entry["function"]["arguments"] += str(fn["arguments"])

    assembled_calls = [tool_calls_map[k] for k in sorted(tool_calls_map.keys())]
    return "".join(reasoning_parts), "".join(content_parts), assembled_calls


class DeepSeekGatewayRunner(BaseAgentRunner):
    """
    Built-in DSH-compatible Autonomous Tool-Calling Harness Runner.
    Uses streaming chat/completions to avoid idle HTTP read timeouts, supports Vision dual-track
    element snapshots, positive-whitelist file tools, and fixed-cwd multi-turn session_id reuse.
    """

    engine_name = "dsh_gateway"

    def _session_file(self, ctx: AgentRunContext, session_id: str) -> Path:
        return get_project_sessions_dir(ctx.user_ldap, ctx.project_id) / f"{session_id}.json"

    def _load_session_messages(self, ctx: AgentRunContext, session_id: str) -> list[dict[str, Any]]:
        sf = self._session_file(ctx, session_id)
        if not sf.exists():
            return []
        try:
            data = json.loads(sf.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data[-12:]
        except Exception:
            pass
        return []

    def _save_session_messages(self, ctx: AgentRunContext, session_id: str, history: list[dict[str, Any]]) -> None:
        sf = self._session_file(ctx, session_id)
        atomic_write_text(sf, json.dumps(history[-16:], ensure_ascii=False, indent=2))

    async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
        session_id = ctx.session_id or f"sess_{uuid.uuid4().hex[:14]}"
        tools = SafeWorkspaceTools(ctx.project_dir)

        t0 = time.monotonic()
        elements = ctx.elements_manifest.get("elements", []) if ctx.elements_manifest else []

        if ctx.baseline_version > 0 or elements:
            parts = []
            if ctx.baseline_version > 0:
                parts.append(f"已加载历史基线 V{ctx.baseline_version} 代码至本地隔离工作区")
            if elements:
                names = "、".join(e["name"] for e in elements)
                parts.append(f"已挂载 {len(elements)} 个只读图元快照：{names}")
            if ctx.pending_revert_note:
                parts.append(f"已注入回滚基准锚定提示（保留历史会话上下文 {session_id[:12]}）")
            await emit(
                "read",
                "success",
                f"准备安全工作区上下文（基线 V{ctx.baseline_version} / {len(elements)} 个图元）",
                "\n".join(parts),
                int((time.monotonic() - t0) * 1000),
            )

        prior_history = self._load_session_messages(ctx, session_id)
        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        messages.extend(prior_history)

        prompt_sections: list[str] = []
        prompt_sections.append(
            f"【目标逻辑画布尺寸】当前工作台以 {ctx.viewport_width} × {ctx.viewport_height} CSS 像素的完整逻辑画布渲染并等比缩放预览。"
            "请按此真实屏幕尺寸设计高保真桌面级布局（例如左侧导航 + 顶部工具栏 + 横向多列 KPI 指标卡 + 信息密度合理的数据表格 + 滑出详情抽屉），不要把桌面布局挤成单列手机样式。"
        )
        if ctx.mode == "create":
            prompt_sections.append(
                "【从零重新设计】用户选择基于最新需求从零重构设计，请直接调用 write_file(\"index.html\", ...) 生成全新高保真离线交互原型。"
            )
        elif ctx.pending_revert_note:
            prompt_sections.append(
                f"【系统回滚基准锚定】{ctx.pending_revert_note}\n"
                f"请先调用 read_file(\"index.html\") 以当前磁盘上已还原的 V{ctx.baseline_version} 代码为唯一事实基准进行修改，"
                "记住用户之前不满意的方向，不要把已废弃版本的代码写回来。"
            )
        elif ctx.baseline_version > 0:
            prompt_sections.append(
                f"【当前基线状态】工作区已有上一版本 V{ctx.baseline_version} 的 index.html，请先读取或直接基于它迭代优化。"
            )
        else:
            prompt_sections.append(
                "【新建原型任务】当前工作区尚无 index.html，请直接调用 write_file(\"index.html\", ...) 生成完整离线可交互原型。"
            )

        if elements:
            elem_lines = ["【本轮挂载的共享图元清单（来自 .context/elements/manifest.json）】"]
            for idx, el in enumerate(elements, 1):
                elem_lines.append(
                    f"{idx}. 图元名称：{el['name']}（分类：{el.get('category', '通用控件')}）\n"
                    f"   交互与视觉说明：{el['description']}\n"
                    f"   本地示意图路径：{el['local_image_path']} | HTML嵌入路径：{el['export_asset_path']}"
                )
            prompt_sections.append("\n".join(elem_lines))

        prompt_sections.append(f"【用户本轮需求】\n{ctx.prompt}")
        text_prompt = "\n\n".join(prompt_sections)

        if ctx.supports_vision and elements:
            content_parts: list[dict[str, Any]] = [{"type": "text", "text": text_prompt}]
            for el in elements:
                img_path = ctx.project_dir / el["local_image_path"]
                if img_path.exists():
                    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
                    content_parts.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{b64}"},
                        }
                    )
            messages.append({"role": "user", "content": content_parts})
        else:
            messages.append({"role": "user", "content": text_prompt})

        endpoint = ctx.gateway_base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {ctx.api_key}",
            "Content-Type": "application/json",
            "User-Agent": "AI-Proto-Workbench/1.0",
        }

        wrote_html = False
        assistant_summary = ""
        auto_fix_attempted = False

        http_timeout = httpx.Timeout(connect=20.0, read=175.0, write=30.0, pool=15.0)
        async with httpx.AsyncClient(timeout=http_timeout) as client:
            for step in range(1, ctx.max_steps + 1):
                step_start = time.monotonic()
                await emit(
                    "thinking",
                    "running",
                    f"AI 正在流式思考并生成第 {step} 步操作（模型：{ctx.model_name}）",
                    f"流式连接内网网关（白名单工具：{', '.join(SafeWorkspaceTools.ALLOWED_TOOL_NAMES)}，已禁用 Bash 与联网）",
                    0,
                )

                payload: dict[str, Any] = {
                    "model": ctx.model_name,
                    "messages": messages,
                    "tools": OPENAI_TOOLS_SCHEMA,
                    "tool_choice": "auto",
                    "max_tokens": ctx.max_tokens,
                }
                if ctx.temperature is not None:
                    payload["temperature"] = ctx.temperature

                reasoning, content, tool_calls = await _stream_chat_completion(
                    client, endpoint, headers, payload
                )

                step_ms = int((time.monotonic() - step_start) * 1000)

                thought_detail = reasoning.strip() or content.strip()
                if thought_detail:
                    await emit(
                        "thinking",
                        "success",
                        f"完成第 {step} 步思考与方案规划",
                        sanitize_text(thought_detail, max_len=1500),
                        step_ms,
                    )

                assistant_msg: dict[str, Any] = {"role": "assistant", "content": content}
                if tool_calls:
                    assistant_msg["tool_calls"] = tool_calls
                messages.append(assistant_msg)

                if tool_calls:
                    for tc in tool_calls:
                        fn = tc.get("function", {})
                        tool_name = fn.get("name", "")
                        raw_args = fn.get("arguments", "{}")
                        tool_start = time.monotonic()
                        try:
                            args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                            parse_err = None
                        except json.JSONDecodeError as exc:
                            args = {}
                            parse_err = f"工具参数 JSON 解析失败（可能输出过长被截断）：{exc}"

                        if parse_err:
                            tool_output = (
                                f"{parse_err}。请保持 CSS 精炼紧凑，重新调用 write_file(\"index.html\", content) "
                                "一次性输出完整、可运行的 HTML5 页面。"
                            )
                            await emit(
                                "edit",
                                "error",
                                f"工具参数解析异常，引导模型重试 ({tool_name})",
                                sanitize_text(tool_output, max_len=500),
                                int((time.monotonic() - tool_start) * 1000),
                            )
                        elif tool_name not in SafeWorkspaceTools.ALLOWED_TOOL_NAMES:
                            tool_output = f"安全策略拦截：工具 `{tool_name}` 不在白名单中（仅允许安全文件读写）"
                            await emit(
                                "validate",
                                "error",
                                f"安全白名单拦截非授权工具：{tool_name}",
                                tool_output,
                                int((time.monotonic() - tool_start) * 1000),
                            )
                        elif tool_name == "list_files":
                            tool_output = tools.list_files()
                            await emit(
                                "read",
                                "success",
                                "扫描工作区目录结构",
                                sanitize_text(tool_output, max_len=1200),
                                int((time.monotonic() - tool_start) * 1000),
                            )
                        elif tool_name == "read_file":
                            path = str(args.get("path", ""))
                            try:
                                tool_output = tools.read_file(path)
                                st = "success"
                                title = f"读取工作区文件：{path}"
                            except Exception as exc:
                                tool_output = f"读取被拦截：{exc}"
                                st = "error"
                                title = f"读取文件受限：{path}"
                            await emit(
                                "read",
                                st,
                                title,
                                sanitize_text(tool_output[:800], max_len=800),
                                int((time.monotonic() - tool_start) * 1000),
                            )
                        elif tool_name == "write_file":
                            path = str(args.get("path", "index.html"))
                            file_content = str(args.get("content", ""))
                            try:
                                tool_output = tools.write_file(path, file_content)
                                if path.strip().lstrip("./") == "index.html":
                                    wrote_html = True
                                st = "success"
                                title = f"编写原型文件：{path}（{len(file_content)} 字符）"
                            except Exception as exc:
                                tool_output = f"写入失败：{exc}"
                                st = "error"
                                title = f"写入文件受限：{path}"
                            await emit(
                                "edit",
                                st,
                                title,
                                sanitize_text(tool_output, max_len=800),
                                int((time.monotonic() - tool_start) * 1000),
                            )
                        elif tool_name == "edit_file":
                            path = str(args.get("path", "index.html"))
                            old_text = str(args.get("old_text", ""))
                            new_text = str(args.get("new_text", ""))
                            try:
                                tool_output = tools.edit_file(path, old_text, new_text)
                                if path.strip().lstrip("./") == "index.html" and "已成功" in tool_output:
                                    wrote_html = True
                                st = "success" if "已成功" in tool_output else "error"
                                title = f"增量修改原型：{path}"
                            except Exception as exc:
                                tool_output = f"修改失败：{exc}"
                                st = "error"
                                title = f"修改文件受限：{path}"
                            await emit(
                                "edit",
                                st,
                                title,
                                sanitize_text(tool_output, max_len=800),
                                int((time.monotonic() - tool_start) * 1000),
                            )

                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.get("id", f"call_{step}"),
                                "content": tool_output,
                            }
                        )

                    # Quick pre-check after writing index.html
                    index_file = ctx.project_dir / "index.html"
                    if wrote_html and index_file.exists():
                        val = validate_html_artifact(index_file.read_text(encoding="utf-8", errors="replace"))
                        if val.ok:
                            # Valid HTML already written cleanly — finish immediately without extra LLM round-trip!
                            break
                        elif not auto_fix_attempted:
                            auto_fix_attempted = True
                            err_text = "；".join(val.errors)
                            await emit(
                                "validate",
                                "running",
                                "预检发现潜在外链或结构问题，触发 AI 自动修复",
                                sanitize_text(err_text, max_len=600),
                                0,
                            )
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        f"【自动预检未通过】当前 index.html 触发了内网离线校验拦截：{err_text}。"
                                        "请立即修改 index.html，移除所有外部 http/https 资源链接并改为纯内联样式/脚本。"
                                    ),
                                }
                            )
                    continue

                assistant_summary = content.strip()
                if not wrote_html:
                    extracted = _extract_html_from_markdown(assistant_summary)
                    if extracted:
                        w_start = time.monotonic()
                        tools.write_file("index.html", extracted)
                        wrote_html = True
                        await emit(
                            "edit",
                            "success",
                            f"自动提取并写入原型代码 index.html（{len(extracted)} 字符）",
                            "模型在回复中直接输出了完整 HTML，Harness 已自动落盘至安全工作区。",
                            int((time.monotonic() - w_start) * 1000),
                        )
                break

        summary_note = assistant_summary[:600] if assistant_summary else "已完成本轮 index.html 原型生成与更新。"
        prior_history.append({"role": "user", "content": text_prompt[:3000]})
        prior_history.append({"role": "assistant", "content": summary_note})
        self._save_session_messages(ctx, session_id, prior_history)

        return session_id
