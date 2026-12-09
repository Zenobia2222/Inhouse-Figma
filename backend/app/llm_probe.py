from __future__ import annotations

import time
from typing import Optional

import httpx

from app.sanitizer import sanitize_text

_SUFFIXES = ("/v1/chat/completions", "/v1/messages", "/v1/models", "/v1")


def gateway_root(gateway_base_url: str) -> str:
    cleaned = (gateway_base_url or "").strip().rstrip("/")
    for suf in _SUFFIXES:
        if cleaned.endswith(suf):
            return cleaned[: -len(suf)]
    return cleaned


def _headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }


async def list_gateway_models(gateway_base_url: str, api_key: str) -> list[str]:
    root = gateway_root(gateway_base_url)
    if not root:
        raise ValueError("尚未配置网关地址")
    if not api_key:
        raise ValueError("尚未配置 API Key")
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=8.0), trust_env=False) as client:
        try:
            resp = await client.get(f"{root}/v1/models", headers=_headers(api_key))
        except Exception as exc:
            raise ValueError(f"连接网关失败: {sanitize_text(str(exc), 200)}")
    if resp.status_code >= 400:
        raise ValueError(f"网关返回 HTTP {resp.status_code}: {sanitize_text(resp.text, 200)}")
    data = resp.json()
    items = data.get("data") if isinstance(data, dict) else None
    ids = sorted({str(m.get("id")) for m in (items or []) if isinstance(m, dict) and m.get("id")})
    if not ids:
        raise ValueError("网关未返回任何可用模型")
    return ids


async def ping_model(
    gateway_base_url: str,
    api_key: str,
    model: str,
    protocol: str = "auto",
) -> tuple[bool, int, str, str]:
    """Send a tiny text request. Returns (ok, latency_ms, protocol_used, message_or_reply)."""
    root = gateway_root(gateway_base_url)
    if not root or not api_key or not model:
        return False, 0, "-", "网关地址 / API Key / 模型名不能为空"

    prefer_openai = model.lower().startswith(
        ("gpt-", "o1", "o3", "o4", "glm-", "qwen", "gemini", "doubao", "kimi", "deepseek", "minimax")
    )
    if protocol == "anthropic":
        order = ["anthropic"]
    elif protocol == "openai":
        order = ["openai"]
    else:
        order = ["openai", "anthropic"] if prefer_openai else ["anthropic", "openai"]

    last_msg = ""
    async with httpx.AsyncClient(timeout=httpx.Timeout(45.0, connect=8.0), trust_env=False) as client:
        for proto in order:
            t0 = time.monotonic()
            try:
                if proto == "anthropic":
                    resp = await client.post(
                        f"{root}/v1/messages",
                        headers=_headers(api_key),
                        json={
                            "model": model,
                            "max_tokens": 256,
                            "messages": [{"role": "user", "content": "只回复两个字：连通"}],
                        },
                    )
                else:
                    resp = await client.post(
                        f"{root}/v1/chat/completions",
                        headers=_headers(api_key),
                        json={
                            "model": model,
                            "max_tokens": 256,
                            "messages": [{"role": "user", "content": "只回复两个字：连通"}],
                        },
                    )
            except Exception as exc:
                last_msg = f"[{proto}] 连接失败: {sanitize_text(str(exc), 160)}"
                continue
            latency = int((time.monotonic() - t0) * 1000)
            if resp.status_code < 400:
                text = ""
                try:
                    body = resp.json()
                    if proto == "anthropic":
                        blocks = body.get("content") or []
                        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict))
                    else:
                        text = (body.get("choices") or [{}])[0].get("message", {}).get("content", "") or ""
                except Exception:
                    pass
                return True, latency, proto, (text.strip()[:80] or "已连通（无文本返回）")
            last_msg = f"[{proto}] HTTP {resp.status_code}: {sanitize_text(resp.text, 180)}"
    return False, 0, order[-1], last_msg or "未知错误"
