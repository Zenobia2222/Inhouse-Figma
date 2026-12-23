from __future__ import annotations

import re
from app.config import settings


_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # API keys / Bearer tokens
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-]{8,}", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(api[_-]?key|authorization|token|password|secret)\s*[:=]\s*['\"]?[^\s'\",;}]+", re.IGNORECASE), r"\1=[REDACTED]"),
    # Windows & Unix internal absolute paths
    (re.compile(r"[A-Za-z]:\\[^\s\"'<>|]+"), "<workspace-path>"),
    (re.compile(r"/(?:data/work|mnt/nas|tmp/runs|Users|home|var|etc)/[^\s\"'<>|]+"), "<workspace-path>"),
    # Private intranet IPs
    (re.compile(r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"), "<intranet-host>"),
]


def sanitize_text(text: str | None, max_len: int = 4000) -> str:
    if not text:
        return ""
    cleaned = str(text)
    if settings.llm_api_key:
        cleaned = cleaned.replace(settings.llm_api_key, "[REDACTED_API_KEY]")
    if settings.jwt_secret:
        cleaned = cleaned.replace(settings.jwt_secret, "[REDACTED_SECRET]")
    cleaned = cleaned.replace(str(settings.work_path), "<work>")
    cleaned = cleaned.replace(str(settings.nas_path), "<nas>")
    for pattern, repl in _PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len] + "\n... [已截断]"
    return cleaned


def humanize_error(exc_or_msg: Exception | str) -> str:
    if isinstance(exc_or_msg, Exception):
        msg_body = str(exc_or_msg).strip()
        raw = f"{type(exc_or_msg).__name__}: {msg_body}" if msg_body else type(exc_or_msg).__name__
    else:
        raw = str(exc_or_msg).strip() or "UnknownError"
    lower = raw.lower()
    if (
        "concurrency limit" in lower
        or "rate limit" in lower
        or "gateway_concurrency_limit" in lower
        or "too many requests" in lower
        or "429" in lower
    ):
        return "LLM 账号并发数已达上限，请关闭其他占用会话或稍后重试（上一版本已完好保留）。"
    if "readtimeout" in lower or "timeout" in lower or "timed out" in lower or ("180" in lower and "超时" in raw):
        return "内网模型网关响应超时（已触发超时保护），系统已安全终止任务并自动保留上一版本完好，可点击「一键重试」。"
    if "insufficient_quota" in lower or "credit balance" in lower:
        return "内网模型网关配额不足，请联系管理员检查模型余额或切换可用模型（上一版本已完好保留）。"
    if "401" in lower or "unauthorized" in lower or "invalid_api_key" in lower:
        return "内网模型网关鉴权失败，请联系管理员核对服务端密钥配置（上一版本已完好保留）。"
    if "model_not_found" in lower or "no available channel" in lower:
        return "当前配置的模型在内网网关不可用，请在「模型配置」中切换可用模型（上一版本已完好保留）。"
    if "外链" in raw or ("external" in lower and "validation" in lower):
        return sanitize_text(raw, max_len=500)
    if "校验" in raw or ("html" in lower and ("非法" in raw or "为空" in raw)):
        return sanitize_text(raw, max_len=500)
    if "not found" in lower and ("claude" in lower or "dsh" in lower):
        return sanitize_text(raw, max_len=500)
    if "connect" in lower or "network" in lower or "dns" in lower:
        return "无法连接至内网 LLM 网关，请稍后重试或检查网关地址配置（上一版本已完好保留）。"
    return f"生成过程中出现异常：{sanitize_text(raw, max_len=360)}（上一版本已自动保留完好）"
