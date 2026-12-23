from app.runners.base import AgentRunContext, BaseAgentRunner, TraceCallback
from app.runners.cc_cli import ClaudeCodeCLIRunner
from app.runners.codex_cli import CodexCLIRunner


def get_agent_runner(engine_type: str = "cc_cli") -> BaseAgentRunner:
    if engine_type == "direct_anthropic":
        from app.runners.direct_anthropic import DirectAnthropicAgentRunner

        return DirectAnthropicAgentRunner()
    if (engine_type or "").strip().lower() == "codex_cli":
        return CodexCLIRunner()
    return ClaudeCodeCLIRunner()


__all__ = [
    "BaseAgentRunner",
    "AgentRunContext",
    "TraceCallback",
    "ClaudeCodeCLIRunner",
    "CodexCLIRunner",
    "get_agent_runner",
]
