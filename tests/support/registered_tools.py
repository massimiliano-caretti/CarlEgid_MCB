"""Every tool CarlEgid registers, for the guards over all tool definitions (test_tool_definitions, the description lint)."""

from __future__ import annotations

from engine.tools.framework.base import Tool
from engine.tools.framework.registry import default_tools


def registered_tools() -> list[Tool]:
    """The default registry, every domain agent's main-loop and own tools (a name may appear more than once)."""
    from engine.domains.framework.registry import all_agents

    tools = list(default_tools())
    for agent in all_agents():
        for factory in (*agent.main_tools, *agent.agent_tools):
            tools.append(factory())
    return tools


def unique_tools() -> dict[str, Tool]:
    """registered_tools() by name, the first instance of each name (the same definition: see the census)."""
    unique: dict[str, Tool] = {}
    for tool in registered_tools():
        unique.setdefault(tool.name, tool)
    return unique
