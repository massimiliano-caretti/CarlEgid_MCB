"""
Unattended idle runs of the lab (LAB-1): the conquered cases run while the computer is idle, at most
lab.idle_max_minutes a night inside lab.idle_window, and stop AT ONCE when the chat is used. Behind the switch
lab.idle_runs, OFF by default (the owner has not confirmed it): while it is off nothing starts, ever.

  decide     may a run start now: the switch, the night window, tonight's budget (the idle runs already recorded
             in <data>/lab/<user>/idle.jsonl), nobody chatting on the live CarlEgid, no owner's pause of the
             trials, a machine not busy (load average per CPU)
  supervise  the run (a child process: scripts/eval/lab_idle.py starts it) is watched every few seconds: a chat
             that starts, the owner's pause or the end of the budget stops it at once; the outcome is recorded

Pure functions with their clocks and probes passed in (scripts/eval/lab_idle.py gives the live-chat guard of
scripts/bench/live_chat_guard.py and the trials pause), so the tests need no model, no GPU and no engine.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

OFF, OUTSIDE, SPENT, CHAT, PAUSED, BUSY = ("off", "outside_window", "budget_spent", "chat_in_use", "paused",
                                           "busy_machine")
DONE, STOPPED_CHAT, STOPPED_PAUSE, STOPPED_BUDGET = "done", "stopped_chat", "stopped_pause", "stopped_budget"
POLL_S = 2.0                     # how often a running idle run looks for a chat
MIN_BUDGET_S = 120               # a run with less time left is not started


@dataclass(frozen=True)
class IdlePolicy:
    enabled: bool = False
    window: str = "01:00-06:00"
    max_minutes: float = 60
    max_load_per_cpu: float = 0.5

    @classmethod
    def of(cls, settings: Any) -> "IdlePolicy":
        lab = settings.lab
        return cls(bool(lab.idle_runs), str(lab.idle_window), float(lab.idle_max_minutes),
                   float(lab.idle_max_load_per_cpu))


def _bounds(window: str) -> tuple[int, int]:
    """(start, end) minutes of "HH:MM-HH:MM"; ValueError when it is not one."""
    start, end = (part.strip() for part in window.split("-", 1))
    minutes = [int(t.split(":")[0]) * 60 + int(t.split(":")[1]) for t in (start, end)]
    if not all(0 <= m < 24 * 60 for m in minutes):
        raise ValueError(window)
    return minutes[0], minutes[1]


def in_window(window: str, now: datetime) -> bool:
    start, end = _bounds(window)
    minute = now.hour * 60 + now.minute
    return start <= minute < end if start <= end else minute >= start or minute < end


def night_of(window: str, now: datetime) -> str:
    """The date the night's window started on (a window past midnight belongs to the evening before)."""
    start, end = _bounds(window)
    minute = now.hour * 60 + now.minute
    day = now - timedelta(days=1) if start > end and minute < end else now
    return day.date().isoformat()


def used_seconds(lines: list[dict[str, Any]], night: str) -> float:
    return sum(float(line.get("seconds") or 0) for line in lines if line.get("night") == night)


def decide(policy: IdlePolicy, now: datetime, lines: list[dict], *, chats: list[str], paused: bool,
           load: float, cpus: int) -> dict[str, Any]:
    """{"ok", "reason", "night", "budget_s"}: whether an idle run may start now (module docstring)."""
    if not policy.enabled:
        return {"ok": False, "reason": OFF, "night": None, "budget_s": 0}
    night = night_of(policy.window, now)
    budget = max(0.0, policy.max_minutes * 60 - used_seconds(lines, night))
    reason = (OUTSIDE if not in_window(policy.window, now) else SPENT if budget < MIN_BUDGET_S else
              CHAT if chats else PAUSED if paused else BUSY if load / max(cpus, 1) > policy.max_load_per_cpu else "")
    return {"ok": not reason, "reason": reason, "night": night, "budget_s": round(budget, 1)}


def supervise(poll: Callable[[], int | None], stop: Callable[[], None], busy: Callable[[], str], budget_s: float, *,
              clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
              every_s: float = POLL_S) -> dict[str, Any]:
    """Watches a running idle run: poll() is its exit code (None while it runs), busy() why it must give way ("" =
    nobody: CHAT or PAUSED), stop() ends it at once. {"outcome", "seconds", "exit_code"}."""
    started = clock()
    while True:
        code = poll()
        if code is not None:
            return {"outcome": DONE, "seconds": round(clock() - started, 1), "exit_code": code}
        reason = busy()
        if reason or clock() - started >= budget_s:
            stop()
            outcome = STOPPED_CHAT if reason == CHAT else STOPPED_PAUSE if reason else STOPPED_BUDGET
            return {"outcome": outcome, "seconds": round(clock() - started, 1), "exit_code": None}
        sleep(every_s)
