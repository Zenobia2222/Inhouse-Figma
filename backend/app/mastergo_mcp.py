from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import os
import re
import shutil
import signal
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlparse

from app.config import settings

logger = logging.getLogger(__name__)

_PARAM_SAFE_RE = re.compile(r"^[A-Za-z0-9:._-]{1,64}$")
_FILE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_FILE_PATH_RE = re.compile(r"^/file/([A-Za-z0-9._-]{1,64})/?$")
_RETRY_AFTER_TEXT_RE = re.compile(r"""retry[_-]?after["']?\s*[:=]\s*(\d+(?:\.\d+)?)""", re.IGNORECASE)

FORBIDDEN_MCP_TOOLS = frozenset(
    {
        "mcp__applyDesign",
        "applyDesign",
        "mcp__getD2c",
        "getD2c",
        "mcp__getDsl",
        "getDsl",
    }
)

_IMPORT_SEMAPHORE: Optional[asyncio.Semaphore] = None


def get_mastergo_import_semaphore() -> asyncio.Semaphore:
    global _IMPORT_SEMAPHORE
    if _IMPORT_SEMAPHORE is None:
        _IMPORT_SEMAPHORE = asyncio.Semaphore(max(1, int(settings.mastergo_max_concurrent_imports)))
    return _IMPORT_SEMAPHORE


class MasterGoError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class MasterGoUrlError(MasterGoError):
    pass


class MasterGoMCPError(MasterGoError):
    pass


class MasterGoRenderPermissionError(MasterGoMCPError):
    """Error 10020: account does not have cloud layer render permission (gracefully degradable)."""


class MasterGoRateLimitError(MasterGoMCPError):
    """Error 10001: MasterGo MCP rate-limited (carries retry_after seconds)."""

    def __init__(self, code: str, message: str, retry_after: float = 30.0):
        super().__init__(code, message)
        self.retry_after = float(retry_after)


@dataclass(frozen=True)
class ParsedMasterGoUrl:
    file_id: str
    page_id: Optional[str]
    layer_id: Optional[str]
    source_layer_id: Optional[str]
    resolved_layer_id: Optional[str]


def _validate_param(raw: Optional[str], name: str) -> Optional[str]:
    if raw is None:
        return None
    val = unquote(raw).strip()
    if not val:
        return None
    if not _PARAM_SAFE_RE.match(val):
        raise MasterGoUrlError(
            "MASTERGO_INVALID_PARAM",
            f"MasterGo 链接中的 {name} 参数格式不合法，请重新复制标准设计稿链接。",
        )
    return val


def parse_mastergo_url(url: str) -> ParsedMasterGoUrl:
    """
    Strictly parse and whitelist-validate a MasterGo design URL.
    Accepts:
      - `https://mastergo.com/file/<file_id>` (port 443, no userinfo, no traversal)
      - `mastergo_mcp://<file_id>?page_id=...&layer_id=...` (no userinfo, no port, no traversal)
    `source_layer_id` takes precedence over `layer_id`.
    """
    raw = (url or "").strip()
    if not raw or len(raw) > 2048:
        raise MasterGoUrlError("MASTERGO_INVALID_URL", "请输入有效的 MasterGo 设计稿链接。")

    # Python's urlparse excludes '_' from RFC 3986 scheme_chars, so normalize mastergo_mcp:// temporarily.
    if raw.lower().startswith("mastergo_mcp://"):
        parsed = urlparse("https://" + raw[len("mastergo_mcp://") :])
        scheme = "mastergo_mcp"
    else:
        parsed = urlparse(raw)
        scheme = parsed.scheme.lower()

    if scheme not in ("https", "mastergo_mcp"):
        raise MasterGoUrlError(
            "MASTERGO_INVALID_SCHEME",
            "仅支持 HTTPS 官方链接（https://mastergo.com/file/...）或 mastergo_mcp://<file_id> 协议链接。",
        )
    raw_netloc = parsed.netloc or ""
    if "@" in raw_netloc or parsed.username is not None or parsed.password is not None:
        raise MasterGoUrlError("MASTERGO_INVALID_URL", "链接包含非法用户信息，已拒绝。")

    path = parsed.path or ""
    if ".." in path or "\\" in raw or "%2e%2e" in raw.lower():
        raise MasterGoUrlError("MASTERGO_INVALID_PATH", "链接路径包含非法字符，已拒绝。")

    if scheme == "mastergo_mcp":
        if parsed.port is not None or ":" in raw_netloc:
            raise MasterGoUrlError("MASTERGO_INVALID_PORT", "mastergo_mcp 协议链接不允许指定端口。")
        if path not in ("", "/"):
            raise MasterGoUrlError(
                "MASTERGO_INVALID_PATH",
                "mastergo_mcp 链接格式不正确，仅支持 mastergo_mcp://<file_id>?page_id=...&layer_id=... 格式。",
            )
        if not _FILE_ID_RE.match(raw_netloc) or ".." in raw_netloc:
            raise MasterGoUrlError(
                "MASTERGO_INVALID_HOST",
                "mastergo_mcp 链接中的 file_id 格式不合法，已拒绝。",
            )
        file_id = raw_netloc
    else:
        if (parsed.hostname or "").lower() != "mastergo.com":
            raise MasterGoUrlError(
                "MASTERGO_INVALID_HOST",
                "仅支持 https://mastergo.com 域名的设计稿链接，已拒绝非白名单域名。",
            )
        if parsed.port not in (None, 443):
            raise MasterGoUrlError("MASTERGO_INVALID_PORT", "仅允许标准 443 端口的 MasterGo 官方链接。")
        if path == "/goto" or path.startswith("/goto/"):
            raise MasterGoUrlError(
                "MASTERGO_SHORT_URL",
                "暂不支持 /goto/ 短链接，请在浏览器中打开该链接后复制地址栏完整的 https://mastergo.com/file/... 链接。",
            )
        m = _FILE_PATH_RE.match(path)
        if not m:
            raise MasterGoUrlError(
                "MASTERGO_INVALID_PATH",
                "链接格式不正确，仅支持 https://mastergo.com/file/<file_id>?page_id=...&layer_id=... 格式。",
            )
        file_id = m.group(1)

    qs = parse_qs(parsed.query, keep_blank_values=False)
    page_id = _validate_param(qs.get("page_id", [None])[0], "page_id")
    source_layer_id = _validate_param(qs.get("source_layer_id", [None])[0], "source_layer_id")
    layer_id = _validate_param(qs.get("layer_id", [None])[0], "layer_id")
    resolved_layer_id = source_layer_id or layer_id

    if not page_id and not resolved_layer_id:
        raise MasterGoUrlError(
            "MASTERGO_MISSING_TARGET",
            "链接仅包含文件 ID，缺少 page_id 或 layer_id；请在 MasterGo 中选中目标画板或页面后重新复制链接。",
        )

    return ParsedMasterGoUrl(
        file_id=file_id,
        page_id=page_id,
        layer_id=layer_id,
        source_layer_id=source_layer_id,
        resolved_layer_id=resolved_layer_id,
    )


def _sanitize_stderr(text: str, token: str) -> str:
    cleaned = text[-4096:] if len(text) > 4096 else text
    if token:
        cleaned = cleaned.replace(token, "***")
    return cleaned


def _detect_error_code(raw_text: str) -> Optional[str]:
    low = (raw_text or "").lower()
    if "10020" in low:
        return "10020"
    if "10015" in low:
        return "10015"
    if any(k in low for k in ("401", "invalid token", "unauthorized", "token 无效", "token无效", "token expired")):
        return "MASTERGO_AUTH_ERROR"
    if any(k in low for k in ("403", "forbidden", "no permission", "无权", "permission denied")):
        return "MASTERGO_FORBIDDEN"
    if "not support mcp" in low or "不支持 mcp" in low:
        return "MASTERGO_UNSUPPORTED_ACCOUNT"
    return None


def _parse_retry_after(raw: Any, fallback: float = 30.0, cap: float = 120.0) -> float:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(val) or val <= 0:
        return fallback
    return min(val, cap)


def _extract_mcp_payload(result: dict[str, Any]) -> Any:
    """Extract structured JSON or text from an MCP tools/call result object."""
    if not isinstance(result, dict):
        return result
    is_error = bool(result.get("isError"))
    content = result.get("content")
    texts: list[str] = []
    images: list[dict[str, Any]] = []
    if isinstance(content, list):
        for blk in content:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            if btype == "text":
                texts.append(str(blk.get("text") or ""))
            elif btype == "image":
                images.append(blk)
    combined = "\n".join(texts).strip()
    if is_error:
        parsed_err: Any = None
        if combined:
            try:
                parsed_err = json.loads(combined)
            except json.JSONDecodeError:
                parsed_err = None
        if isinstance(parsed_err, dict):
            err_code = str(parsed_err.get("code") or parsed_err.get("errorCode") or "").strip()
            if err_code == "10001" or parsed_err.get("rateLimited") is True:
                raw_retry = (
                    parsed_err.get("retryAfter")
                    if parsed_err.get("retryAfter") is not None
                    else parsed_err.get("retry_after")
                )
                retry_after = _parse_retry_after(raw_retry, fallback=30.0, cap=120.0)
                raise MasterGoRateLimitError(
                    "10001",
                    f"MasterGo 接口触发限流（10001），请等待约 {int(round(retry_after))} 秒后重试。",
                    retry_after=retry_after,
                )
        low_combined = combined.lower()
        if "10001" in combined or "ratelimited" in low_combined or "rate limit" in low_combined:
            m_ra = _RETRY_AFTER_TEXT_RE.search(combined)
            retry_after = _parse_retry_after(m_ra.group(1) if m_ra else None, fallback=30.0, cap=120.0)
            raise MasterGoRateLimitError(
                "10001",
                f"MasterGo 接口触发限流（10001），请等待约 {int(round(retry_after))} 秒后重试。",
                retry_after=retry_after,
            )
        code = _detect_error_code(combined)
        if code == "10020":
            raise MasterGoRenderPermissionError("10020", "当前 MasterGo 账号未开放云端图层渲染权限（10020）。")
        if code == "10015":
            raise MasterGoMCPError("10015", "MasterGo 服务端繁忙或解析超时（10015），请稍后重试。")
        if code == "MASTERGO_AUTH_ERROR":
            raise MasterGoMCPError("MASTERGO_AUTH_ERROR", "MasterGo 个人访问令牌无效或已过期，请在设置中更新。")
        if code == "MASTERGO_FORBIDDEN":
            raise MasterGoMCPError("MASTERGO_FORBIDDEN", "当前 MasterGo 账号无权读取该设计文件，请检查项目权限。")
        if code == "MASTERGO_UNSUPPORTED_ACCOUNT":
            raise MasterGoMCPError("MASTERGO_UNSUPPORTED_ACCOUNT", "当前 MasterGo 账号未开通设计直连访问能力，请联系管理员或改用上传设计稿。")
        logger.warning("MasterGo tool returned error: %s", combined[:500])
        raise MasterGoMCPError("MASTERGO_TOOL_ERROR", "MasterGo 服务请求失败，请确认链接有效且账号有权限后重试。")

    if images and not combined:
        return {"images": images}

    if combined:
        try:
            parsed = json.loads(combined)
        except json.JSONDecodeError:
            code = _detect_error_code(combined)
            if code == "10020":
                raise MasterGoRenderPermissionError("10020", "当前 MasterGo 账号未开放云端图层渲染权限（10020）。")
            if code == "10015":
                raise MasterGoMCPError("10015", "MasterGo 服务端繁忙或解析超时（10015），请稍后重试。")
            if images:
                return {"text": combined, "_images": images}
            return {"text": combined}

        if isinstance(parsed, dict):
            err_code = str(parsed.get("code") or parsed.get("errorCode") or "").strip()
            top_err = parsed.get("error")
            if not err_code and top_err:
                err_code = _detect_error_code(str(top_err)) or ""
            if err_code == "10020":
                raise MasterGoRenderPermissionError("10020", "当前 MasterGo 账号未开放云端图层渲染权限（10020）。")
            if err_code == "10015":
                raise MasterGoMCPError("10015", "MasterGo 服务端繁忙或解析超时（10015），请稍后重试。")
            if images:
                parsed["_images"] = images
        return parsed

    return result


class MasterGoMCPClient:
    """
    Isolated stdio JSON-RPC client for pinned `@mastergo/magic-mcp@0.2.26`.
    - Launches `/usr/bin/node <entry>` directly (no npx, no --token CLI arg, no shell=True).
    - Minimal isolated env with MG_MCP_TOKEN / API_BASE_URL / MG_OUTPUT_ROOT.
    - Concurrent stdout/stderr readers, 16 MiB stream limit, process-group cleanup.
    """

    STREAM_LIMIT = 16 * 1024 * 1024

    def __init__(self, decrypted_token: str):
        self._token = (decrypted_token or "").strip()
        if not self._token:
            raise MasterGoMCPError("MASTERGO_TOKEN_MISSING", "尚未配置 MasterGo 个人访问令牌，请先前往设置配置。")
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._temp_dir: Optional[Path] = None
        self._stdout_task: Optional[asyncio.Task] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._stderr_buf: bytearray = bytearray()
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._next_id = 1
        self._available_tools: set[str] = set()
        self._closed = False

    async def __aenter__(self) -> "MasterGoMCPClient":
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    def build_isolated_env(self, job_temp_dir: Path) -> dict[str, str]:
        return {
            "PATH": "/usr/bin:/bin",
            "HOME": str(job_temp_dir),
            "LANG": "C.UTF-8",
            "MG_MCP_TOKEN": self._token,
            "API_BASE_URL": "https://mastergo.com",
            "MG_OUTPUT_ROOT": str(job_temp_dir),
        }

    async def start(self) -> None:
        entry = Path(settings.mastergo_mcp_entry)
        node_bin = settings.mastergo_node_bin
        if not Path(node_bin).exists():
            resolved = shutil.which("node")
            if resolved:
                node_bin = resolved
        if not entry.exists():
            raise MasterGoMCPError(
                "MASTERGO_ADAPTER_MISSING",
                "MasterGo 设计直连服务组件尚未就绪，请联系管理员检查部署配置。",
            )

        self._temp_dir = Path(tempfile.mkdtemp(prefix="mg_mcp_job_"))
        env = self.build_isolated_env(self._temp_dir)

        kwargs: dict[str, Any] = {
            "stdin": asyncio.subprocess.PIPE,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.PIPE,
            "env": env,
            "cwd": str(self._temp_dir),
            "limit": self.STREAM_LIMIT,
        }
        if os.name != "nt":
            kwargs["start_new_session"] = True

        self._proc = await asyncio.create_subprocess_exec(
            node_bin,
            str(entry),
            **kwargs,
        )
        self._stdout_task = asyncio.create_task(self._read_stdout(), name="mg-mcp-stdout")
        self._stderr_task = asyncio.create_task(self._read_stderr(), name="mg-mcp-stderr")

        await self._rpc_request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "protoforge", "version": "5.0.0"},
            },
            timeout_s=15.0,
        )
        await self._rpc_notify("notifications/initialized", {})
        try:
            tools_res = await self._rpc_request("tools/list", {}, timeout_s=15.0)
            tools = tools_res.get("tools") if isinstance(tools_res, dict) else []
            if isinstance(tools, list):
                self._available_tools = {str(t.get("name")) for t in tools if isinstance(t, dict) and t.get("name")}
        except Exception:
            self._available_tools = set()

    async def _read_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and "id" in msg:
                    rid = msg.get("id")
                    fut = self._pending.pop(rid, None) if isinstance(rid, int) else None
                    if fut and not fut.done():
                        fut.set_result(msg)
        except asyncio.CancelledError:
            pass
        finally:
            err_tail = _sanitize_stderr(self._stderr_buf.decode("utf-8", errors="replace"), self._token)
            if err_tail:
                logger.warning("MasterGo MCP process exited; stderr tail: %s", err_tail[-500:])
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(
                        MasterGoMCPError(
                            "MASTERGO_PROCESS_EOF",
                            "MasterGo 连接意外中断，请重试；如持续失败请联系管理员。",
                        )
                    )
            self._pending.clear()

    async def _read_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        try:
            while True:
                chunk = await self._proc.stderr.read(4096)
                if not chunk:
                    break
                self._stderr_buf.extend(chunk)
                if len(self._stderr_buf) > 8192:
                    del self._stderr_buf[: len(self._stderr_buf) - 4096]
        except asyncio.CancelledError:
            pass

    async def _rpc_notify(self, method: str, params: dict[str, Any]) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        payload = json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, ensure_ascii=False) + "\n"
        self._proc.stdin.write(payload.encode("utf-8"))
        await self._proc.stdin.drain()

    async def _rpc_request(self, method: str, params: dict[str, Any], timeout_s: float = 120.0) -> Any:
        assert self._proc is not None and self._proc.stdin is not None
        rid = self._next_id
        self._next_id += 1
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[rid] = fut

        payload = json.dumps(
            {"jsonrpc": "2.0", "id": rid, "method": method, "params": params},
            ensure_ascii=False,
        ) + "\n"
        self._proc.stdin.write(payload.encode("utf-8"))
        await self._proc.stdin.drain()

        try:
            msg = await asyncio.wait_for(fut, timeout=timeout_s)
        except asyncio.TimeoutError as exc:
            self._pending.pop(rid, None)
            logger.warning("MasterGo RPC timeout on %s (>%ss)", method, int(timeout_s))
            raise MasterGoMCPError("MASTERGO_TIMEOUT", f"MasterGo 服务响应超时（>{int(timeout_s)}s），请稍后重试。") from exc

        if "error" in msg and msg["error"]:
            err = msg["error"]
            emsg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            logger.warning("MasterGo RPC error on %s: %s", method, emsg[:400])
            code = _detect_error_code(emsg)
            if code == "10020":
                raise MasterGoRenderPermissionError("10020", "当前 MasterGo 账号未开放云端图层渲染权限（10020）。")
            if code == "10015":
                raise MasterGoMCPError("10015", "MasterGo 服务端繁忙或解析超时（10015），请稍后重试。")
            if code == "MASTERGO_AUTH_ERROR":
                raise MasterGoMCPError(code, "MasterGo 个人访问令牌无效或已过期，请在设置中更新。")
            if code == "MASTERGO_FORBIDDEN":
                raise MasterGoMCPError(code, "当前 MasterGo 账号无权读取该设计文件，请检查项目权限。")
            if code == "MASTERGO_UNSUPPORTED_ACCOUNT":
                raise MasterGoMCPError(code, "当前 MasterGo 账号未开通设计直连访问能力，请联系管理员或改用上传设计稿。")
            raise MasterGoMCPError("MASTERGO_RPC_ERROR", "MasterGo 服务调用失败，请确认链接有效并稍后重试。")
        return msg.get("result")

    def _resolve_tool_name(self, *candidates: str) -> str:
        for cand in candidates:
            if cand in FORBIDDEN_MCP_TOOLS:
                raise MasterGoMCPError("MASTERGO_FORBIDDEN_TOOL", f"安全策略禁止调用工具：{cand}")
        if self._available_tools:
            for cand in candidates:
                if cand in self._available_tools:
                    return cand
        return candidates[0]

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        timeout_s: float = 120.0,
        retry_10015: bool = True,
    ) -> Any:
        if tool_name in FORBIDDEN_MCP_TOOLS:
            raise MasterGoMCPError("MASTERGO_FORBIDDEN_TOOL", f"安全策略禁止调用工具：{tool_name}")
        backoff_delays = (2.0, 5.0) if retry_10015 else ()
        attempt = 0
        rl_attempt = 0
        max_rl_retries = 2
        while True:
            try:
                res = await self._rpc_request(
                    "tools/call",
                    {"name": tool_name, "arguments": arguments},
                    timeout_s=timeout_s,
                )
                return _extract_mcp_payload(res)
            except MasterGoRateLimitError as exc:
                if rl_attempt < max_rl_retries:
                    delay = min((exc.retry_after + 1.0) * (2 ** rl_attempt), 120.0)
                    rl_attempt += 1
                    logger.warning(
                        "MasterGo MCP 10001 rate limit on %s, retrying in %.1fs (%d/%d)",
                        tool_name,
                        delay,
                        rl_attempt,
                        max_rl_retries,
                    )
                    await asyncio.sleep(delay)
                    continue
                raise MasterGoRateLimitError(
                    "10001",
                    "MasterGo 接口持续触发限流（10001），已自动重试 2 次仍未恢复，请稍后再试。",
                    retry_after=exc.retry_after,
                ) from exc
            except MasterGoMCPError as exc:
                if exc.code == "10015" and attempt < len(backoff_delays):
                    delay = backoff_delays[attempt]
                    attempt += 1
                    logger.warning("MasterGo MCP 10015 on %s, retrying in %.1fs (%d/2)", tool_name, delay, attempt)
                    await asyncio.sleep(delay)
                    continue
                raise

    async def list_page_layers(self, file_id: str, page_id: str) -> list[dict[str, Any]]:
        tool = self._resolve_tool_name("mcp__getMeta", "getMeta", "mcp__getPageLayers", "getPageLayers")
        payload = await self.call_tool(tool, {"fileId": file_id, "layerId": page_id}, timeout_s=60.0)
        layers: list[dict[str, Any]] = []
        raw_nodes: list[Any] = []
        if isinstance(payload, dict):
            if isinstance(payload.get("children"), list):
                raw_nodes = payload["children"]
            elif isinstance(payload.get("layers"), list):
                raw_nodes = payload["layers"]
            elif isinstance(payload.get("nodes"), list):
                raw_nodes = payload["nodes"]
            elif isinstance(payload.get("dsl"), dict) and isinstance(payload["dsl"].get("children"), list):
                raw_nodes = payload["dsl"]["children"]
        elif isinstance(payload, list):
            raw_nodes = payload

        for node in raw_nodes:
            if not isinstance(node, dict):
                continue
            nid = str(node.get("id") or node.get("layerId") or "").strip()
            if not nid:
                continue
            ntype = str(node.get("type") or "FRAME").upper()
            bbox = node.get("absoluteBoundingBox") or node.get("bbox") or {}
            w = int(round(float(node.get("width") or (bbox.get("width") if isinstance(bbox, dict) else 0) or 0)))
            h = int(round(float(node.get("height") or (bbox.get("height") if isinstance(bbox, dict) else 0) or 0)))
            if isinstance(bbox, list) and len(bbox) >= 4:
                w = w or int(round(float(bbox[2])))
                h = h or int(round(float(bbox[3])))
            layers.append(
                {
                    "id": nid,
                    "name": str(node.get("name") or nid)[:120],
                    "type": ntype,
                    "width": w,
                    "height": h,
                }
            )
        return layers

    async def get_design_sections_toc(self, file_id: str, layer_id: str) -> dict[str, Any]:
        tool = self._resolve_tool_name("mcp__getDesignSections", "getDesignSections")
        res = await self.call_tool(tool, {"fileId": file_id, "layerId": layer_id}, timeout_s=120.0)
        if not isinstance(res, dict):
            raise MasterGoMCPError("MASTERGO_INVALID_SECTIONS", "MasterGo 返回的设计分区目录格式异常。")
        return res

    async def get_design_section(self, file_id: str, layer_id: str, section_index: int) -> dict[str, Any]:
        tool = self._resolve_tool_name("mcp__getDesignSections", "getDesignSections")
        res = await self.call_tool(
            tool,
            {"fileId": file_id, "layerId": layer_id, "sectionIndex": section_index},
            timeout_s=120.0,
        )
        if not isinstance(res, dict):
            raise MasterGoMCPError("MASTERGO_INVALID_SECTION", f"MasterGo 分区 #{section_index} 返回格式异常。")
        return res

    async def extract_all_svgs(self, file_id: str, layer_id: str) -> list[dict[str, Any]]:
        tool = self._resolve_tool_name("mcp__extractSvg", "extractSvg")
        collected: list[dict[str, Any]] = []
        cursor: Optional[Any] = None
        page_num = 0
        while page_num < 30:
            args: dict[str, Any] = {"fileId": file_id, "layerId": layer_id}
            if cursor is not None:
                args["cursor"] = cursor
            elif page_num > 0:
                args["page"] = page_num + 1
            res = await self.call_tool(tool, args, timeout_s=120.0)
            items: list[Any] = []
            has_more = False
            next_cursor = None
            if isinstance(res, dict):
                for key in ("svgs", "items", "data", "results"):
                    if isinstance(res.get(key), list):
                        items = res[key]
                        break
                has_more = bool(res.get("hasMore") or res.get("has_more"))
                next_cursor = res.get("nextCursor") or res.get("cursor")
            elif isinstance(res, list):
                items = res
            for it in items:
                if isinstance(it, dict):
                    collected.append(it)
            if not has_more:
                break
            cursor = next_cursor
            page_num += 1
        return collected

    async def try_render_layer_png(self, file_id: str, layer_id: str) -> tuple[Optional[bytes], bool, str]:
        """
        Best-effort optional reference screenshot via `mcp__renderLayers(imageFormat="PNG", scale=1)`.
        Gracefully degrades on 10020 or any non-fatal error.
        Returns (png_bytes_or_none, degraded, reason).
        """
        tool = self._resolve_tool_name("mcp__renderLayers", "renderLayers")
        try:
            res = await self.call_tool(
                tool,
                {"fileId": file_id, "layerId": layer_id, "imageFormat": "PNG", "scale": 1},
                timeout_s=90.0,
                retry_10015=False,
            )
            if isinstance(res, dict):
                imgs = res.get("_images") or res.get("images")
                if isinstance(imgs, list) and imgs:
                    b64 = imgs[0].get("data")
                    if isinstance(b64, str) and b64:
                        return base64.b64decode(b64), False, ""
                for key in ("pngBase64", "base64", "data"):
                    val = res.get(key)
                    if isinstance(val, str) and len(val) > 64:
                        if val.startswith("data:image/"):
                            val = val.split(",", 1)[-1]
                        return base64.b64decode(val), False, ""
                file_path = res.get("filePath") or res.get("path")
                if isinstance(file_path, str) and file_path:
                    p = Path(file_path)
                    if self._temp_dir and p.exists():
                        p_res = p.resolve()
                        p_res.relative_to(self._temp_dir.resolve())
                        return p_res.read_bytes(), False, ""
            return None, True, "云端参考图未返回有效图片，已跳过参考图并继续使用结构化设计事实编译。"
        except MasterGoRenderPermissionError as exc:
            return None, True, f"{exc.message} 已使用纯结构化设计事实编译。"
        except MasterGoRateLimitError as exc:
            logger.info("MasterGo optional renderLayers rate limited: %s", exc)
            return None, True, "云端参考图渲染触发限流，已跳过参考图并继续使用结构化设计事实编译。"
        except MasterGoMCPError as exc:
            logger.info("MasterGo optional renderLayers degraded (%s): %s", exc.code, exc)
            if exc.code == "MASTERGO_TIMEOUT":
                return None, True, "云端参考图渲染超时，已跳过参考图并继续使用结构化设计事实编译。"
            return None, True, "云端参考图渲染暂时不可用，已使用纯结构化设计事实编译。"
        except Exception as exc:
            logger.info("MasterGo optional renderLayers degraded: %s", exc)
            return None, True, "云端参考图渲染暂时不可用，已使用纯结构化设计事实编译。"

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        if proc is not None:
            try:
                if proc.stdin and not proc.stdin.is_closing():
                    proc.stdin.close()
            except Exception:
                pass

            if proc.returncode is None:
                try:
                    await asyncio.wait_for(proc.wait(), timeout=3.0)
                except asyncio.TimeoutError:
                    self._signal_process_group(proc, signal.SIGTERM)
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=3.0)
                    except asyncio.TimeoutError:
                        self._signal_process_group(proc, getattr(signal, "SIGKILL", signal.SIGTERM))
                        try:
                            await asyncio.wait_for(proc.wait(), timeout=2.0)
                        except asyncio.TimeoutError:
                            pass

        for task in (self._stdout_task, self._stderr_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass

        if self._temp_dir and self._temp_dir.exists():
            shutil.rmtree(self._temp_dir, ignore_errors=True)

    @staticmethod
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
