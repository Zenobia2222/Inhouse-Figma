"""Process-wide robust logging setup (stdlib-only, async QueueListener, daily rotation, error split).

Call `setup_logging()` once at startup (idempotent; safe under uvicorn --reload),
and call `shutdown_logging()` on lifespan shutdown (also registered via atexit).
"""
from __future__ import annotations

import atexit
from contextvars import ContextVar
import logging
from logging.handlers import QueueHandler, QueueListener, TimedRotatingFileHandler
from pathlib import Path
import queue
import sys
from typing import Optional

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_FORMAT = "%(asctime)s %(levelname)-7s [%(req_id)s] %(name)s: %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"
_HANDLER_ATTR = "_pf_managed_handler"
_NOISY_LOGGERS = ("httpx", "httpcore", "watchfiles")

_active_listener: Optional[QueueListener] = None
_active_file_handlers: list[logging.Handler] = []
_configured_key: Optional[tuple[int, Optional[str], int]] = None
_atexit_registered = False


class RequestIdFilter(logging.Filter):
    """Stamp `record.req_id` from contextvars on the emitting thread (before QueueHandler enqueue)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "req_id"):
            record.req_id = request_id_var.get()
        return True


def _derive_error_log_path(log_path: Path) -> Path:
    if log_path.suffix:
        return log_path.with_name(f"{log_path.stem}.error{log_path.suffix}")
    return log_path.with_name(f"{log_path.name}.error.log")


def shutdown_logging() -> None:
    """Flush and stop the background QueueListener and close managed file handlers."""
    global _active_listener, _active_file_handlers, _configured_key

    listener = _active_listener
    _active_listener = None
    if listener is not None:
        try:
            listener.stop()
        except Exception:
            pass

    handlers = list(_active_file_handlers)
    _active_file_handlers = []
    for h in handlers:
        try:
            h.flush()
            h.close()
        except Exception:
            pass

    _configured_key = None


def setup_logging(
    level: str = "INFO",
    log_file: Optional[str] = None,
    retention_days: int = 14,
) -> None:
    """Configure root + uvicorn loggers with request_id tracking and optional async daily rotating files.

    - When `log_file` is None or blank, logs only to `sys.stderr` (creates NO directories or files).
    - When `log_file` is set, writes asynchronously via `SimpleQueue + QueueHandler + QueueListener`
      to both `<log_file>` (all levels) and `<stem>.error<suffix>` (ERROR+), rotated daily at midnight.
    """
    global _active_listener, _active_file_handlers, _configured_key, _atexit_registered

    numeric = logging.getLevelName((level or "INFO").upper())
    if not isinstance(numeric, int):
        numeric = logging.INFO

    normalized_file = (log_file or "").strip() or None
    safe_retention = max(1, int(retention_days or 14))
    key = (numeric, normalized_file, safe_retention)

    root = logging.getLogger()
    root.setLevel(numeric)

    if _configured_key == key:
        return

    # Tear down any previous managed handlers / queue listener cleanly (idempotent reload)
    shutdown_logging()
    for existing in list(root.handlers):
        if getattr(existing, _HANDLER_ATTR, False):
            root.removeHandler(existing)
            try:
                existing.close()
            except Exception:
                pass

    formatter = logging.Formatter(_FORMAT, datefmt=_DATEFMT)
    req_filter = RequestIdFilter()

    # 1. Always attach stderr stream handler
    stream_handler = logging.StreamHandler(sys.stderr)
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(req_filter)
    setattr(stream_handler, _HANDLER_ATTR, True)
    root.addHandler(stream_handler)

    # 2. Optional non-blocking daily rotating file handlers (main + error split)
    if normalized_file:
        log_path = Path(normalized_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        err_path = _derive_error_log_path(log_path)

        main_fh = TimedRotatingFileHandler(
            filename=str(log_path),
            when="midnight",
            interval=1,
            backupCount=safe_retention,
            encoding="utf-8",
        )
        main_fh.suffix = "%Y-%m-%d"
        main_fh.setLevel(numeric)
        main_fh.setFormatter(formatter)
        main_fh.addFilter(req_filter)

        err_fh = TimedRotatingFileHandler(
            filename=str(err_path),
            when="midnight",
            interval=1,
            backupCount=safe_retention,
            encoding="utf-8",
        )
        err_fh.suffix = "%Y-%m-%d"
        err_fh.setLevel(logging.ERROR)
        err_fh.setFormatter(formatter)
        err_fh.addFilter(req_filter)

        log_queue: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
        queue_handler = QueueHandler(log_queue)
        # Stamp req_id on the caller thread before the record crosses into the listener thread
        queue_handler.addFilter(req_filter)
        setattr(queue_handler, _HANDLER_ATTR, True)
        root.addHandler(queue_handler)

        listener = QueueListener(log_queue, main_fh, err_fh, respect_handler_level=True)
        listener.start()

        _active_listener = listener
        _active_file_handlers = [main_fh, err_fh]

        if not _atexit_registered:
            atexit.register(shutdown_logging)
            _atexit_registered = True

    # 3. Consolidate uvicorn loggers into root and quiet noisy third-party loggers
    for uv_name in ("uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(uv_name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True

    for noisy_name in _NOISY_LOGGERS:
        logging.getLogger(noisy_name).setLevel(logging.WARNING)

    _configured_key = key
