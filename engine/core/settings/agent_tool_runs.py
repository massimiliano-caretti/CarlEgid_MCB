"""
Settings of how the tool calls of one model answer run (engine/agents/loop/parallel_calls.py): how many at a time and
whether file edits may run together. A base class of AgentSettings (agent.py), read as `settings.agent.<name>`.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ToolRunSettings:
    # parallel_tools: the calls of one answer that may run together do so, at most this many at a time; <= 1 = one
    # after the other. Read-only calls without a permission dialog always may; with parallel_writes also the file
    # edits of DIFFERENT files without a dialog (same file, unknown target, commands, dialogs: one at a time, in the
    # model's order). Results, events and transcript always keep the model's order. false = only an answer made
    # entirely of such read-only calls runs together (the behaviour before 2026-11-06)
    parallel_tools: int = 4
    parallel_writes: bool = True
    # The old name of parallel_tools (before 2026-11-06), still read: when set it is the limit
    parallel_read_only_tools: int | None = None

    def parallel_limit(self) -> int:
        """The concurrency limit: the old setting's value when one is set, else parallel_tools."""
        value = self.parallel_tools if self.parallel_read_only_tools is None else self.parallel_read_only_tools
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0
