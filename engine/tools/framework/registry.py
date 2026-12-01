"""
Central registry of the tools.

It collects all the tool instances and lets the agents get the schemas
(for the model) or the tool to execute, filtering by name or by group
(each specialist sees only its own tools).
"""

from __future__ import annotations

from engine.tools.framework.base import Tool
from engine.tools.framework.definition import frozen_schema

# Groups that appear only when the user enables "Computer access"
COMPUTER_ACCESS_GROUPS = {"code", "computer", "email", "mcp"}


def default_tools(features=None) -> list[Tool]:
    """The built-in tools (engine/tools/framework/catalogue.py): all of them, or only those of `features`."""
    from engine.tools.framework.catalogue import build

    return build(features)


def _freeze_declaration(tool: Tool) -> None:
    """The tool's declared schemas frozen once, at registration (definition.frozen_schema, AR-7)."""
    frozen_schema(tool.input_schema)
    frozen_schema(tool.output_schema)


class ToolRegistry:
    def __init__(self, tools: list[Tool] | None = None):
        # None = the default catalogue; a list (an empty one too) = exactly those tools (I217 M1 i: [] meant "all")
        self._tools = {tool.name: tool for tool in (default_tools() if tools is None else tools)}
        for tool in self._tools.values():
            _freeze_declaration(tool)
        self.version = 0            # +1 at every register / unregister: who caches a view of the tools compares it

    def register(self, tool: Tool) -> None:
        """Adds a tool at runtime (e.g. tools of the MCP servers)."""
        _freeze_declaration(tool)
        self._tools[tool.name] = tool
        self.version += 1

    def unregister(self, name: str) -> None:
        """Removes a tool added at runtime (e.g. when an MCP connector is removed)."""
        if self._tools.pop(name, None) is not None:
            self.version += 1

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def select(self, names: list[str] | None = None, computer_access: bool = True, exclude: set[str] | None = None) -> list[Tool]:
        """Tools filtered by name and by computer access."""
        tools = self.all() if names is None else [self._tools[n] for n in names if n in self._tools]
        if not computer_access:
            tools = [t for t in tools if t.group not in COMPUTER_ACCESS_GROUPS]
        if exclude:
            tools = [t for t in tools if t.name not in exclude]
        return tools

    def describe(self) -> list[dict]:
        """The tools for the interface (GET /api/tools): name and description from the definition, the group."""
        return [{"name": d.name, "group": t.group, "description": d.description}
                for t, d in ((tool, tool.definition()) for tool in self.all())]
