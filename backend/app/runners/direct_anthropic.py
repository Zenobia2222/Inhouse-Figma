from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import httpx
from PIL import Image

from app.config import settings
from app.deconstruct import _normalize_messages_endpoint
from app.runners.base import AgentRunContext, BaseAgentRunner, SafeWorkspaceTools, TraceCallback
from app.runners.cc_cli import _build_cc_prompt, _is_v0_static_reconstruction
from app.sanitizer import sanitize_text

logger = logging.getLogger(__name__)

_IMG_MAX_EDGE = 1568
_MAX_TOOL_ROUNDS = 32

_TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "ListFiles",
        "description": "List all files in the current workspace directory (excluding internal session logs).",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "Read",
        "description": (
            "Read a file inside the workspace. Supports both text files (HTML/CSS/JS/JSON) "
            "and PNG/JPG/WebP image files (returns visual image content directly)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Relative path inside the workspace."}
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "Write",
        "description": "Create or overwrite a text file inside the workspace (cannot write into .context/).",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Relative path, e.g. styles.css or index.html"},
                "content": {"type": "string", "description": "Complete file contents"},
            },
            "required": ["file_path", "content"],
        },
    },
    {
        "name": "Edit",
        "description": "Replace an exact substring `old_string` with `new_string` inside an existing file.",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Relative path to edit"},
                "old_string": {"type": "string", "description": "Exact existing text to replace"},
                "new_string": {"type": "string", "description": "Replacement text"},
            },
            "required": ["file_path", "old_string", "new_string"],
        },
    },
    {
        "name": "Grep",
        "description": "Search for a regex or literal pattern across workspace source files.",
        "input_schema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Regex or substring to search"},
                "file_path": {"type": "string", "description": "Optional specific file path to search"},
            },
            "required": ["pattern"],
        },
    },
]


def _encode_image_tool_result(path: Path) -> list[dict[str, Any]]:
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        if max(w, h) > _IMG_MAX_EDGE:
            scale = _IMG_MAX_EDGE / float(max(w, h))
            rgb = rgb.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="PNG", compress_level=6)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return [
        {"type": "text", "text": f"[Image {path.name}, original {w}x{h}px]"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}},
    ]


def _compact_images_for_api(messages: list[dict[str, Any]], keep_recent: int = 4) -> list[dict[str, Any]]:
    """
    Keep only the most recent `keep_recent` base64 image blocks in the live API request so
    subsequent CSS Edit turns do not re-upload 8-12 full-resolution PNGs on every single step.
    """
    # Collect coordinates (msg_idx, blk_idx, sub_idx_or_none) of every image block in chronological order
    img_locs: list[tuple[int, int, Optional[int]]] = []
    for mi, m in enumerate(messages):
        content = m.get("content")
        if not isinstance(content, list):
            continue
        for bi, b in enumerate(content):
            if not isinstance(b, dict):
                continue
            if b.get("type") == "image":
                img_locs.append((mi, bi, None))
            elif b.get("type") == "tool_result" and isinstance(b.get("content"), list):
                for si, sb in enumerate(b["content"]):
                    if isinstance(sb, dict) and sb.get("type") == "image":
                        img_locs.append((mi, bi, si))

    if len(img_locs) <= keep_recent:
        return messages

    drop_set = set(img_locs[:-keep_recent])
    out: list[dict[str, Any]] = []
    for mi, m in enumerate(messages):
        content = m.get("content")
        if not isinstance(content, list):
            out.append(m)
            continue
        new_blocks: list[Any] = []
        for bi, b in enumerate(content):
            if (mi, bi, None) in drop_set:
                new_blocks.append({"type": "text", "text": "[Image already inspected]"})
                continue
            if isinstance(b, dict) and b.get("type") == "tool_result" and isinstance(b.get("content"), list):
                new_sub = [
                    (
                        {"type": "text", "text": "[Image already inspected]"}
                        if (mi, bi, si) in drop_set
                        else sb
                    )
                    for si, sb in enumerate(b["content"])
                ]
                new_blocks.append({**b, "content": new_sub})
            else:
                new_blocks.append(b)
        out.append({**m, "content": new_blocks})
    return out


def _strip_images_from_history(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep saved session JSON compact by replacing base64 image blobs with lightweight notes on disk."""
    cleaned: list[dict[str, Any]] = []
    for m in messages:
        content = m.get("content")
        if not isinstance(content, list):
            cleaned.append(m)
            continue
        new_blocks: list[Any] = []
        for b in content:
            if not isinstance(b, dict):
                new_blocks.append(b)
                continue
            if b.get("type") == "image":
                new_blocks.append({"type": "text", "text": "[Previous image omitted in persisted session]"})
            elif b.get("type") == "tool_result" and isinstance(b.get("content"), list):
                sub_clean = [
                    ({"type": "text", "text": "[Previous image omitted]"} if isinstance(sb, dict) and sb.get("type") == "image" else sb)
                    for sb in b["content"]
                ]
                new_blocks.append({**b, "content": sub_clean})
            else:
                new_blocks.append(b)
        cleaned.append({**m, "content": new_blocks})
    return cleaned


def _sanitize_history_for_resume(messages: list[dict[str, Any]], max_tail: int = 24) -> list[dict[str, Any]]:
    """
    Guarantee strict Anthropic Messages API invariants when loading/saving session history:
    - Never start on an assistant message or a user tool_result message (which would lack a prior tool_use).
    - Never end on an assistant message containing unmatched tool_use blocks.
    """
    sliced = list(messages[-max_tail:]) if len(messages) > max_tail else list(messages)

    def _is_tool_result_msg(msg: dict[str, Any]) -> bool:
        if msg.get("role") != "user":
            return False
        content = msg.get("content")
        return isinstance(content, list) and any(
            isinstance(b, dict) and b.get("type") == "tool_result" for b in content
        )

    def _has_tool_use(msg: dict[str, Any]) -> bool:
        if msg.get("role") != "assistant":
            return False
        content = msg.get("content")
        return isinstance(content, list) and any(
            isinstance(b, dict) and b.get("type") == "tool_use" for b in content
        )

    while sliced and (sliced[0].get("role") != "user" or _is_tool_result_msg(sliced[0])):
        sliced.pop(0)

    # Drop any trailing assistant message with tool_use that lacks a following tool_result
    while sliced and _has_tool_use(sliced[-1]):
        sliced.pop()

    # Also verify internal pairing: every assistant tool_use must be immediately followed by user tool_result
    cleaned: list[dict[str, Any]] = []
    i = 0
    while i < len(sliced):
        msg = sliced[i]
        if _has_tool_use(msg):
            if i + 1 < len(sliced) and _is_tool_result_msg(sliced[i + 1]):
                cleaned.append(msg)
                cleaned.append(sliced[i + 1])
                i += 2
                continue
            # Unpaired assistant tool_use -> strip tool_use blocks, keep text if any
            text_only = [b for b in (msg.get("content") or []) if isinstance(b, dict) and b.get("type") == "text"]
            if text_only:
                cleaned.append({"role": "assistant", "content": text_only})
            i += 1
            continue
        cleaned.append(msg)
        i += 1
    return cleaned


class DirectAnthropicAgentRunner(BaseAgentRunner):
    """
    Zero-CLI-dependency headless agent runner using Anthropic `/v1/messages` tool-use loop
    with `SafeWorkspaceTools` (multimodal Read + Write + Edit + ListFiles + Grep).
    Used automatically when local `claude` CLI is unavailable (e.g., Windows host experiments)
    or when explicitly selected.
    """

    engine_name = "direct_anthropic"

    async def run(self, ctx: AgentRunContext, emit: TraceCallback) -> str:
        full_prompt = ctx.prompt if ctx.task_kind == "sfs" else _build_cc_prompt(ctx)
        ctx_dir = ctx.project_dir / ".context"
        ctx_dir.mkdir(parents=True, exist_ok=True)
        try:
            (ctx_dir / "last_prompt.txt").write_text(full_prompt, encoding="utf-8")
        except Exception:
            pass

        tools = SafeWorkspaceTools(ctx.project_dir)
        endpoint = _normalize_messages_endpoint(ctx.gateway_base_url, protocol="anthropic")
        headers = {
            "x-api-key": ctx.api_key,
            "Authorization": f"Bearer {ctx.api_key}",
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

        sessions_dir = ctx_dir / "sessions"
        sessions_dir.mkdir(parents=True, exist_ok=True)
        session_id = ctx.session_id if (ctx.session_id and re.match(r"^[a-zA-Z0-9_-]{8,80}$", ctx.session_id)) else f"da_{uuid.uuid4().hex[:16]}"
        session_file = sessions_dir / f"{session_id}.json"

        if (settings.ds_static_batch_enabled and _is_v0_static_reconstruction(ctx) and ctx.supports_vision
                and (ctx.model_name == "deepseek-flash" or not shutil.which("claude"))
                and ctx.elements_manifest.get("reference_image_path")
                and len(ctx.elements_manifest.get("reference_images") or []) <= 1):
            from app.runners.static_batch import run_batch
            return await asyncio.wait_for(
                run_batch(ctx, full_prompt, tools, endpoint, headers, emit, session_id),
                timeout=ctx.timeout_seconds,
            )

        messages: list[dict[str, Any]] = []
        if ctx.session_id and session_file.is_file():
            try:
                loaded = json.loads(session_file.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    messages = _sanitize_history_for_resume(loaded, max_tail=24)
            except Exception:
                messages = []

        messages.append({"role": "user", "content": full_prompt})

        system_prompt = (
            "你是 ProtoForge 无头高保真原型工程 Agent。你只能通过提供的受限工作区工具（ListFiles / Read / Write / Edit / Grep）"
            "读取参考材料并写入静态离线前端代码。严禁尝试执行 Shell 命令或引入任何外部网络资源。"
            "创建大文件时请分步逐个调用 Write（先写 styles.css，下一轮再写 index.html），避免单次并发写入过长触发输出截断。"
        )
        max_tokens = max(4096, min(int(ctx.max_tokens or 48000), 65536))
        t_start = time.monotonic()
        await emit(
            "thinking",
            "running",
            f"正在启动直连 Anthropic 代理循环（{ctx.model_name}）",
            f"受限工作区工具：Read(含视觉), Write, Edit, ListFiles, Grep | 会话 {session_id[:12]}…",
            0,
        )

        write_edit_count = 0
        if ctx.page_type == "flow":
            max_write_edits = None
        elif ctx.prompt_override:
            # V0 visual RSI refine rounds often adjust multiple CSS regions + HTML cleanup
            max_write_edits = 28
        elif ctx.generation_mode == "multi_screen":
            max_write_edits = 24
        else:
            max_write_edits = 20
        per_req_timeout = max(60.0, min(float(ctx.timeout_seconds), 180.0))

        async with httpx.AsyncClient(timeout=httpx.Timeout(per_req_timeout, connect=15.0), trust_env=False) as client:
            for step in range(1, _MAX_TOOL_ROUNDS + 1):
                remaining = float(ctx.timeout_seconds) - (time.monotonic() - t_start)
                if remaining <= 20.0:
                    idx_ok = (ctx.project_dir / "index.html").is_file() and (ctx.project_dir / "index.html").stat().st_size > 200
                    if write_edit_count > 0 and idx_ok:
                        await emit(
                            "thinking",
                            "success",
                            "接近单轮时间上限，已安全收尾进入渲染验收",
                            f"已保留本轮完成的 {write_edit_count} 处文件修改，跳过剩余微调直接进入打包验收。",
                            int((time.monotonic() - t_start) * 1000),
                        )
                        break
                    raise TimeoutError(f"直连代理超过 {ctx.timeout_seconds} 秒总超时限制")

                body: dict[str, Any] = {
                    "model": ctx.model_name,
                    "max_tokens": max_tokens,
                    "system": system_prompt,
                    "tools": _TOOL_DEFS,
                    "messages": _compact_images_for_api(messages, keep_recent=4),
                }
                if ctx.temperature is not None:
                    body["temperature"] = float(ctx.temperature)

                resp = None
                last_net_exc: Optional[Exception] = None
                for attempt in range(3):
                    try:
                        resp = await client.post(endpoint, headers=headers, json=body)
                        if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                            await asyncio.sleep(2.0 * (attempt + 1))
                            continue
                        break
                    except (httpx.RemoteProtocolError, httpx.ReadTimeout, httpx.ConnectError, httpx.ReadError) as exc:
                        last_net_exc = exc
                        if attempt < 2:
                            await asyncio.sleep(2.0 * (attempt + 1))
                            continue
                        raise
                if resp is None:
                    raise RuntimeError(f"直连模型请求失败: {last_net_exc}")
                if resp.status_code >= 400:
                    raise RuntimeError(
                        f"直连模型返回 HTTP {resp.status_code}: {sanitize_text(resp.text, 400)}"
                    )
                payload = resp.json()
                blocks = payload.get("content") or []
                stop_reason = payload.get("stop_reason") or "end_turn"
                elapsed = int((time.monotonic() - t_start) * 1000)

                assistant_blocks: list[dict[str, Any]] = []
                tool_uses: list[dict[str, Any]] = []
                for blk in blocks:
                    if not isinstance(blk, dict):
                        continue
                    btype = blk.get("type")
                    if btype == "text":
                        txt = str(blk.get("text") or "").strip()
                        if txt:
                            assistant_blocks.append({"type": "text", "text": txt})
                            await emit(
                                "thinking",
                                "success",
                                "模型阶段反馈",
                                sanitize_text(txt, max_len=1200),
                                elapsed,
                            )
                    elif btype == "tool_use":
                        assistant_blocks.append(
                            {
                                "type": "tool_use",
                                "id": str(blk.get("id") or f"tu_{uuid.uuid4().hex[:10]}"),
                                "name": str(blk.get("name") or ""),
                                "input": blk.get("input") if isinstance(blk.get("input"), dict) else {},
                            }
                        )
                        tool_uses.append(assistant_blocks[-1])

                if assistant_blocks:
                    messages.append({"role": "assistant", "content": assistant_blocks})

                if not tool_uses:
                    if stop_reason == "max_tokens" and step < _MAX_TOOL_ROUNDS:
                        messages.append(
                            {
                                "role": "user",
                                "content": "上一条输出触达 max_tokens 上限被截断，请直接调用 Write 分步落盘 styles.css 与 index.html（每次只写一个文件）。",
                            }
                        )
                        continue
                    await emit(
                        "thinking",
                        "success",
                        "本轮代码编写完毕",
                        f"共执行 {step} 步模型调用，准备进入打包与质量验收。",
                        elapsed,
                    )
                    break

                # Note: Always process tool_uses when present even if stop_reason == "max_tokens",
                # so every assistant tool_use receives a matching tool_result block.
                truncated_turn = stop_reason == "max_tokens"
                tool_results: list[dict[str, Any]] = []
                early_stop_hit = False
                for tu in tool_uses:
                    tname = tu["name"]
                    inp = tu["input"]
                    tid = tu["id"]
                    is_err = False
                    res_content: Any = ""
                    card = "read" if tname in ("ListFiles", "Read", "Grep") else "edit"
                    target_label = Path(str(inp.get("file_path") or inp.get("pattern") or "工作区")).name

                    try:
                        if truncated_turn and tname in ("Write", "Edit") and (
                            not inp.get("file_path")
                            or (tname == "Write" and not inp.get("content"))
                            or (tname == "Edit" and not inp.get("old_string"))
                        ):
                            is_err = True
                            res_content = (
                                "本步输出触发 max_tokens 截断导致工具参数不完整，未写入磁盘。"
                                "请分步单独调用 Write（每次只写一个文件，先 styles.css 再 index.html）。"
                            )
                        elif tname == "ListFiles":
                            res_content = tools.list_files()
                        elif tname == "Read":
                            rel = str(inp.get("file_path") or "")
                            resolved = tools._resolve_rel(rel, allow_context_read=True, write=False)
                            if not resolved.exists() or not resolved.is_file():
                                res_content = f"文件不存在：{rel}"
                            elif resolved.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                                res_content = _encode_image_tool_result(resolved)
                            else:
                                res_content = tools.read_file(rel)
                        elif tname == "Write":
                            rel = str(inp.get("file_path") or "")
                            content = str(inp.get("content") or "")
                            res_content = tools.write_file(rel, content)
                            write_edit_count += 1
                        elif tname == "Edit":
                            rel = str(inp.get("file_path") or "")
                            old_s = str(inp.get("old_string") or "")
                            new_s = str(inp.get("new_string") or "")
                            res_content = tools.edit_file(rel, old_s, new_s)
                            write_edit_count += 1
                        elif tname == "Grep":
                            pat = str(inp.get("pattern") or "")
                            fpath = str(inp.get("file_path") or "").strip()
                            hits: list[str] = []
                            search_files = (
                                [tools._resolve_rel(fpath, allow_context_read=True, write=False)]
                                if fpath
                                else [
                                    p
                                    for p in sorted(tools.root.rglob("*"))
                                    if p.is_file()
                                    and ".context" not in p.relative_to(tools.root).parts
                                    and ".history" not in p.relative_to(tools.root).parts
                                    and p.suffix.lower() in (".html", ".css", ".js", ".json")
                                ]
                            )
                            rx = re.compile(pat, re.IGNORECASE)
                            for sf in search_files:
                                if not sf.is_file():
                                    continue
                                for lno, line in enumerate(sf.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                                    if rx.search(line):
                                        rel_p = sf.relative_to(tools.root).as_posix()
                                        hits.append(f"{rel_p}:{lno}: {line[:180]}")
                                        if len(hits) >= 40:
                                            break
                                if len(hits) >= 40:
                                    break
                            res_content = "\n".join(hits) if hits else "(无匹配结果)"
                        else:
                            is_err = True
                            res_content = f"未知工具：{tname}"
                    except Exception as exc:
                        is_err = True
                        res_content = f"工具执行失败：{sanitize_text(str(exc), 300)}"

                    detail_len = len(str(inp.get("content") or inp.get("new_string") or ""))
                    detail_txt = (
                        f"目标文件：{target_label}（写入约 {detail_len} 字符）"
                        if detail_len
                        else f"目标：{target_label}"
                    )
                    await emit(
                        card,
                        "error" if is_err else "success",
                        f"Agent 执行 {tname}（{target_label}）",
                        detail_txt if not is_err else sanitize_text(str(res_content), 240),
                        int((time.monotonic() - t_start) * 1000),
                    )
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": tid,
                            "content": res_content,
                            **({"is_error": True} if is_err else {}),
                        }
                    )

                    idx_path = ctx.project_dir / "index.html"
                    if (
                        ctx.early_stop
                        and ctx.task_kind != "sfs"
                        and max_write_edits is not None
                        and write_edit_count >= max_write_edits
                        and idx_path.exists()
                        and idx_path.stat().st_size > 200
                    ):
                        early_stop_hit = True

                messages.append({"role": "user", "content": tool_results})
                if early_stop_hit:
                    await emit(
                        "thinking",
                        "success",
                        "检测到多余微调循环，已安全收敛进入验收",
                        "核心文件已落盘，提前进入打包与渲染质量验收。",
                        int((time.monotonic() - t_start) * 1000),
                    )
                    break

        try:
            safe_tail = _sanitize_history_for_resume(messages, max_tail=24)
            session_file.write_text(
                json.dumps(_strip_images_from_history(safe_tail), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

        return session_id
