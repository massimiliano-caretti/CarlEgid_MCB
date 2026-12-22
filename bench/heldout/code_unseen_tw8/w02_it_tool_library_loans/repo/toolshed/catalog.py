"""The catalogue of the tool library: every tool has a code (case-insensitive, stored upper case), a deposit and
the longest loan it may go out for."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


class UnknownTool(KeyError):
    pass


class DuplicateTool(ValueError):
    pass


@dataclass(frozen=True)
class Tool:
    code: str
    name: str
    category: str
    deposit: Decimal
    max_days: int = 14

    def __post_init__(self):
        if self.deposit < 0:
            raise ValueError("a deposit cannot be negative")
        if self.max_days < 1:
            raise ValueError("a tool must be lendable for at least one day")


def normalise_code(code: str) -> str:
    return code.strip().upper()


class Catalog:
    def __init__(self, tools: list[Tool] | None = None):
        self._tools: dict[str, Tool] = {}
        for tool in tools or []:
            self.add(tool)

    def add(self, tool: Tool) -> Tool:
        code = normalise_code(tool.code)
        if code in self._tools:
            raise DuplicateTool(code)
        stored = Tool(code, tool.name, tool.category, tool.deposit, tool.max_days)
        self._tools[code] = stored
        return stored

    def get(self, code: str) -> Tool:
        try:
            return self._tools[normalise_code(code)]
        except KeyError:
            raise UnknownTool(code) from None

    def in_category(self, category: str) -> list[Tool]:
        return sorted((t for t in self._tools.values() if t.category == category), key=lambda t: t.code)

    def __len__(self) -> int:
        return len(self._tools)
