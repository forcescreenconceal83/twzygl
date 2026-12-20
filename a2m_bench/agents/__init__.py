# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Agent and model adapter plugins."""
from .base import (
    BaseAgent,
    EpisodeContext,
    EpisodeTrace,
    MAX_TOOL_CALLS_PER_EPISODE,
    create_agent,
    list_agents,
    register_agent,
)
from .codex_agent import CodexAgent, codex_version
from .kimi_agent import KimiAgent, kimi_version
from .llm_api import AnthropicAgent, OpenAICompatAgent
from .pi_agent import PiAgent, pi_version

__all__ = [
    "AnthropicAgent",
    "BaseAgent",
    "CodexAgent",
    "EpisodeContext",
    "EpisodeTrace",
    "KimiAgent",
    "MAX_TOOL_CALLS_PER_EPISODE",
    "OpenAICompatAgent",
    "PiAgent",
    "codex_version",
    "create_agent",
    "kimi_version",
    "list_agents",
    "pi_version",
    "register_agent",
]
