from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback
from app.runners.cc_cli import ClaudeCodeCLIRunner


def get_agent_runner(_engine_type: str = "cc_cli") -> BaseAgentRunner:
    """Platform-locked headless Claude Code CLI runner (Claude Sonnet)."""
    return ClaudeCodeCLIRunner()


__all__ = [
    "BaseAgentRunner",
    "AgentRunContext",
    "TraceCallback",
    "ClaudeCodeCLIRunner",
    "get_agent_runner",
]
