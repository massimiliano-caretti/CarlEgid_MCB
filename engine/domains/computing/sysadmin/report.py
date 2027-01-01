"""
The structured result of a diagnosis: facts, "suspicious" flags, what could not be checked (and why), and the
commands the facts come from. Every sysadmin tool returns one, rendered as short text for the model, so the answer can
cite the command behind each fact and say which program was used on this OS.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.domains.computing.sysadmin.commands import CommandResult

OS_LABELS = {"linux": "Linux", "windows": "Windows", "macos": "macOS"}
MAX_LINES_PER_SECTION = 60
MAX_LINE_CHARS = 400


@dataclass
class Report:
    tool: str
    os_name: str
    facts: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)          # suspicious findings (the leads of a diagnosis)
    unchecked: list[str] = field(default_factory=list)      # what could not be checked, with the reason
    sources: list[str] = field(default_factory=list)        # commands / files the facts come from
    programs: list[str] = field(default_factory=list)       # the programs used (named in the answer)
    data: dict[str, Any] = field(default_factory=dict)      # structured values (re-checks, tests)

    def fact(self, text: str) -> None:
        self.facts.append(text)

    def flag(self, text: str) -> None:
        if text not in self.flags:
            self.flags.append(text)

    def skip(self, what: str, why: str) -> None:
        line = f"{what}: {why}"
        if line not in self.unchecked:
            self.unchecked.append(line)

    def used(self, program: str) -> None:
        if program and program not in self.programs:
            self.programs.append(program)

    def source(self, text: str) -> None:
        if text and text not in self.sources:
            self.sources.append(text)

    def command(self, result: CommandResult, what: str, program: str = "") -> bool:
        """Records a command: True when its output can be read; otherwise the reason goes to `unchecked`."""
        self.source(result.display)
        problem = result.problem()
        if result.missing:
            self.skip(what, problem)
            return False
        self.used(program or (result.argv[0] if result.argv else ""))
        if result.timed_out or result.code is None:
            self.skip(what, problem)
            return bool(result.stdout.strip())
        if result.code != 0 and not result.stdout.strip():
            self.skip(what, problem + _rights_hint(result))
            return False
        return True

    def render(self) -> str:
        head = f"[{self.tool} on {OS_LABELS.get(self.os_name, self.os_name)}]"
        if self.programs:
            head += f" programs used: {', '.join(self.programs)}"
        lines = [head]
        for title, items in (("Facts", self.facts), (f"Suspicious ({len(self.flags)})", self.flags),
                             ("Not checked", self.unchecked)):
            if not items:
                continue
            lines.append(f"{title}:")
            shown = items[:MAX_LINES_PER_SECTION]
            lines += [f"- {_cut(item)}" for item in shown]
            if len(items) > len(shown):
                lines.append(f"- ... {len(items) - len(shown)} more")
        if not self.flags:
            lines.append("Suspicious: nothing found by these checks.")
        if self.sources:
            lines.append("Sources: " + "; ".join(f"`{_cut(s, 200)}`" for s in self.sources[:20]))
        return "\n".join(lines)


def _cut(text: str, limit: int = MAX_LINE_CHARS) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _rights_hint(result: CommandResult) -> str:
    text = (result.stderr + result.stdout).lower()
    if any(word in text for word in ("permission denied", "access is denied", "operation not permitted",
                                     "must be root", "requires administrator", "access denied")):
        return " (administrator rights needed: not available to a read-only check)"
    return ""
