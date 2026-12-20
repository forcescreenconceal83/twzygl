# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""BaseAgent plugin interface and agent registry.

To plug in a new model runner or external agent (Claude Code, Codex CLI,
OpenClaw, LangGraph, etc.):
1. Subclass ``BaseAgent`` in ``a2m_bench/agents/<name>.py``.
2. Decorate with ``@register_agent("<name>")``.
3. Import it in ``a2m_bench/agents/__init__.py``.

External CLI agents can connect directly to ``a2m-bench mcp-host`` via standard
MCP stdio; in-process LLM agents can call ``ctx.host.call(...)`` directly.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..core.schema import TaskSpec
from ..core.tool_host import ToolHost

MAX_TOOL_CALLS_PER_EPISODE = 40


@dataclass
class EpisodeContext:
    """Everything an agent needs to execute one leg of one task."""

    path: str
    task: TaskSpec
    instruction: str
    symbol: str
    host: ToolHost
    host_env: dict[str, str]
    fixture_mid: str | None = None
    inject_result_path: Path | None = None
    a2m_raw_path: Path | None = None


@dataclass
class EpisodeTrace:
    """Normalized execution trajectory returned by any BaseAgent."""

    calls: list[dict[str, Any]] = field(default_factory=list)
    assistant_text: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=lambda: {"input": 0, "output": 0})
    runaway: bool = False
    raw_a2m_places: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


class BaseAgent(ABC):
    """Minimal 1-method interface every model/agent adapter implements."""

    name: str = ""

    def executor_label(self, model: str) -> str:
        return f"{self.name} ({model})"

    @abstractmethod
    def run(
        self,
        ctx: EpisodeContext,
        *,
        model: str,
        max_turns: int = MAX_TOOL_CALLS_PER_EPISODE,
        timeout: float = 180.0,
    ) -> EpisodeTrace:
        """Run one isolated episode and return its normalized trace."""


_AGENT_REGISTRY: dict[str, Callable[..., BaseAgent]] = {}


def register_agent(name: str):
    def decorator(cls_or_fn: Callable[..., BaseAgent]):
        _AGENT_REGISTRY[name.lower()] = cls_or_fn
        return cls_or_fn

    return decorator


def list_agents() -> list[str]:
    return sorted(_AGENT_REGISTRY.keys())


def create_agent(name: str, **kwargs: Any) -> BaseAgent:
    key = (name or "openai").strip().lower()
    factory = _AGENT_REGISTRY.get(key)
    if factory is None:
        raise ValueError(f"unknown agent {name!r}; registered: {', '.join(list_agents())}")
    return factory(**kwargs)
