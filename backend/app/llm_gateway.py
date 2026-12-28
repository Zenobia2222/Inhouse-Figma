"""Shared lightweight Anthropic Messages and OpenAI Chat Completions transport."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

import httpx

from app.config import settings
from app.harness import ModelProfile, UsageStats, telemetry
from app.sanitizer import sanitize_text


def is_openai_chat(protocol: str) -> bool:
    """Identify the chat protocol, excluding the separate Responses API."""
    return protocol == "openai"


def gateway_error(response: httpx.Response, limit: int = 300) -> str:
    """Bound and redact the gateway diagnostic before displaying it."""
    return sanitize_text(response.text, limit)


def normalize_messages_endpoint(
    gateway_base_url: str, protocol: str = "anthropic"
) -> str:
    """Accept a server root, version root, or either complete endpoint."""
    cleaned = (gateway_base_url or "").strip().rstrip("/")
    if not cleaned:
        raise ValueError("尚未配置模型网关地址")
    for suffix in (
        "/v1/chat/completions",
        "/v1/messages",
        "/v1/responses",
        "/v1/models",
        "/v1",
    ):
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)]
            break
    return cleaned + (
        "/v1/chat/completions" if is_openai_chat(protocol) else "/v1/messages"
    )


def extract_chat_completion_text(
    payload: dict[str, Any], *, strict: bool = False
) -> str:
    """Read string or block chat content with a Messages fallback."""
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        msg = choices[0].get("message") if isinstance(choices[0], dict) else None
        if isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                texts = [
                    str(b.get("text", ""))
                    for b in content
                    if isinstance(b, dict) and b.get("type") == "text"
                ]
                if texts:
                    return "\n".join(texts)
    if strict:
        raise ValueError("模型未返回对话内容")
    return extract_anthropic_text(payload)


def strip_json_fences(raw_text: str) -> str:
    """Remove Markdown fences or prose around a JSON object."""
    txt = (raw_text or "").strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    start = txt.find("{")
    end = txt.rfind("}")
    if start != -1 and end > start:
        return txt[start : end + 1]
    return txt


def extract_anthropic_text(payload: dict[str, Any]) -> str:
    """Read text blocks, legacy completions or a raw JSON payload."""
    blocks = payload.get("content")
    if isinstance(blocks, list):
        texts = [
            str(b.get("text", ""))
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        return "\n".join(texts)
    if isinstance(payload.get("completion"), str):
        return payload["completion"]
    return json.dumps(payload, ensure_ascii=False)


async def post_gateway_messages(
    endpoint: str, headers: dict[str, str], body: dict[str, Any]
) -> httpx.Response:
    """Send one request using the configured vision timeout."""
    timeout_s = max(30.0, float(settings.deconstruct_timeout_seconds))
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(timeout_s, connect=10.0)
    ) as client:
        return await client.post(endpoint, headers=headers, json=body)


def direct_protocol(profile: ModelProfile, gateway: str, protocol: str = "auto") -> str:
    """Prefer caller choice, then an explicit endpoint, profile or model family."""
    if protocol.startswith("anthropic"):
        return "anthropic"
    if protocol.startswith("openai"):
        return "openai"
    endpoint = gateway.strip().rstrip("/")
    if endpoint.endswith("/v1/messages"):
        return "anthropic"
    if endpoint.endswith(("/v1/chat/completions", "/v1/responses")):
        return "openai"
    if profile.direct_protocol:
        return profile.direct_protocol
    families = (
        "gpt-",
        "o1",
        "o3",
        "o4",
        "glm-",
        "qwen",
        "gemini",
        "doubao",
        "kimi",
        "deepseek",
        "minimax",
    )
    return "openai" if profile.model_id.lower().startswith(families) else "anthropic"


def extract_usage(payload: dict) -> UsageStats:
    """Keep only measured token counts, never arbitrary provider metadata."""
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return UsageStats()

    def count(*values):
        return next((v for v in values if type(v) is int and 0 <= v < 2**63), None)

    def detail(key, field):
        data = usage.get(key)
        return data.get(field) if isinstance(data, dict) else None

    return UsageStats(
        input_tokens=count(usage.get("input_tokens"), usage.get("prompt_tokens")),
        output_tokens=count(usage.get("output_tokens"), usage.get("completion_tokens")),
        cached_input_tokens=count(
            usage.get("cache_read_input_tokens"),
            detail("prompt_tokens_details", "cached_tokens"),
            detail("input_tokens_details", "cached_tokens"),
        ),
        reasoning_output_tokens=count(
            detail("completion_tokens_details", "reasoning_tokens"),
            detail("output_tokens_details", "reasoning_tokens"),
        ),
    )


def http_failure(status: int) -> str:
    """Map gateway statuses to safe, stable categories."""
    return {401: "auth", 403: "auth", 429: "rate_limit"}.get(status, "http_error")


def failure_category(exc: BaseException) -> str:
    """Classify failures without exporting the exception, response or URL."""
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(exc, httpx.HTTPStatusError):
        return http_failure(exc.response.status_code)
    if isinstance(exc, httpx.RequestError):
        return "network"
    return "invalid_response"


def report_generation(
    run_id: str | None,
    name: str,
    model: str,
    started: float,
    usage: UsageStats,
    failure: str,
) -> None:
    """Enqueue a bounded summary only when a trace context exists."""
    if run_id:
        with suppress(Exception):
            telemetry.record_generation(
                run_id,
                name=name,
                model=sanitize_text(model, 120),
                usage=usage,
                duration_ms=int((time.monotonic() - started) * 1000),
                ok=failure == "none",
                failure_category=failure,
            )


async def request_completion[T](
    *,
    gateway: str,
    key: str,
    profile: ModelProfile,
    prompt: str,
    max_tokens: int,
    timeout: float,
    run_id: str | None,
    name: str,
    parse: Callable[[str], T],
    system: str = "",
    protocol: str = "auto",
    images: list[str] | None = None,
    disable_thinking: bool = False,
) -> T:
    """Send a single direct request and include output validation in its outcome."""
    wire = direct_protocol(profile, gateway, protocol)
    chat = is_openai_chat(wire)
    endpoint = normalize_messages_endpoint(gateway, wire)
    headers = {"Authorization": f"Bearer {key}"}
    messages = []
    body = {"model": profile.model_id, "max_tokens": max_tokens, "messages": messages}
    if not chat:
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    if system:
        if chat:
            messages.append({"role": "system", "content": system})
        else:
            body["system"] = system
    content = prompt
    if images is not None:
        content = [
            {
                "type": "image_url",
                "image_url": {"url": "data:image/jpeg;base64," + image},
            }
            if chat
            else {
                "type": "image",
                "source": {"type": "base64", "media_type": "image/jpeg", "data": image},
            }
            for image in images
        ]
        content.append({"type": "text", "text": prompt})
    messages.append({"role": "user", "content": content})
    if disable_thinking:
        body["thinking"] = {"type": "disabled"}
    started = time.monotonic()
    usage = UsageStats()
    failure = "none"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=5), trust_env=False
        ) as client:
            response = await asyncio.wait_for(
                client.post(endpoint, headers=headers, json=body), timeout
            )
        response.raise_for_status()
        payload = response.json()
        usage = extract_usage(payload)
        if chat:
            text = extract_chat_completion_text(payload, strict=True)
        else:
            text = "".join(
                b["text"]
                for b in payload.get("content", [])
                if b.get("type", "text") == "text"
            )
        if not text.strip():
            raise ValueError("模型未返回文本")
        return parse(text.strip())
    except (Exception, asyncio.CancelledError) as exc:
        failure = failure_category(exc)
        raise
    finally:
        report_generation(run_id, name, profile.model_id, started, usage, failure)
