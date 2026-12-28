from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback
from app.runners.codex_cli import CodexCLIRunner


def get_agent_runner(engine_type: str = "codex_cli") -> BaseAgentRunner:
    """Accept legacy engine identifiers from persisted runs."""
    return CodexCLIRunner()


__all__ = [
    "BaseAgentRunner",
    "AgentRunContext",
    "TraceCallback",
    "CodexCLIRunner",
    "get_agent_runner",
]
