"""Process-wide logging setup. Call once at startup; safe to call again (idempotent)."""
from __future__ import annotations

import logging
import sys

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_MARKER = "_pf_logging_configured"


def setup_logging(level: str = "INFO") -> None:
    """Attach one stream handler to the root logger so every `app.*` logger is visible.

    uvicorn configures its own `uvicorn*` loggers; the root handler here covers application
    loggers (`app.deconstruct`, `app.main`, ...). Repeated calls (e.g. uvicorn reload) do not
    add duplicate handlers.
    """
    root = logging.getLogger()
    numeric = logging.getLevelName(level.upper())
    if not isinstance(numeric, int):
        numeric = logging.INFO
    root.setLevel(numeric)

    if getattr(root, _MARKER, False):
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(_FORMAT, datefmt="%Y-%m-%d %H:%M:%S"))
    root.addHandler(handler)
    setattr(root, _MARKER, True)
