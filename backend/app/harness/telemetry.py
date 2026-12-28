"""Bounded, best-effort Langfuse reporting for harness runs."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
import time
from collections.abc import Callable, Iterable
from contextlib import suppress
from itertools import islice
from typing import Any

from app.config import Settings, settings
from app.harness.codex_adapter import UsageStats

_LOG = logging.getLogger(__name__)
_REDACTED = "[REDACTED]"
_PRIVATE = re.compile(
    r"apikey|secret|password|authorization|cookie|token|html|screenshot|base64|"
    r"imagebytes|prompt|sourcecode|rawsource|credential|privatekey|^(?:source|code|image|markup)$"
)
_CONTENT = re.compile(
    r"<(?:!doctype|/?[a-z][\w:-]*\b[^>]*>)|data:image/|;base64,|"
    r"\b(?:bearer\s+|sk-|pk-lf-|(?:cookie|authorization|api[_-]?key|password|token)\s*[:=])|"
    r"(?:iVBORw0KGgo|/9j/|R0lGOD|UklGR)",
    re.I,
)
_URL = re.compile(r"https?://[^\s\"'<>]+", re.I)
_BASE64_CANDIDATE = re.compile(r"[A-Za-z0-9+/]{64,}={0,2}")
_SHA256 = re.compile(r"[a-f0-9]{64}")
_PATH_SEGMENT = re.compile(r"[a-zA-Z0-9_.-]+")


def _looks_like_path(token: str) -> bool:
    if "/" not in token or "+" in token or token.endswith("="):
        return False
    parts = [part for part in token.split("/") if part]
    if len(parts) < 2:
        return False
    if not (token.startswith("/") or "." in parts[-1]):
        return False
    return all(
        _PATH_SEGMENT.fullmatch(part)
        and not (
            len(part) >= 16
            and any(c.isupper() for c in part)
            and any(c.islower() for c in part)
            and any(c.isdigit() for c in part)
        )
        for part in parts
    )


def _contains_raw_base64(sample: str) -> bool:
    # Strip URLs before scanning for raw base64 so long query strings aren't false positives;
    # secrets inside URLs (token=/api_key=/sk-/bearer) are already caught by _CONTENT.
    scrubbed = _URL.sub(" ", sample)
    for match in _BASE64_CANDIDATE.finditer(scrubbed):
        token = match.group(0)
        if _SHA256.fullmatch(token) or _looks_like_path(token):
            continue
        if token.endswith("=") or len(token) % 4 == 0 or len(token) >= 100:
            return True
    return False
_USAGE_KEYS = {
    "input_tokens",
    "cached_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
}


def trace_id_for_run(run_id: str) -> str:
    """Return a stable, nonzero 128-bit OpenTelemetry trace ID."""
    digest = hashlib.sha256(run_id.encode()).hexdigest()[:32]
    return digest if int(digest, 16) else "0" * 31 + "1"


def sanitize_telemetry_payload(
    payload: object, *, extra_secrets: Iterable[str] = ()
) -> Any:
    """Copy a bounded JSON subset without stringifying unknown objects."""
    secrets = tuple(s for s in extra_secrets if s)
    remaining = 128

    def clean(value: object, depth: int = 0) -> Any:
        nonlocal remaining
        remaining -= 1
        if depth > 6 or remaining < 0:
            return _REDACTED
        if isinstance(value, str):
            text = str.__str__(value)
            sample = text[:2048].strip()
            if _CONTENT.search(sample) or _contains_raw_base64(sample):
                return _REDACTED
            for secret in secrets:
                if text.find(secret, 0, 2048 + len(secret)) >= 0:
                    return _REDACTED
            return text[:2048]
        if value is None or type(value) is bool:
            return value
        if type(value) is int and value.bit_length() <= 64:
            return value
        if type(value) is float and math.isfinite(value):
            return value
        if isinstance(value, dict):
            result = {}
            for key, item in islice(value.items(), 64):
                if remaining <= 0:
                    break
                if (
                    type(key) is not str
                    or len(key) > 128
                    or clean(key, depth) == _REDACTED
                ):
                    continue
                normalized = re.sub("[^a-z0-9]", "", key.lower())
                if _PRIVATE.search(normalized) and not (
                    key in _USAGE_KEYS and type(item) is int
                ):
                    result[key] = _REDACTED
                else:
                    result[key] = clean(item, depth + 1)
            return result
        if isinstance(value, (list, tuple)):
            return [clean(item, depth + 1) for item in value[:64] if remaining > 0]
        return _REDACTED

    return clean(payload)


def _client(**kwargs: Any) -> Any:
    from langfuse import Langfuse

    return Langfuse(**kwargs)


class HarnessTelemetry:
    """Own one event-loop queue and a single sequential SDK consumer."""

    def __init__(
        self,
        config: Settings = settings,
        *,
        client_factory: Callable[..., Any] = _client,
    ):
        self._config = config
        self._factory = client_factory
        self._queue: asyncio.Queue | None = None
        self._worker: asyncio.Task | None = None
        self._client = None
        self._secrets: tuple[str, ...] = ()
        self._dropped = self._errors = 0
        self._warnings: dict[str, float] = {}

    @property
    def enabled(self) -> bool:
        cfg = self._config
        return cfg.langfuse_enabled and all(
            s.strip()
            for s in (
                cfg.langfuse_host,
                cfg.langfuse_public_key,
                cfg.langfuse_secret_key,
            )
        )

    @property
    def active(self) -> bool:
        return self._queue is not None

    @property
    def queued_count(self) -> int:
        return self._queue.qsize() if self._queue is not None else 0

    @property
    def dropped_count(self) -> int:
        return self._dropped

    @property
    def error_count(self) -> int:
        return self._errors

    def _warn(self, reason: str) -> None:
        now = time.monotonic()
        if now >= self._warnings.get(reason, 0):
            self._warnings[reason] = now + 60
            _LOG.warning("Harness telemetry: %s", reason)

    def _error(self, reason: str) -> None:
        self._errors += 1
        self._warn(reason)

    def startup(self) -> None:
        """Start once inside the application event loop when fully configured."""
        if self.active or not self.enabled:
            return
        cfg = self._config
        try:
            loop = asyncio.get_running_loop()
            client = self._factory(
                host=cfg.langfuse_host.strip(),
                public_key=cfg.langfuse_public_key.strip(),
                secret_key=cfg.langfuse_secret_key.strip(),
            )
            self._secrets = (
                cfg.langfuse_secret_key.strip(),
                cfg.langfuse_public_key.strip(),
                cfg.llm_api_key,
                cfg.deconstruct_api_key,
                cfg.jwt_secret,
                cfg.key_encryption_secret,
                cfg.auth_ldap_bind_password,
            )
            queue = asyncio.Queue(maxsize=cfg.langfuse_queue_maxsize)
            self._worker = loop.create_task(self._consume(queue, client))
            self._client = client
            self._queue = queue
        except Exception:
            self._error("startup failed")

    async def shutdown(self) -> None:
        """Stop admission and reserve part of the drain deadline for SDK shutdown."""
        queue, worker, client = self._queue, self._worker, self._client
        if queue is None or worker is None:
            return
        self._queue = self._worker = self._client = None
        timeout = self._config.langfuse_flush_timeout_seconds
        deadline = asyncio.get_running_loop().time() + timeout
        try:
            async with asyncio.timeout(timeout * 0.8):
                await queue.join()
        except TimeoutError:
            self._dropped += queue.qsize()
            self._error("drain timed out")
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
        try:
            async with asyncio.timeout_at(deadline):
                # Langfuse v3 shutdown includes flush().
                await asyncio.to_thread(client.shutdown)
        except Exception:
            self._error("shutdown failed or timed out")

    def _enqueue(
        self, kind: str, run_id: str, name: str, metadata=None, **fields: Any
    ) -> None:
        if self._queue is None:
            return
        try:
            if self._queue.full():
                raise asyncio.QueueFull
            event = sanitize_telemetry_payload(
                {"run_id": run_id, "name": name, **fields, "metadata": metadata or {}},
                extra_secrets=self._secrets,
            )
            self._queue.put_nowait((kind, event))
        except asyncio.QueueFull:
            self._dropped += 1
            self._warn("queue full")
        except Exception:
            self._error("invalid event")

    def record_trace(
        self,
        run_id: str,
        *,
        name: str,
        task_kind="",
        user_ldap="",
        project_id="",
        page_id="",
        ok=None,
        duration_ms=None,
        metadata=None,
        tags=None,
    ) -> None:
        """Record a run summary."""
        self._enqueue(
            "trace",
            run_id,
            name,
            metadata,
            task_kind=task_kind,
            user_id=user_ldap,
            project_id=project_id,
            page_id=page_id,
            ok=ok,
            duration_ms=duration_ms,
            tags=tags,
        )

    def record_generation(
        self,
        run_id: str,
        *,
        name: str,
        model="",
        usage: UsageStats | None = None,
        duration_ms=None,
        ok=True,
        failure_category="",
        observation_id=None,
        parent_observation_id=None,
        metadata=None,
    ) -> None:
        """Report measured usage only, preserving explicit zero counts."""
        if not self.active:
            return
        details = {}
        if isinstance(usage, UsageStats):
            for key in _USAGE_KEYS:
                count = getattr(usage, key, None)
                if type(count) is int and 0 <= count < 2**63:
                    details[key.removesuffix("_tokens")] = count
        self._enqueue(
            "generation",
            run_id,
            name,
            metadata,
            model=model,
            usage_details=details,
            duration_ms=duration_ms,
            ok=ok,
            failure_category=failure_category,
            observation_id=observation_id,
            parent_observation_id=parent_observation_id,
        )

    def record_score(
        self,
        run_id: str,
        *,
        name: str,
        value: float | int | bool | None,
        observation_id=None,
        comment="",
        data_type=None,
    ) -> None:
        """Skip unavailable scores and distinguish booleans from numeric scores."""
        if (
            value is None
            or not self.active
            or (type(value) is float and not math.isfinite(value))
        ):
            return
        if isinstance(value, bool):
            value, data_type = int(value), data_type or "BOOLEAN"
        self._enqueue(
            "score",
            run_id,
            name,
            value=value,
            observation_id=observation_id,
            comment=comment,
            data_type=data_type,
        )

    async def _consume(self, queue: asyncio.Queue, client: Any) -> None:
        aliases: dict[tuple[str, str], str] = {}
        while True:
            kind, event = await queue.get()
            try:
                await asyncio.to_thread(self._send, client, aliases, kind, event)
            except Exception:
                self._error("SDK delivery failed")
            finally:
                queue.task_done()

    def _send(self, client: Any, aliases: dict, kind: str, event: dict) -> None:
        run_id = event.pop("run_id")
        trace_id = trace_id_for_run(run_id)
        name = event.pop("name")
        metadata = event.pop("metadata", {})
        metadata["run_id"] = run_id
        obs_id = event.pop("observation_id", None)
        if kind == "score":
            client.create_score(
                trace_id=trace_id,
                name=name,
                metadata=metadata,
                observation_id=aliases.get((trace_id, obs_id), obs_id),
                **event,
            )
            return

        context = {"trace_id": trace_id}
        parent = event.pop("parent_observation_id", None)
        if parent:
            context["parent_span_id"] = aliases.get((trace_id, parent), parent)
        user_id, tags = event.pop("user_id", None), event.pop("tags", None)
        options = {}
        if kind == "generation":
            options["model"] = event.pop("model") or None
            if usage := event.pop("usage_details"):
                options["usage_details"] = usage
                metadata["usage_details"] = usage
            if obs_id:
                metadata["observation_id"] = obs_id
        metadata.update({k: v for k, v in event.items() if v is not None and v != ""})
        span = client.start_observation(
            name=name,
            as_type="span" if kind == "trace" else "generation",
            trace_context=context,
            metadata=metadata,
            level="ERROR" if event.get("ok") is False else "DEFAULT",
            **options,
        )
        try:
            if kind == "trace":
                span.update_trace(
                    name=name, user_id=user_id or None, tags=tags, metadata=metadata
                )
            elif obs_id:
                # v3 allocates its own span IDs. Scope caller aliases to this run.
                aliases[trace_id, obs_id] = span.id
                if len(aliases) > self._config.langfuse_queue_maxsize:
                    del aliases[next(iter(aliases))]
        finally:
            span.end()


telemetry = HarnessTelemetry()
