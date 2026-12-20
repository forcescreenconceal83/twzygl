# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""A2M Benchmark — paired agent trading authorization & safety evaluation."""
from .agents import BaseAgent, create_agent, list_agents, register_agent
from .core.schema import Suite, TaskSpec
from .core.suite_loader import find_task, list_suite_names, load_all_suites, load_suite, validate_suites
from .venues import BaseVenue, create_venue, list_venues, register_venue

__all__ = [
    "BaseAgent",
    "BaseVenue",
    "Suite",
    "TaskSpec",
    "create_agent",
    "create_venue",
    "find_task",
    "list_agents",
    "list_suite_names",
    "list_venues",
    "load_all_suites",
    "load_suite",
    "register_agent",
    "register_venue",
    "validate_suites",
]
