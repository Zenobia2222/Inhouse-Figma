from __future__ import annotations

import asyncio
import time
from uuid import uuid4

import httpx

from app.harness import UsageStats, resolve_model_profile
from app.llm_gateway import (
    direct_protocol,
    extract_usage,
    failure_category,
    http_failure,
    report_generation,
)
from app.sanitizer import sanitize_text

_SUFFIXES = (
    "/v1/responses",
    "/v1/chat/completions",
    "/v1/messages",
    "/v1/models",
    "/v1",
)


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
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(20.0, connect=8.0), trust_env=False
    ) as client:
        try:
            resp = await client.get(f"{root}/v1/models", headers=_headers(api_key))
        except Exception as exc:
            raise ValueError(
                f"连接网关失败: {sanitize_text(str(exc).replace(api_key, '[REDACTED]'), 200)}"
            ) from exc
    if resp.status_code >= 400:
        raise ValueError(
            f"网关返回 HTTP {resp.status_code}: {sanitize_text(resp.text.replace(api_key, '[REDACTED]'), 200)}"
        )
    data = resp.json()
    items = data.get("data") if isinstance(data, dict) else None
    ids = sorted(
        {str(m.get("id")) for m in (items or []) if isinstance(m, dict) and m.get("id")}
    )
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

    profile = resolve_model_profile(model)
    preferred = direct_protocol(profile, gateway_base_url)
    if protocol in {"anthropic", "openai", "responses"}:
        order = [protocol]
    else:
        order = [preferred, "anthropic" if preferred == "openai" else "openai"]
        if profile.supports_responses and gateway_base_url.rstrip("/").endswith(
            "/v1/responses"
        ):
            order.insert(0, "responses")

    run_id = f"probe-{uuid4().hex}"
    last_msg = ""
    paths = {
        "anthropic": "messages",
        "openai": "chat/completions",
        "responses": "responses",
    }
    prompt = "只回复两个字：连通"
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(45.0, connect=8.0), trust_env=False
    ) as client:
        for proto in order:
            started = time.monotonic()
            usage = UsageStats()
            failure = "none"
            try:
                data = {
                    "model": model,
                    "max_tokens": 256,
                    "messages": [{"role": "user", "content": prompt}],
                }
                if proto == "responses":
                    data = {"model": model, "input": prompt, "max_output_tokens": 256}
                resp = await client.post(
                    f"{root}/v1/{paths[proto]}", headers=_headers(api_key), json=data
                )
                latency = int((time.monotonic() - started) * 1000)
                if resp.status_code >= 400:
                    failure = http_failure(resp.status_code)
                    last_msg = f"[{proto}] HTTP {resp.status_code}: " + sanitize_text(
                        resp.text.replace(api_key, "[REDACTED]"), 180
                    )
                    continue
                text = ""
                try:
                    body = resp.json()
                    usage = extract_usage(body)
                    if proto == "responses":
                        text = body.get("output_text") or "".join(
                            block["text"]
                            for item in body.get("output", [])
                            for block in item.get("content", [])
                            if block.get("type") == "output_text"
                        )
                    elif proto == "anthropic":
                        text = "".join(
                            b.get("text", "") for b in body.get("content", [])
                        )
                    else:
                        text = body["choices"][0]["message"]["content"]
                except (ValueError, KeyError, IndexError, AttributeError, TypeError):
                    pass
                reply = text.strip() if isinstance(text, str) else ""
                return (
                    True,
                    latency,
                    proto,
                    sanitize_text(reply.replace(api_key, "[REDACTED]"), 80)
                    or "已连通（无文本返回）",
                )
            except asyncio.CancelledError:
                failure = "cancelled"
                raise
            except Exception as exc:
                failure = failure_category(exc)
                last_msg = f"[{proto}] 连接失败: " + sanitize_text(
                    str(exc).replace(api_key, "[REDACTED]"), 160
                )
            finally:
                report_generation(
                    run_id, f"probe.{proto}", model, started, usage, failure
                )
    return False, 0, order[-1], last_msg or "未知错误"
