"""
Which agent is at work, and what it may never do (DESK-16: the desktop agent checks what the coding agent built; no
privilege grows on either side). Standard library only, imported on use (by the visual handoff,
engine/coding/verification/visual_handoff.py, and visual_run.py), never at start-up: the checks of the hot paths look
this module up in sys.modules and cost nothing while it was never loaded.

  CODING    the coding agent's side of the handoff: it runs the project, its tests and edits its files; it NEVER
            sends desktop input (backends.input_refusal, every Executor and backend input) and never calls the
            desktop input tools (access_guard.check_restricted_call)
  DESKTOP   the desktop agent's visual check: it reads the app's window (accessibility tree, a frame in memory);
            it NEVER runs a shell command or a program through the engine's spawn (spawn.start / start_shell) and
            never calls a tool that runs commands or writes files

The side is a context variable: set for a block (as_side) it follows the block's tasks and is gone after it, so a
turn of any other kind never sees it.
"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager

CODING, DESKTOP = "coding", "desktop"
_SIDE: contextvars.ContextVar[str] = contextvars.ContextVar("carlegid_agent_side", default="")
DESKTOP_INPUT_TOOLS = frozenset({"mouse_click", "keyboard_type", "keyboard_key", "open_path"})
COMMAND_TOOLS = frozenset({"run_shell", "run_python", "shell_session", "python_session", "run_tests", "check_app"})
NO_INPUT = ("refused: the coding agent never sends desktop input (DESK-16); the desktop agent checks the app, the "
            "coding agent fixes the code")
NO_SHELL = ("refused: the desktop agent never runs commands or changes files (DESK-16); the coding agent runs the "
            "project and fixes it")


class SideRefused(PermissionError):
    """A step outside its side's privileges: never sent, never run."""


def current() -> str:
    return _SIDE.get()


@contextmanager
def as_side(side: str):
    """The block runs as `side` (CODING or DESKTOP); the previous side comes back after it."""
    if side not in (CODING, DESKTOP):
        raise ValueError(f"unknown agent side {side!r}")
    token = _SIDE.set(side)
    try:
        yield side
    finally:
        _SIDE.reset(token)


def input_refusal() -> str:
    """Why no desktop input may be sent now ("" = the side allows it)."""
    return NO_INPUT if _SIDE.get() == CODING else ""


def check_input(what: str = "desktop input") -> None:
    if _SIDE.get() == CODING:
        raise SideRefused(f"{NO_INPUT} ({what})")


def command_refusal(what: str = "a command") -> str:
    """Why no program or shell command may be started now ("" = the side allows it)."""
    return f"{NO_SHELL} ({str(what)[:80]})" if _SIDE.get() == DESKTOP else ""


def check_command(what: str = "a command") -> None:
    refusal = command_refusal(what)
    if refusal:
        raise SideRefused(refusal)


def tool_refusal(tool, context=None) -> str | None:
    """Why this tool may not run on the current side (None = it may). The side comes from the context variable or
    from the turn's ToolContext (agent_side, set by the visual handoff for the coding turn)."""
    side = _SIDE.get() or str(getattr(context, "agent_side", "") or "")
    name = str(getattr(tool, "name", "") or "")
    if side == CODING and name in DESKTOP_INPUT_TOOLS:
        return NO_INPUT
    if side == DESKTOP and name not in DESKTOP_INPUT_TOOLS:
        writes = getattr(tool, "project_writes", None)
        scope = getattr(tool, "path_scope", None)
        if name in COMMAND_TOOLS or getattr(tool, "group", "") == "code" or writes \
                or scope in ("file_write", "shell"):
            return NO_SHELL
    return None
