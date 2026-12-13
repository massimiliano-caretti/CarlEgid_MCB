"""
Runs nobody can answer: an autonomous request (benchmark, automation, scheduled task, a remote channel's turn, an API
call with "autonomous": true) and every run detached from a turn (background sub-agents, a project's workers,
workflows, MCP agent runs). A question there stops the work for nothing (trial 2026-12-12, PC-7: a project's planner
called ask_user, ended WAITING and the whole project failed with no plan).

The mark is the ToolContext attribute `unattended` (absent = attended): set by the chat runner for an autonomous
request and by delegation/background.detached, carried to every sub-agent's context. On a marked run:

  tools      ask_user is not offered to a sub-agent (the main turn already drops it, turn_phases/tools.py), and its
             brief gets ASSUME_LINE once
  ask_user   a call that still arrives (a hook, code mode, a tool list built elsewhere) does not end the run: its
             result tells the model to assume, state the assumption and go on (ASK_REFUSED)

An attended chat is unchanged: a sub-agent's question still goes to the user (delegation/waiting.py).
"""

from __future__ import annotations

from typing import Any

ATTRIBUTE = "unattended"
ASK_TOOL = "ask_user"
ASSUME_LINE = ("Nobody can answer questions during this run: when something is unclear, take the most reasonable "
               "assumption, state it in one line of your answer and carry on with the task.")
ASK_REFUSED = ("Not asked: nobody can answer a question in this run (it is unattended: a benchmark, an automation or "
               "a background task). Take the most reasonable assumption, state it in one line of your final answer, "
               "and carry on with the task.")


def of(context: Any) -> bool:
    """True when nobody can answer a question in this run (never raises)."""
    return bool(getattr(context, ATTRIBUTE, False))


def mark(context: Any, value: bool = True) -> None:
    try:
        setattr(context, ATTRIBUTE, bool(value))
    except AttributeError:                       # a context that takes no attribute: nothing to mark
        pass


def carry(parent: Any, child: Any) -> None:
    """A sub-agent's context inherits the mark of the context that started it."""
    if of(parent):
        mark(child)


def without_ask(tools: list, context: Any) -> tuple[list, bool]:
    """(the tools without ask_user on an unattended run, whether it was removed)."""
    if not of(context):
        return tools, False
    kept = [tool for tool in tools if getattr(tool, "name", "") != ASK_TOOL]
    return kept, len(kept) != len(tools)


def with_assume_line(task: str, removed: bool) -> str:
    """The brief with ASSUME_LINE when ask_user was taken away from the agent (unchanged otherwise)."""
    return f"{task}\n\n{ASSUME_LINE}" if removed and task and ASSUME_LINE not in task else task
