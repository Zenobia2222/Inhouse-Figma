from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import time
from pathlib import Path
from typing import Any, Optional

from app.assembly_contract import build_assembly_prompt_section
from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback


def _collect_reference_images(project_dir: Path) -> list[Path]:
    """Discover mounted reference images under `.context/elements/` (`reference_design.png` & `ref_*.png`)."""
    elem_dir = project_dir / ".context" / "elements"
    if not elem_dir.exists() or not elem_dir.is_dir():
        return []
    found: list[Path] = []
    seen: set[Path] = set()
    primary = elem_dir / "reference_design.png"
    if primary.exists() and primary.is_file():
        rp = primary.resolve()
        seen.add(rp)
        found.append(primary)
    for p in sorted(elem_dir.glob("ref_*.png")):
        if p.is_file():
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                found.append(p)
    return found


def _normalize_responses_base_url(url: str) -> str:
    cleaned = (url or "").strip().rstrip("/").replace('"', "")
    if not cleaned:
        return ""
    if cleaned.lower().endswith("/v1"):
        return cleaned
    return f"{cleaned}/v1"


def write_isolated_codex_config(user_home: Path, gateway_base_url: str) -> Path:
    """
    Write minimal per-user `$CODEX_HOME/config.toml` pointing to ProtoForge Gateway via Responses API.
    NEVER writes plaintext API keys to disk (uses `env_key = "OPENAI_API_KEY"`).
    """
    codex_home = user_home / ".codex"
    codex_home.mkdir(parents=True, exist_ok=True)
    base_url = _normalize_responses_base_url(gateway_base_url)
    toml_text = (
        'approval_policy = "never"\n'
        'sandbox_mode = "danger-full-access"\n'
        'model_provider = "protoforge"\n\n'
        "[model_providers.protoforge]\n"
        'name = "ProtoForge Gateway"\n'
        f'base_url = "{base_url}"\n'
        'env_key = "OPENAI_API_KEY"\n'
        'wire_api = "responses"\n'
    )
    (codex_home / "config.toml").write_text(toml_text, encoding="utf-8")
    return codex_home


CODEX_FROZEN_PROMPT_CONTRACT = """Codex CLI 零 Harness 冻结模式，不注入额外长篇系统规则。
以下为实际生效的 3 条精简规则（系统锁定，不可编辑）：

1. 目标画布分辨率为 {viewport_width}×{viewport_height}，最终入口必须为当前目录的 `index.html`（文件组织方式自由发挥）。
2. 离线自包含底线：禁止任何外链 CDN（`http://` 或 `https://` 脚本、样式、字体或图片），图片与 SVG 使用本地 `./assets/<hash>.(png|svg)`。禁止在终端执行 `npm install`（浏览器、字体包或 CLI 工具）及调用不存在的 `apply_patch` 命令，请直接使用本地已安装环境或标准文件读写修改代码。
3. 动态挂载上下文路径（按当前运行实际存在项注入）：
   - MasterGo 离线设计快照位于 `.context/mastergo/index.json` 与 `.context/mastergo/sections/chunk_*.json`。
   - 所有 `./assets/<hash>.(png|svg)` 资产已就绪于当前目录 `./assets/` 下，直接检查或引用即可，无需搜索工作区外目录；需要查看本地图片内容时请直接调用内置 `view_image` 工具，禁止使用 PIL/montage/chafa/viu 拼图或终端预览。
   - 设计稿参考图已通过 `-i` 参数直接挂载。
   - 可用图元清单位于 `.context/elements/manifest.json`。
   - 若工作区无以上上下文，则告知当前为干净目录，直接按需求实现。
4. 环境已预装 chromium、中文字体（Noto Sans CJK）与 imagemagick；写文件直接用 cat <<'EOF' > file 或 Python，禁止在 bash 中调用 apply_patch 或 npm install 安装浏览器/字体/Codex。
（随后原样附加可选的【基线回退提示】与【用户需求】）"""


def _build_minimal_codex_prompt(ctx: AgentRunContext, ref_images: Optional[list[Path]] = None) -> str:
    """
    Zero-Harness minimal prompt for Codex CLI experiment:
    Only 4 concise factual constraints + actual existing context paths + user prompt.
    """
    if ref_images is None:
        ref_images = _collect_reference_images(ctx.project_dir)

    lines: list[str] = [
        f"1. 目标画布分辨率为 {ctx.viewport_width}×{ctx.viewport_height}，最终入口必须为当前目录的 `index.html`（文件组织方式自由发挥）。",
        "2. 离线自包含底线：禁止任何外链 CDN（`http://` 或 `https://` 脚本、样式、字体或图片），图片与 SVG 使用本地 `./assets/<hash>.(png|svg)`。禁止在终端执行 `npm install`（浏览器、字体包或 CLI 工具）及调用不存在的 `apply_patch` 命令，请直接使用本地已安装环境或标准文件读写修改代码。",
    ]

    ctx_facts: list[str] = []
    if ctx.mastergo_bundle_id:
        ctx_facts.append(
            "MasterGo 离线设计快照位于 `.context/mastergo/index.json` 与 `.context/mastergo/sections/chunk_*.json`。"
        )
    if ctx.mastergo_bundle_id or (ctx.project_dir / "assets").exists():
        ctx_facts.append(
            "所有 `./assets/<hash>.(png|svg)` 资产已就绪于当前目录 `./assets/` 下，直接检查或引用即可，无需搜索工作区外目录；需要查看本地图片内容时请直接调用内置 `view_image` 工具，禁止使用 PIL/montage/chafa/viu 拼图或终端预览。"
        )
    if ref_images:
        ctx_facts.append(f"设计稿参考图（共 {len(ref_images)} 张）已通过 `-i` 参数直接挂载。")
    manifest_file = ctx.project_dir / ".context" / "elements" / "manifest.json"
    if manifest_file.exists() or bool((ctx.elements_manifest or {}).get("elements")):
        ctx_facts.append("可用图元清单位于 `.context/elements/manifest.json`。")

    manifest = ctx.elements_manifest or {}
    source_pages = manifest.get("source_pages") or []
    is_assembly = ctx.run_kind == "assembly" or ctx.page_type == "flow"
    if is_assembly and source_pages:
        ctx_facts.append("只读源页面位于 .context/source_pages/。")
    if ctx_facts:
        lines.append("3. 当前可用上下文路径：\n   - " + "\n   - ".join(ctx_facts))
    else:
        lines.append("3. 当前工作区为干净目录，请直接按需求实现。")

    parts: list[str] = ["\n".join(lines)]
    if is_assembly and (source_pages or ctx.assembly_plan):
        parts.append(build_assembly_prompt_section(
            source_pages, manifest.get("inherited_assets") or [], ctx.assembly_plan, ctx.baseline_version
        ))
    if ctx.pending_revert_note:
        parts.append(f"【基线回退提示】\n{ctx.pending_revert_note}")
    parts.append(f"【用户需求】\n{ctx.prompt}")
    return "\n\n".join(parts)


def _signal_process_group(proc: asyncio.subprocess.Process, sig: int) -> None:
    try:
        if os.name != "nt":
            os.killpg(os.getpgid(proc.pid), sig)
        else:
            if sig == signal.SIGTERM:
                proc.terminate()
            else:
                proc.kill()
    except ProcessLookupError:
        pass
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


async def _terminate_proc_group(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    _signal_process_group(proc, signal.SIGTERM)
    try:
        await asyncio.wait_for(proc.wait(), timeout=3.0)
    except asyncio.TimeoutError:
        _signal_process_group(proc, getattr(signal, "SIGKILL", signal.SIGTERM))
        try:
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            pass


class CodexCLIRunner(BaseAgentRunner):
    """
    Experimental Zero-Harness Headless Codex CLI (`codex exec --json`) Runner:
    - Per-user physical isolation via `CODEX_HOME=<user_home>/.codex` + `OPENAI_API_KEY` env var.
    - Uses OpenAI Responses API (`wire_api = "responses"`).
    - Supports `codex exec resume` for multi-turn continuation via persisted `thread_id`.
    """

    engine_name = "codex_cli"
    STREAM_LIMIT = 8 * 1024 * 1024

    async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
        codex_bin = shutil.which("codex")
        if not codex_bin:
            raise RuntimeError(
                "未在当前环境 PATH 中检测到 Codex CLI (`codex`)，请确认已安装 codex-cli。"
            )

        user_home = ctx.user_home_dir or (ctx.project_dir / ".codex_home")
        user_home.mkdir(parents=True, exist_ok=True)
        codex_home = write_isolated_codex_config(user_home, ctx.gateway_base_url)

        ref_images = _collect_reference_images(ctx.project_dir)
        full_prompt = ctx.prompt if ctx.task_kind == "sfs" else _build_minimal_codex_prompt(ctx, ref_images)
        try:
            ctx_dir = ctx.project_dir / ".context"
            ctx_dir.mkdir(parents=True, exist_ok=True)
            (ctx_dir / "last_prompt.txt").write_text(full_prompt, encoding="utf-8")
        except Exception:
            pass

        is_resume = bool(ctx.session_id and ctx.baseline_version > 0)
        if is_resume:
            cmd = [
                codex_bin,
                "exec",
                "resume",
                "--json",
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
                "-m",
                ctx.model_name,
                ctx.session_id or "",
                "-",
            ]
        else:
            cmd = [
                codex_bin,
                "exec",
                "--json",
                "--skip-git-repo-check",
                "--dangerously-bypass-approvals-and-sandbox",
                "-C",
                str(ctx.project_dir),
                "-m",
                ctx.model_name,
            ]
            for img in ref_images:
                cmd.extend(["-i", str(img)])
            cmd.append("-")

        base_url = _normalize_responses_base_url(ctx.gateway_base_url)
        env = {
            **os.environ,
            "HOME": str(user_home),
            "CODEX_HOME": str(codex_home),
            "OPENAI_API_KEY": ctx.api_key,
            "OPENAI_BASE_URL": base_url,
        }

        t_start = time.monotonic()
        await emit(
            "thinking",
            "running",
            f"正在启动 Codex CLI 无头进程（{ctx.model_name}）",
            f"Responses API | 零 Harness 实验轨道 | {'续会话 resume' if is_resume else '新会话'}",
            0,
        )

        popen_kwargs: dict[str, Any] = {
            "cwd": str(ctx.project_dir),
            "env": env,
            "stdin": asyncio.subprocess.PIPE,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "limit": self.STREAM_LIMIT,
        }
        if os.name != "nt":
            popen_kwargs["start_new_session"] = True

        proc = await asyncio.create_subprocess_exec(*cmd, **popen_kwargs)
        assert proc.stdin is not None
        proc.stdin.write(full_prompt.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        thread_id: str = ctx.session_id or ""
        last_error_msg: Optional[str] = None
        stderr_buf = bytearray()

        async def _consume_stderr() -> None:
            assert proc.stderr is not None
            while True:
                chunk = await proc.stderr.read(4096)
                if not chunk:
                    break
                stderr_buf.extend(chunk)
                if len(stderr_buf) > 8192:
                    del stderr_buf[: len(stderr_buf) - 4096]

        async def _map_event(event: dict[str, Any], elapsed_ms: int) -> None:
            nonlocal thread_id, last_error_msg
            etype = str(event.get("type") or "")

            if etype == "thread.started":
                tid = str(event.get("thread_id") or event.get("id") or "").strip()
                if tid:
                    thread_id = tid
                await emit("thinking", "running", "Codex 会话已建立", f"thread_id={thread_id}", elapsed_ms)
                return

            if etype in ("error", "turn.failed"):
                err_obj = event.get("error")
                emsg = (
                    err_obj.get("message", str(err_obj))
                    if isinstance(err_obj, dict)
                    else str(event.get("message") or err_obj or "Codex 执行失败")
                )
                last_error_msg = emsg[:500]
                await emit("thinking", "error", "Codex 返回错误", last_error_msg, elapsed_ms)
                return

            # Normalize item envelope (`item.started` / `item.completed` / `item.updated`) or direct event
            item = event.get("item") if isinstance(event.get("item"), dict) else event
            itype = str(item.get("type") or etype)
            is_completed = etype.endswith(".completed") or str(item.get("status") or "") == "completed"
            is_failed = str(item.get("status") or "") == "failed"

            if itype == "reasoning":
                text = str(item.get("text") or item.get("summary") or "").strip()
                await emit(
                    "thinking",
                    "success" if is_completed else "running",
                    "Codex 思考推理",
                    text[:300],
                    elapsed_ms,
                )
            elif itype == "command_execution":
                cmd_str = str(item.get("command") or item.get("cmd") or "").strip()
                exit_code = item.get("exit_code")
                status_str = "error" if (is_failed or (exit_code not in (None, 0))) else ("success" if is_completed else "running")
                await emit(
                    "read",
                    status_str,
                    "执行工作区读取/检查命令",
                    cmd_str[:240],
                    elapsed_ms,
                )
            elif itype == "file_change":
                changes = item.get("changes")
                if isinstance(changes, list) and changes:
                    paths = [str(c.get("path") or "") for c in changes if isinstance(c, dict) and c.get("path")]
                    detail = ", ".join(paths[:6])
                else:
                    detail = str(item.get("path") or item.get("file") or "更新工作区文件")
                await emit(
                    "edit",
                    "success" if is_completed else "running",
                    "写入/修改原型文件",
                    detail[:240],
                    elapsed_ms,
                )
            elif itype == "tool_call":
                tool_name = str(item.get("tool") or item.get("name") or "tool").strip()
                detail = str(item.get("path") or item.get("arguments") or tool_name).strip()
                status_str = "error" if is_failed else ("success" if is_completed else "running")
                title = "查看本地图片（view_image）" if tool_name == "view_image" else f"调用工具：{tool_name}"
                await emit(
                    "read",
                    status_str,
                    title,
                    detail[:240],
                    elapsed_ms,
                )
            elif itype == "agent_message":
                text = str(item.get("text") or item.get("content") or "").strip()
                await emit(
                    "thinking",
                    "success",
                    "Codex 阶段总结",
                    text[:360],
                    elapsed_ms,
                )

        async def _consume_stdout() -> None:
            assert proc.stdout is not None
            async for raw_line in proc.stdout:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(ev, dict):
                    elapsed_ms = int((time.monotonic() - t_start) * 1000)
                    await _map_event(ev, elapsed_ms)

        try:
            await asyncio.gather(_consume_stdout(), _consume_stderr())
            rc = await proc.wait()
        except (asyncio.CancelledError, asyncio.TimeoutError):
            await _terminate_proc_group(proc)
            raise
        except Exception:
            await _terminate_proc_group(proc)
            raise

        if rc != 0:
            err_tail = stderr_buf.decode("utf-8", errors="replace")[-1000:]
            if ctx.api_key:
                err_tail = err_tail.replace(ctx.api_key, "***")
            reason = last_error_msg or err_tail.strip() or f"Codex CLI 退出码 {rc}"
            raise RuntimeError(f"Codex CLI 执行失败：{reason[:400]}")

        return thread_id
