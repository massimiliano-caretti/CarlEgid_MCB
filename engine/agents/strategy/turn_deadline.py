"""
The seconds left of a turn whose caller gave it a time budget (request.time_budget_s: the coding benchmark, an
automation), for everything that waits or runs in it. A normal chat has no such budget: every function here then
answers "no limit" and nothing changes.

Before (95 recorded coding turns, 38 cut with no closing answer): run_tests waited up to 900 s, a shell command 300 s,
the safe mode 600 s, whatever was left, so one endless loop in the edited code ate the turn; and a coding turn never
closed itself; v2/16 on 2026-12-25 spent its last 217 of 300 s in one script, the edit it had made never tested. Now
each wait is min(its own limit, the time left - what the closing step needs), and one command or test run gets a share
of the time left (SCRIPT_SHARE, TESTS_SHARE), so that an endless loop leaves time to correct it:

    left(holder)                  seconds left (None = no deadline); holder: an AgentLoop or a ToolContext
    limit(holder, own_s)          the wait allowed now: seconds, clamped (the turn's time decided), too_short (do not
                                  start: under `least` seconds)
    closing_s(budget)             kept for the closing step: a report of REPORT_TOKENS at the measured writing speed,
                                  about 20 s when unknown, never over CLOSING_SHARE of a tiny budget
    last_s(budget)                the last moment: saving and sending the closing text; nothing runs into it
    over(holder)                  only the closing step fits now

A wait cut by the clamp proves nothing: its text starts with NOT_FINISHED, and it is never a pass, never a failure of
the project, never a learned duration. Work that outlives the turn (background sub-agents) has no deadline.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Awaitable

logger = logging.getLogger(__name__)

SOURCE_REQUEST = "request"        # TurnBudget.budget_source of a caller's real deadline (not the soft default)
CLOSING_S = 20.0                  # the closing step when the writing speed is not known
MIN_CLOSING_S, MAX_CLOSING_S = 8.0, 30.0
CLOSING_SHARE = 0.10              # ... and never more than this share of the whole budget
LAST_S, LAST_SHARE = 3.0, 0.03    # the last moment, scaled down the same way
REPORT_TOKENS = 350               # a short closing report
REPORT_READ_S = 5.0               # its request read by the model
MIN_REPORT_TOKENS = 120           # fewer than these: the report is written by the code, not by the model
MIN_START_S = 3.0                 # a run with less than this is not started
MIN_TOOL_S = 2.0                  # any tool call, a file edit in the last moment included, gets at least this
QUESTION_S, MIN_QUESTION_S = 600.0, 10.0     # a side question to the model: its longest wait, the least to ask one

SCRIPT_SHARE, TESTS_SHARE = 0.4, 0.5         # of the seconds left (longest useful script recorded: 48 s of a 300 s turn)
FLOOR_S = 30.0                               # a share is never less than this, when so much is left before the closing

NOT_FINISHED = "not finished: time limit of the turn"
NOT_STARTED = "not started: time limit of the turn"
STOPPED = ("[Stopped after {limit} s, a share of the time this turn has left ({left} s now): it did not end by itself. An "
           "endless loop is the usual cause (check what makes the loop stop); otherwise use a smaller input.]")


# --------------------------------------------------------------------------- #
# The budget and what is left of it
# --------------------------------------------------------------------------- #

def _own(holder: Any) -> Any | None:
    budget = getattr(holder, "strategy_budget", None)
    if budget is None or getattr(budget, "budget_source", "") != SOURCE_REQUEST:
        return None
    try:
        return budget if float(getattr(budget, "budget_s", 0) or 0) > 0 else None
    except (TypeError, ValueError):
        return None


def budget_of(holder: Any) -> Any | None:
    """The TurnBudget of the caller's deadline that `holder` works under: its own, or (a delegated run) the turn's."""
    context = getattr(holder, "_ctx", None) or holder
    delegation = getattr(context, "delegation", None)
    if getattr(delegation, "outlives_turn", False) is True:      # a background sub-agent: the turn may end first
        return None
    return _own(holder) or _own(context) or _own(getattr(delegation, "main_loop", None))


def seconds_left(budget: Any) -> float | None:
    try:
        return max(0.0, float(budget.remaining())) if budget is not None else None
    except Exception as exc:                          # a help: no deadline on any doubt
        logger.debug("Time left of the turn not read: %s", exc)
        return None


def left(holder: Any) -> float | None:
    """Seconds left of the caller's time budget (None = no deadline)."""
    return seconds_left(budget_of(holder))


# --------------------------------------------------------------------------- #
# What the end of the turn needs
# --------------------------------------------------------------------------- #

def writing_speed(budget: Any) -> float | None:
    """Tokens per second the turn's model writes (this turn's measure, else the stored one); None = unknown."""
    from engine.agents.loop import step_output_cap

    loop = getattr(budget, "loop", None)
    return step_output_cap.writing_speed(loop if loop is not None else _Holder(budget))


@dataclass
class _Holder:
    strategy_budget: Any


def last_s(budget: Any) -> float:
    return min(LAST_S, LAST_SHARE * float(budget.budget_s)) if budget is not None else 0.0


def closing_s(budget: Any) -> float:
    """Seconds kept for the closing step. A model too slow to write a report in them gets the code's one: less kept."""
    rate = writing_speed(budget)
    if rate is None:
        wanted = CLOSING_S
    elif (MAX_CLOSING_S - REPORT_READ_S - LAST_S) * rate < MIN_REPORT_TOKENS:
        wanted = MIN_CLOSING_S
    else:
        wanted = min(MAX_CLOSING_S, max(MIN_CLOSING_S, LAST_S + REPORT_READ_S + REPORT_TOKENS / rate))
    return min(wanted, CLOSING_SHARE * float(budget.budget_s))


def over(holder: Any) -> bool:
    """Only the closing step fits in what is left (False without a deadline)."""
    budget = budget_of(holder)
    remaining = seconds_left(budget)
    return remaining is not None and remaining <= closing_s(budget)


def report_tokens(holder: Any) -> int:
    """Tokens the model can write for the closing report in the time left; 0 = the code writes it."""
    budget = budget_of(holder)
    remaining = seconds_left(budget)
    rate = writing_speed(budget) if remaining is not None else None
    if rate is None:
        return 0
    tokens = int((remaining - last_s(budget) - min(REPORT_READ_S, REPORT_READ_S * remaining / CLOSING_S)) * rate)
    return min(REPORT_TOKENS, tokens) if tokens >= MIN_REPORT_TOKENS else 0


# --------------------------------------------------------------------------- #
# One wait under the deadline
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Limit:
    """The time one run may take now."""
    seconds: float
    clamped: bool = False             # the turn's time decided it, not the run's own limit
    least: float = MIN_START_S

    @property
    def too_short(self) -> bool:
        return self.clamped and self.seconds < self.least

    def cut(self, code: int | None, output: str) -> bool:
        """The run was stopped by the turn's time (run_process: exit -1, "Timed out after ...")."""
        return self.clamped and code == -1 and (output or "").startswith("Timed out")


def of_budget(budget: Any, own_s: float, *, share: float = 1.0, final: bool = False,
              least: float = MIN_START_S) -> Limit:
    remaining = seconds_left(budget)
    if remaining is None:
        return Limit(own_s, False, least)
    allowed = max(0.0, remaining - (last_s(budget) if final else closing_s(budget)))
    if share < 1.0:
        allowed = min(allowed, max(FLOOR_S, remaining * share))
    return Limit(own_s, False, least) if own_s <= allowed else Limit(allowed, True, least)


def limit(holder: Any, own_s: float, *, share: float = 1.0, final: bool = False, least: float = MIN_START_S) -> Limit:
    """min(own_s, time left - the closing step, share of the time left but FLOOR_S at least); final: the answer is
    already written, only the last moment is kept."""
    return of_budget(budget_of(holder), own_s, share=share, final=final, least=least)


def step_seconds(holder: Any) -> float | None:
    """The longest one model step may last: all but the last moment (None = no deadline)."""
    budget = budget_of(holder)
    remaining = seconds_left(budget)
    return None if remaining is None else max(0.0, remaining - last_s(budget))


def tool_seconds(holder: Any) -> float | None:
    """The longest any tool call may last (a tool with no limit of its own); None = no deadline. The tools with a limit
    stop earlier, by limit(); a file edit started in the last moment still gets the time to be written."""
    seconds = step_seconds(holder)
    return None if seconds is None else max(MIN_TOOL_S, seconds)


# --------------------------------------------------------------------------- #
# A question to the model beside the steps (AgentLoop.side_query)
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Question:
    """How a side question may be asked now: its tokens and the time it may take (None = no deadline)."""
    tokens: int
    seconds: float | None = None

    async def wait(self, reply: Awaitable[dict]) -> dict:
        """The model's reply; {} (no text) when the turn's time stopped it."""
        if self.seconds is None:
            return await reply
        try:
            return await asyncio.wait_for(reply, self.seconds)
        except asyncio.TimeoutError:
            logger.info("Side question stopped after %.0f s: time limit of the turn", self.seconds)
            return {}


def question(holder: Any, tokens: int, closing: bool = False) -> Question | None:
    """None = not asked: it does not fit before the closing step. closing: it IS the closing report."""
    if budget_of(holder) is None:
        return Question(tokens)
    if closing:
        fitting = min(tokens, report_tokens(holder))
        return Question(fitting, step_seconds(holder)) if fitting else None
    wait = limit(holder, QUESTION_S, least=MIN_QUESTION_S)
    return None if wait.too_short else Question(tokens, wait.seconds)


# --------------------------------------------------------------------------- #
# The words
# --------------------------------------------------------------------------- #

def stopped_text(limit: Limit, holder: Any, what: str = "Run") -> str:
    """What the model reads of a run the turn's time stopped."""
    return (f"{what} {NOT_FINISHED}. It neither passed nor failed: this proves nothing about the code.\n"
            + STOPPED.format(limit=round(limit.seconds), left=round(left(holder) or 0)))


def not_started(what: str, holder: Any) -> str:
    return f"{what} {NOT_STARTED} (about {left(holder) or 0:.0f} s left, kept for the closing answer)."


__all__ = ["CLOSING_S", "Limit", "Question", "NOT_FINISHED", "NOT_STARTED", "SCRIPT_SHARE", "SOURCE_REQUEST", "TESTS_SHARE",
           "budget_of", "closing_s", "last_s", "left", "limit", "not_started", "of_budget", "over", "question",
           "report_tokens", "seconds_left", "step_seconds", "stopped_text", "tool_seconds", "writing_speed"]
