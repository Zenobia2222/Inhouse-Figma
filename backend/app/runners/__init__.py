from app.runners.base import BaseAgentRunner, AgentRunContext, TraceCallback
from app.runners.dsh_gateway import DeepSeekGatewayRunner
from app.runners.cc_cli import ClaudeCodeCLIRunner
from app.runners.dsh_cli import DeepSeekHarnessCLIRunner


def get_agent_runner(engine_type: str) -> BaseAgentRunner:
    if engine_type == "cc_cli":
        return ClaudeCodeCLIRunner()
    if engine_type == "dsh_cli":
        return DeepSeekHarnessCLIRunner()
    return DeepSeekGatewayRunner()


__all__ = [
    "BaseAgentRunner",
    "AgentRunContext",
    "TraceCallback",
    "DeepSeekGatewayRunner",
    "ClaudeCodeCLIRunner",
    "DeepSeekHarnessCLIRunner",
    "get_agent_runner",
]
