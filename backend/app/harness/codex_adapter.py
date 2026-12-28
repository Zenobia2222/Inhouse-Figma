"""Run a single Codex turn with isolated state and typed JSONL telemetry."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import signal
import tempfile
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Literal
from weakref import WeakValueDictionary

from app.harness.profiles import TaskKind

STREAM_LIMIT = 8 * 1024 * 1024
SandboxMode = Literal["workspace-write", "read-only"]
_ENV_KEYS = frozenset(
    """
PATH LANG LC_ALL LC_CTYPE TERM TZ TMPDIR TEMP TMP SSL_CERT_FILE SSL_CERT_DIR
REQUESTS_CA_CERTS REQUESTS_CA_BUNDLE NODE_EXTRA_CA_CERTS HTTP_PROXY HTTPS_PROXY
NO_PROXY http_proxy https_proxy no_proxy
""".split()
)
_HOME_LOCKS: WeakValueDictionary[Path, asyncio.Lock] = WeakValueDictionary()


@dataclass(frozen=True)
class Attachment:
    path: Path
    role: Literal["reference", "render", "diff", "catalog", "other"] = "reference"
    label: str = ""


@dataclass(frozen=True)
class SessionBinding:
    user_ldap: str
    page_id: str
    gateway_base_url: str
    model_name: str
    engine: str = "codex_cli"


@dataclass(frozen=True)
class SessionPolicy:
    mode: Literal["new", "resume", "ephemeral"] = "new"
    thread_id: str | None = None
    binding: SessionBinding | None = None


@dataclass(frozen=True)
class TaskSpec:
    run_id: str
    task_kind: TaskKind
    workspace_dir: Path
    prompt: str = field(repr=False)
    model_name: str
    gateway_base_url: str
    api_key: str = field(repr=False)
    attachments: tuple[Attachment, ...] = ()
    session_policy: SessionPolicy = SessionPolicy()
    timeout_seconds: float = 1800
    sandbox_mode: SandboxMode = "workspace-write"
    codex_home_root: Path | None = None
    user_ldap: str = ""
    page_id: str = ""
    output_schema_path: Path | None = None
    output_last_message_path: Path | None = None
    extra_env: Mapping[str, str] | None = field(default=None, repr=False)


@dataclass(frozen=True)
class StreamEvent:
    card_type: str
    status: str
    title: str
    detail: str
    duration_ms: int
    raw_type: str = ""


@dataclass(frozen=True)
class UsageStats:
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_output_tokens: int | None = None
    raw_usage: dict[str, object] | None = None


class FailureCategory(str, Enum):
    NONE = "none"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    RATE_LIMIT = "rate_limit"
    AUTH = "auth"
    SANDBOX = "sandbox"
    CLI_MISSING = "cli_missing"
    NO_TERMINAL_EVENT = "no_terminal_event"
    TURN_FAILED = "turn_failed"
    PROCESS_ERROR = "process_error"
    OUTPUT_MISSING = "output_missing"


@dataclass(frozen=True)
class RunResult:
    ok: bool
    thread_id: str | None
    final_message: str
    duration_ms: int
    usage: UsageStats
    failure_category: FailureCategory
    error_message: str
    returncode: int | None
    termination_reason: str
    tool_calls: int
    turn_completed: bool
    events_count: int


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def resolve_codex_home(spec: TaskSpec) -> Path:
    """Allocate a private run directory when no trusted page identity exists."""
    root = (spec.codex_home_root or Path.home() / ".protoforge" / "codex").resolve()
    if spec.session_policy.mode == "ephemeral" or not (spec.user_ldap and spec.page_id):
        runs = root / "runs"
        runs.mkdir(mode=0o700, parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix=_digest(spec.run_id) + "-", dir=runs))
    home = root / "pages" / _digest(spec.user_ldap) / _digest(spec.page_id)
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    return home


def _atomic_write(path: Path, text: str) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(text.encode())
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _base_url(url: str) -> str:
    url = url.strip().rstrip("/")
    return url if url.lower().endswith("/v1") else url + "/v1"


def write_atomic_codex_config(
    home: Path,
    gateway_base_url: str,
    sandbox_mode: SandboxMode = "workspace-write",
) -> None:
    """Publish a complete gateway configuration without storing credentials."""
    if sandbox_mode not in ("workspace-write", "read-only"):
        raise ValueError("Unsupported sandbox mode")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    _atomic_write(
        home / "config.toml",
        (
            'approval_policy = "never"\n'
            f'sandbox_mode = "{sandbox_mode}"\n'
            'model_provider = "protoforge"\n'
            "[model_providers.protoforge]\n"
            'name = "ProtoForge Gateway"\n'
            f"base_url = {json.dumps(_base_url(gateway_base_url), ensure_ascii=False)}\n"
            'env_key = "OPENAI_API_KEY"\n'
            'wire_api = "responses"\n'
        ),
    )


def build_safe_subprocess_env(spec: TaskSpec, home: Path) -> dict[str, str]:
    """Limit overrides to locale and terminal settings, never credentials or PATH."""
    env = {key: os.environ[key] for key in _ENV_KEYS if key in os.environ}
    for key, value in (spec.extra_env or {}).items():
        if key in {"LANG", "LC_ALL", "LC_CTYPE", "TERM", "TZ"}:
            env[key] = value
    env.update(
        HOME=str(home),
        CODEX_HOME=str(home),
        OPENAI_API_KEY=spec.api_key,
        OPENAI_BASE_URL=_base_url(spec.gateway_base_url),
    )
    return env


def _resume_id(
    policy: SessionPolicy, binding: SessionBinding, record: Path
) -> str | None:
    if (
        policy.mode != "resume"
        or not policy.thread_id
        or policy.thread_id.startswith("-")
        or policy.binding not in (None, binding)
    ):
        return None
    try:
        saved = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if saved == {"thread_id": policy.thread_id, "binding": asdict(binding)}:
        return policy.thread_id
    return None


def _argv(spec: TaskSpec, thread: str | None) -> list[str]:
    args = ["exec"]
    if thread:
        args.append("resume")
    args.extend(["--json", "--skip-git-repo-check", "-m", spec.model_name])
    if spec.session_policy.mode == "ephemeral":
        args.append("--ephemeral")
    if spec.output_schema_path:
        args.extend(["--output-schema", str(spec.output_schema_path)])
    if spec.output_last_message_path:
        args.extend(["--output-last-message", str(spec.output_last_message_path)])
    for attachment in spec.attachments:
        args.extend(["-i", str(attachment.path)])
    if thread:
        args.append(thread)
    return [*args, "-"]


def _redact(text: str, key: str) -> str:
    return text.replace(key, "[REDACTED]") if key else text


def _usage(raw: object, key: str) -> UsageStats:
    if not isinstance(raw, dict):
        return UsageStats()

    def sanitize(value: object) -> object:
        if isinstance(value, dict):
            return {
                _redact(k, key): "[REDACTED]"
                if re.search(
                    r"api[_-]?key|secret|password|authorization|access_token", k, re.I
                )
                else sanitize(v)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [sanitize(v) for v in value]
        return _redact(value, key) if isinstance(value, str) else value

    def tokens(name: str, details: str = "", field: str = "") -> int | None:
        value = raw.get(name)
        if value is None and details and isinstance(raw.get(details), dict):
            value = raw[details].get(field)
        return value if type(value) is int and value >= 0 else None

    sanitized = sanitize(raw)
    assert isinstance(sanitized, dict)
    return UsageStats(
        tokens("input_tokens"),
        tokens("cached_input_tokens", "input_tokens_details", "cached_tokens"),
        tokens("output_tokens"),
        tokens("reasoning_output_tokens", "output_tokens_details", "reasoning_tokens"),
        sanitized,
    )


def _failure(message: str, failed: bool) -> FailureCategory:
    if re.search(r"\b429\b|rate[ _-]?limit|too many requests", message, re.I):
        return FailureCategory.RATE_LIMIT
    if re.search(
        r"\b(401|403|auth)\b|unauthorized|forbidden|authenticat|invalid.api.key",
        message,
        re.I,
    ):
        return FailureCategory.AUTH
    if re.search(r"sandbox|landlock|seccomp|bwrap", message, re.I):
        return FailureCategory.SANDBOX
    return FailureCategory.TURN_FAILED if failed else FailureCategory.PROCESS_ERROR


_TOOL_TYPES = {
    "command_execution",
    "mcp_tool_call",
    "web_search",
    "file_change",
    "collab_tool_call",
    "tool_call",
    "image_generation",
    "dynamic_tool_call",
}
EventHandler = Callable[[StreamEvent], Awaitable[None]]


@dataclass
class _Turn:
    started: float = field(default_factory=time.monotonic)
    thread_id: str | None = None
    final_message: str = ""
    usage: UsageStats = field(default_factory=UsageStats)
    failed: bool = False
    completed: bool = False
    error: str = ""
    stderr: str = ""
    count: int = 0
    tools: set[str] = field(default_factory=set)

    def elapsed(self) -> int:
        return int((time.monotonic() - self.started) * 1000)

    def consume(self, event: dict, key: str) -> StreamEvent:
        self.count += 1
        kind = _redact(str(event["type"]), key)
        title = kind
        detail = ""
        if kind == "thread.started":
            thread = event.get("thread_id")
            if isinstance(thread, str) and thread:
                self.thread_id = _redact(thread, key)
        elif kind.startswith("item."):
            item = event.get("item")
            if isinstance(item, dict):
                title = str(item.get("type", kind))
                detail = str(
                    item.get("text") or item.get("command") or item.get("tool") or ""
                )
                if title in _TOOL_TYPES:
                    if item.get("id") is not None:
                        self.tools.add(str(item["id"]))
                    elif kind == "item.completed":
                        self.tools.add(f"anonymous-{self.count}")
                if title == "agent_message" and kind == "item.completed":
                    self.final_message = _redact(detail, key)
        elif kind in ("error", "turn.failed"):
            self.failed |= kind == "turn.failed"
            error = event.get("error") or event
            detail = (
                str(error.get("message") or error)
                if isinstance(error, dict)
                else str(error)
            )
            self.error = _redact(detail, key)[-4096:]
        elif kind == "turn.completed":
            self.completed = True
            self.usage = _usage(event.get("usage"), key)
        status = "failed" if kind == "error" else kind.rsplit(".", 1)[-1]
        return StreamEvent(
            kind.split(".")[0],
            status,
            _redact(title, key),
            _redact(detail, key)[:4096],
            self.elapsed(),
            kind,
        )

    async def read_events(
        self, stream: asyncio.StreamReader, key: str, handler: EventHandler | None
    ) -> None:
        async for line in stream:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and isinstance(event.get("type"), str):
                card = self.consume(event, key)
                if handler:
                    await handler(card)

    async def read_errors(self, stream: asyncio.StreamReader) -> None:
        while chunk := await stream.read(8192):
            self.stderr = (self.stderr + chunk.decode(errors="replace"))[-8192:]


async def _exchange(
    proc: asyncio.subprocess.Process,
    spec: TaskSpec,
    turn: _Turn,
    handler: EventHandler | None,
) -> None:
    assert proc.stdin and proc.stdout and proc.stderr
    readers = [
        asyncio.create_task(turn.read_events(proc.stdout, spec.api_key, handler)),
        asyncio.create_task(turn.read_errors(proc.stderr)),
    ]
    try:
        try:
            proc.stdin.write(spec.prompt.encode())
            await proc.stdin.drain()
        finally:
            proc.stdin.close()
        await asyncio.gather(*readers)
        await proc.wait()
    finally:
        for reader in readers:
            reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)


async def _terminate(proc: asyncio.subprocess.Process) -> None:
    """Kill surviving descendants even when the leader has already exited."""
    with suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
        for _ in range(20):
            await asyncio.sleep(0.025)
            os.killpg(proc.pid, 0)
        os.killpg(proc.pid, signal.SIGKILL)
    # Drain paused pipe transports so asyncio can finish reaping the child.
    await proc.communicate()


class CodexAdapter:
    """Execute one turn per page at a time in the single-worker runtime."""

    def __init__(self, codex_bin: str = "codex") -> None:
        self.codex_bin = codex_bin

    async def run(
        self, spec: TaskSpec, on_event: EventHandler | None = None
    ) -> RunResult:
        """Stream sanitized events and return a classified result, including cancellation."""
        turn = _Turn()
        home = None
        proc = None
        category = FailureCategory.NONE
        message = ""
        try:
            home = resolve_codex_home(spec)
            async with (
                asyncio.timeout(spec.timeout_seconds),
                _HOME_LOCKS.setdefault(home, asyncio.Lock()),
            ):
                binding = SessionBinding(
                    spec.user_ldap, spec.page_id, spec.gateway_base_url, spec.model_name
                )
                record = home / "session_binding.json"
                thread = _resume_id(spec.session_policy, binding, record)
                write_atomic_codex_config(
                    home, spec.gateway_base_url, spec.sandbox_mode
                )
                spawn = asyncio.create_task(
                    asyncio.create_subprocess_exec(
                        self.codex_bin,
                        *_argv(spec, thread),
                        cwd=spec.workspace_dir,
                        env=build_safe_subprocess_env(spec, home),
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        limit=STREAM_LIMIT,
                        start_new_session=True,
                    )
                )
                try:
                    proc = await asyncio.shield(spawn)
                    await _exchange(proc, spec, turn, on_event)
                except BaseException:
                    # Cancellation can race with spawn before a handle is assigned.
                    if proc is None:
                        with suppress(Exception):
                            proc = await spawn
                    if proc is not None:
                        await asyncio.shield(_terminate(proc))
                    raise
                if proc.returncode or turn.failed:
                    message = (
                        turn.error
                        or turn.stderr
                        or f"Codex exited with status {proc.returncode}"
                    )
                    category = _failure(message + " " + turn.stderr, turn.failed)
                elif not turn.completed:
                    category = FailureCategory.NO_TERMINAL_EVENT
                    message = turn.error or "Missing turn.completed"
                elif (
                    spec.output_last_message_path
                    and not (
                        spec.workspace_dir / spec.output_last_message_path
                    ).is_file()
                ):
                    category = FailureCategory.OUTPUT_MISSING
                    message = "Missing last message file"
                elif turn.thread_id and spec.session_policy.mode != "ephemeral":
                    _atomic_write(
                        record,
                        json.dumps(
                            {"thread_id": turn.thread_id, "binding": asdict(binding)}
                        ),
                    )
        except TimeoutError:
            category, message = FailureCategory.TIMEOUT, "Codex timed out"
        except asyncio.CancelledError:
            category, message = FailureCategory.CANCELLED, "Codex cancelled"
        except FileNotFoundError as exc:
            category = (
                FailureCategory.CLI_MISSING
                if exc.filename == self.codex_bin
                else FailureCategory.PROCESS_ERROR
            )
            message = str(exc)
        except Exception as exc:
            message = turn.error or turn.stderr or str(exc)
            category = _failure(message, turn.failed)
        finally:
            if home and (
                spec.session_policy.mode == "ephemeral"
                or not (spec.user_ldap and spec.page_id)
            ):
                shutil.rmtree(home, ignore_errors=True)
        ok = category == FailureCategory.NONE
        return RunResult(
            ok,
            turn.thread_id,
            turn.final_message,
            turn.elapsed(),
            turn.usage,
            category,
            _redact(message, spec.api_key),
            proc.returncode if proc else None,
            "completed" if ok else category.value,
            len(turn.tools),
            turn.completed,
            turn.count,
        )
