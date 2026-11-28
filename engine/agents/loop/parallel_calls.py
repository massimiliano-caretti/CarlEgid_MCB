"""
Which calls of one model answer run together (agent.parallel_tools, agent.parallel_writes); the tool execution mixin
(engine/agents/loop/tools.py) runs the groups one after the other, the calls of a group concurrently.

  plan_groups(loop, calls, limit)   the calls cut into consecutive groups, in the model's order (one group of several
                                    runs concurrently, a group of one alone)

Every call is one of
  READ     read-only (or an MCP tool's concurrent_read hint) and free of any dialog
           (ToolExecutionMixin._runs_without_dialog); a read without known paths
           (git, web, memory) never joins a group holding a write
  WRITE    an in-place file edit (PARALLEL_WRITE_TOOLS) whose target files are known, free of any dialog
  SERIAL   anything else: commands and scripts, side effects outside files, a call that needs a dialog, a write with
           an unknown target. It is a group of its own: the calls before it run together, it alone, then the next ones
A group never holds two writes of the same file, nor a read whose paths overlap a write of the group (a folder read
holding the file, or a read whose paths are unknown): such a call starts a new group, so the model's order decides.
agent.parallel_writes false = the behaviour before 2026-11-06: one group only when EVERY call is a READ.
Project before_tool / after_tool hooks (they may ask their own permission) keep every call alone (tools.py).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from engine.agents.modes.edits import PATH_EDIT_TOOLS
from engine.tools.framework.arguments import INVALID_ARGUMENTS_KEY
from engine.tools.framework.base import PATH_SCOPE_WRITE

logger = logging.getLogger("engine.agents.loop.tools")

READ, WRITE, SERIAL = "read", "write", "serial"
# Edits whose only effect is rewriting the files of their path arguments (edit_notebook may run cells: not here)
PARALLEL_WRITE_TOOLS = PATH_EDIT_TOOLS


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

def parallel_limit(settings) -> int:
    """agent.parallel_tools (the old agent.parallel_read_only_tools wins when set); <= 1 = one call at a time."""
    agent = getattr(settings, "agent", None)
    limit = getattr(agent, "parallel_limit", None)
    if callable(limit):
        return limit()
    try:                                                 # a settings stand-in without the method (tests, MCP)
        return int(getattr(agent, "parallel_read_only_tools", None) or getattr(agent, "parallel_tools", 0) or 0)
    except (TypeError, ValueError):
        return 0


def writes_enabled(settings) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "parallel_writes", False))


# --------------------------------------------------------------------------- #
# Classification of one call
# --------------------------------------------------------------------------- #

def classify(loop, call: dict) -> tuple[str, list[Path] | None]:
    """(kind, paths): the files a READ or WRITE touches (None = unknown)."""
    tool = loop._tools.get(call["name"])
    if tool is None or INVALID_ARGUMENTS_KEY in call["arguments"]:
        return SERIAL, None
    if tool.read_only or getattr(tool, "concurrent_read", False):    # concurrent_read: an MCP tool's scheduling hint
        if not loop._runs_without_dialog(call):
            return SERIAL, None
        return READ, _paths(loop, tool, call)          # no path (git, web, memory): unknown next to a write
    if (tool.name not in PARALLEL_WRITE_TOOLS or tool.path_scope != PATH_SCOPE_WRITE
            or getattr(tool, "outward", False) or not loop._runs_without_dialog(call, writes=True)):
        return SERIAL, None
    paths = _paths(loop, tool, call)
    return (WRITE, paths) if paths else (SERIAL, None)


def _paths(loop, tool, call: dict) -> list[Path] | None:
    from engine.tools.framework.call_paths import call_target_paths

    try:
        found = call_target_paths(tool, call["arguments"], loop._ctx)
    except Exception as exc:                             # a malformed path: unknown target
        logger.debug("Paths of %s not resolved for the parallel plan: %s", call["name"], exc)
        return None
    return [Path(path) for path in found] or None


# --------------------------------------------------------------------------- #
# Groups
# --------------------------------------------------------------------------- #

def _overlap(first: Path, second: Path) -> bool:
    return first == second or first.is_relative_to(second) or second.is_relative_to(first)


@dataclass
class _Group:
    calls: list[dict] = field(default_factory=list)
    written: list[Path] = field(default_factory=list)
    read: list[Path] = field(default_factory=list)
    unknown_read: bool = False

    def conflicts(self, kind: str, paths: list[Path] | None) -> bool:
        """True when the call must wait for this group (it touches what a call of the group writes or reads)."""
        if kind == WRITE:
            return self.unknown_read or any(_overlap(p, q) for p in paths for q in (*self.written, *self.read))
        if not self.written:
            return False                                 # reads among reads: always together
        return paths is None or any(_overlap(p, q) for p in paths for q in self.written)

    def add(self, call: dict, kind: str, paths: list[Path] | None) -> None:
        self.calls.append(call)
        if kind == WRITE:
            self.written += paths
        elif paths is None:
            self.unknown_read = True
        else:
            self.read += paths


def plan_groups(loop, calls: list[dict], limit: int) -> list[list[dict]]:
    """The calls in consecutive groups, in the model's order (see the module docstring)."""
    if len(calls) < 2 or limit < 2:
        return [[call] for call in calls]
    if not writes_enabled(loop._services.settings):     # as before: all read-only and dialog-free, or one by one
        together = all(loop._runs_without_dialog(call) for call in calls)
        return [list(calls)] if together else [[call] for call in calls]
    groups: list[list[dict]] = []
    group = _Group()
    for call in calls:
        kind, paths = classify(loop, call)
        if kind == SERIAL or group.conflicts(kind, paths):
            if group.calls:
                groups.append(group.calls)
            group = _Group()
        if kind == SERIAL:
            groups.append([call])
            continue
        group.add(call, kind, paths)
    if group.calls:
        groups.append(group.calls)
    return groups
