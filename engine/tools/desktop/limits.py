"""
DESK-13: the time and cost limits of a chat's desktop work, enforced by CarlEgid (never the model). Imported with
session.py only (desktop_agent.enabled on); stdlib only; nothing on disk.

  the budget     one per chat, from its first desktop step after the owner switched its Desktop chip on: the minutes
                 since then (desktop_agent.limit_minutes), the steps sent through its sessions (limit_steps: every
                 step of the model's tools, of the instant commands and of a streamed plan, in any mode) and the model
                 tokens of its turns that used the desktop (limit_tokens: the prompt and the answer of every model call
                 of those turns, counted at each turn's end). 0 = no limit of that kind
  reached        the next step is refused and the chat's session ends with the reason ("the Desktop limit of this chat
                 was reached ..."); no new session opens. Only the owner resets it: the Desktop chip switched off and
                 on again (session.set_chat). The mode or a new session (session_minutes) never does
  a restart      starts without budgets (they live in memory): the limits count again from the next step
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

LIMIT = ("the Desktop limit of this chat was reached ({what}): nothing more is sent. The owner switches Desktop off "
         "and on in the chat's top bar to start again")
MARK = "the Desktop limit of this chat was reached"
CLOCK: Callable[[], float] = time.monotonic        # tests: a fake clock


@dataclass
class Budget:
    started: float
    steps: int = 0
    tokens: int = 0
    reached: str = ""


_BUDGETS: dict[str, Budget] = {}
_LOCK = threading.Lock()


def _limits(section) -> tuple[float, int, int]:
    """(minutes, steps, tokens); a section without them (a script's, a test's) has none: the settings always do."""
    def number(name: str) -> float:
        try:
            return max(0.0, float(getattr(section, name, 0) or 0))
        except (TypeError, ValueError):
            return 0.0
    return number("limit_minutes"), int(number("limit_steps")), int(number("limit_tokens"))


def _over(budget: Budget, section) -> str:
    minutes, steps, tokens = _limits(section)
    if minutes and CLOCK() - budget.started >= minutes * 60:
        return f"{minutes:g} minutes"
    if steps and budget.steps >= steps:
        return f"{steps} steps"
    if tokens and budget.tokens >= tokens:
        return f"{tokens} model tokens"
    return ""


def refusal(chat_id: str, section) -> str:
    """Why this chat may not use the desktop now ("" = it may). Read before a session opens and before a capture."""
    with _LOCK:
        budget = _BUDGETS.get(chat_id)
        if budget is None:
            return ""
        if not budget.reached:
            what = _over(budget, section)
            if what:
                budget.reached = LIMIT.format(what=what)
        return budget.reached


def charge(chat_id: str, section) -> str:
    """One step about to run: "" and counted, or why it may not (the limit reached; nothing is counted)."""
    with _LOCK:
        budget = _BUDGETS.setdefault(chat_id, Budget(CLOCK()))
        if not budget.reached:
            what = _over(budget, section)
            if what:
                budget.reached = LIMIT.format(what=what)
        if budget.reached:
            return budget.reached
        budget.steps += 1
        return ""


def started(chat_id: str) -> None:
    """The chat's first desktop call (a capture included): its minutes count from now."""
    with _LOCK:
        _BUDGETS.setdefault(chat_id, Budget(CLOCK()))


def turn_tokens(chat_id: str, tokens: int) -> None:
    """The model tokens of a turn of this chat that used the desktop (cleanup.py, at the turn's end)."""
    with _LOCK:
        budget = _BUDGETS.get(chat_id)
        if budget is not None and tokens > 0:
            budget.tokens += int(tokens)


def state(chat_id: str, section) -> dict:
    """What the chat spent and its limits (the notes panel)."""
    minutes, steps, tokens = _limits(section)
    with _LOCK:
        budget = _BUDGETS.get(chat_id)
    spent = {"minutes": round((CLOCK() - budget.started) / 60, 1), "steps": budget.steps, "tokens": budget.tokens,
             "reached": budget.reached} if budget is not None else {"minutes": 0, "steps": 0, "tokens": 0, "reached": ""}
    return {"limit_minutes": minutes, "limit_steps": steps, "limit_tokens": tokens, **spent}


def reset(chat_id: str) -> None:
    """The owner switched the chat's Desktop chip (session.set_chat): its next desktop step starts a new budget."""
    with _LOCK:
        _BUDGETS.pop(chat_id, None)


def forget_all() -> None:
    with _LOCK:
        _BUDGETS.clear()
