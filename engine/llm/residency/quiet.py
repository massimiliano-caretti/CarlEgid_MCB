"""
Quiet benchmark mode (TODO B1, 2026-11-12): while a benchmark runs, CarlEgid starts no background work of its own, so
the measured turns have the GPU to themselves. During the night pilots of 2026-11-11 her leisure readings, journal,
document jobs and the daily backup loaded lfm2.5:24b and qwen3.6:35b between bench turns: qwen3.5:9b fell from 44 to 14
tokens/s and L3 ran beside another GPU process.

  hold(label, ttl_s)   on for a run (the bench renews it every turn: a crashed bench never freezes her life, the hold
                       ends by itself after ttl_s)
  release()            off; the state says what was held back meanwhile
  active()             on now (CARLEGID_QUIET_BENCH=1 in the environment: on for the whole process)
  deferred(kind)       counts one piece of background work held back ("system_job", "user_task"...)
  state()              what the bench records in its run: on, label, since, until, the counts

What waits while it is on (each checks active() where it decides to start):
  - Residency.is_idle() is False: the self's activities and her friend's (personality/budget.py), document batch jobs,
    the chat-topic model pass, the forge watcher, pick-up, a fine-tuning lease all see a busy machine;
  - the scheduler's system jobs (backup, document index refresh / upgrade...) and the user's own scheduled tasks are
    not started (they stay due and run once the mode ends).
The turns themselves (and their post-turn work: title, memory, summary) are what the bench measures: never held.
"""

from __future__ import annotations

import os
import time

ENV = "CARLEGID_QUIET_BENCH"
DEFAULT_TTL_S = 1800.0
MAX_TTL_S = 12 * 3600.0

_state: dict = {"label": "", "since": 0.0, "until": 0.0, "deferred": {}}


def env_on() -> bool:
    return os.environ.get(ENV, "").strip().lower() in ("1", "true", "yes", "on")


def active(now: float | None = None) -> bool:
    return env_on() or (time.time() if now is None else now) < _state["until"]


def hold(label: str = "bench", ttl_s: float = DEFAULT_TTL_S, now: float | None = None) -> dict:
    """On (or renewed) until now + ttl_s; a renewal keeps the start and the counts."""
    now = time.time() if now is None else now
    if not active(now):
        _state.update(since=now, deferred={})
    _state.update(label=str(label or "bench")[:80], until=now + max(1.0, min(MAX_TTL_S, float(ttl_s))))
    return state(now)


def release(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    _state["until"] = 0.0
    return {**state(now), "ended": now}


def deferred(kind: str) -> None:
    counts = _state["deferred"]
    counts[kind] = counts.get(kind, 0) + 1


def state(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    on = active(now)
    return {"on": on, "env": env_on(), "label": _state["label"] if on else "", "since": _state["since"] or None,
            "until": _state["until"] or None, "deferred": dict(_state["deferred"])}


__all__ = ["ENV", "DEFAULT_TTL_S", "active", "hold", "release", "deferred", "state"]
