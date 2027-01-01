"""
DESK-10: the voice's hold on a chat's desktop actions. Imported by the desktop voice path only (voice_control.py);
the desktop session (session.run_step) looks for this module in sys.modules and never imports it: with the voice off
nothing here exists and every step runs exactly as before.

  pause()       the owner started talking (barge-in): from now on no step of the chat's desktop session sends input
                (run_step waits here before observing and again right before its input; its target is identified
                again after the wait). An input already being sent finishes (one click or key: milliseconds; a long
                typing: its own length); quiesce() measures when the last one ended
  resume()      "continua", an empty or echoed utterance: the waiting steps go on (their targets checked again)
  supersede()   a new goal or a correction: every waiting or later step of the OLD turn is refused ("the owner changed
                the goal"), nothing of the old plan is sent; clear() once the old turn has ended, before the new one
  the stop      "fermati" is not a hold: it is the desktop's priority stop (session.stop_chat("voice"), stop.py)

Guida and Simulazione never send input, so a hold changes nothing for them but the waiting.
"""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field

RUNNING, PAUSED, SUPERSEDED = "running", "paused", "superseded"
POLL_S = 0.005                         # a waiting step looks at the hold this often
QUIESCE_LIMIT_S = 10.0
SUPERSEDED_WHY = "the owner changed the goal by voice: this step of the old plan was dropped, nothing was sent"


@dataclass
class Hold:
    chat_id: str
    state: str = RUNNING
    reason: str = ""
    since_ns: int = 0
    held_steps: int = 0                # steps that waited here while paused
    dropped_steps: int = 0             # steps refused after a supersede
    history: list = field(default_factory=list)


_HOLDS: dict[str, Hold] = {}
_LOCK = threading.Lock()


def hold_for(chat_id: str) -> Hold:
    with _LOCK:
        hold = _HOLDS.get(chat_id)
        if hold is None:
            hold = _HOLDS[chat_id] = Hold(chat_id)
        return hold


def state(chat_id: str) -> str:
    hold = _HOLDS.get(chat_id)
    return hold.state if hold is not None else RUNNING


def _set(chat_id: str, new: str, reason: str) -> Hold:
    hold = hold_for(chat_id)
    with _LOCK:
        if hold.state == SUPERSEDED and new == PAUSED:
            return hold                # a supersede stays until the old turn ended (clear)
        hold.state, hold.reason, hold.since_ns = new, reason, time.monotonic_ns()
        hold.history.append((new, reason, hold.since_ns))
        del hold.history[:-20]
    _journal(chat_id, f"voice_{new}", reason)
    return hold


def pause(chat_id: str, reason: str = "the owner is talking") -> Hold:
    return _set(chat_id, PAUSED, reason)


def resume(chat_id: str, reason: str = "resumed by voice") -> Hold:
    hold = hold_for(chat_id)
    return _set(chat_id, RUNNING, reason) if hold.state == PAUSED else hold


def supersede(chat_id: str, reason: str = "a new goal by voice") -> Hold:
    return _set(chat_id, SUPERSEDED, reason)


def clear(chat_id: str, reason: str = "the old turn ended") -> Hold:
    return _set(chat_id, RUNNING, reason)


def forget(chat_id: str | None = None) -> None:
    with _LOCK:
        if chat_id is None:
            _HOLDS.clear()
        else:
            _HOLDS.pop(chat_id, None)


def _session(chat_id: str):
    import sys

    desk = sys.modules.get("engine.tools.desktop.session")
    return getattr(desk, "_SESSIONS", {}).get(chat_id) if desk is not None else None


def _journal(chat_id: str, kind: str, reason: str) -> None:
    session = _session(chat_id)
    if session is not None and getattr(session, "state", "") == "active":
        try:
            session.journal.write(kind, False, reason=reason[:160])
        except Exception:                  # the journal never keeps the hold from working
            pass


async def wait(session) -> None:
    """Called by session.run_step: returns at once while running; waits while paused (the session's stop, expiry
    or end still end it); raises SessionEnded once superseded."""
    hold = _HOLDS.get(session.owner.chat_id)
    if hold is None or hold.state == RUNNING:
        return
    from engine.tools.desktop.session import SessionEnded

    if hold.state == PAUSED:
        hold.held_steps += 1
    while hold.state == PAUSED:
        session.check_alive()
        if session.switch.tripped is not None:
            raise SessionEnded(session._stop_words())
        await asyncio.sleep(POLL_S)
    if hold.state == SUPERSEDED:
        hold.dropped_steps += 1
        raise SessionEnded(SUPERSEDED_WHY)
    session.check_alive()


def inputs_in_flight(chat_id: str) -> int:
    """Input dispatches of the chat's session still running: the stop switch's tracked tasks of a step's execute
    phase (run_step tracks a model wait or a pending card too: those send nothing and are not counted)."""
    session = _session(chat_id)
    switch = getattr(session, "switch", None)
    tasks = getattr(switch, "_tasks", None) or ()
    return sum(1 for task in list(tasks)
               if not task.done() and getattr(task.get_coro(), "__name__", "") == "execute")


async def quiesce(chat_id: str, since_ns: int, limit_s: float = QUIESCE_LIMIT_S) -> float:
    """Milliseconds from since_ns until no input of the chat's session is being sent (the real pause)."""
    deadline = time.monotonic() + limit_s
    while inputs_in_flight(chat_id) and time.monotonic() < deadline:
        await asyncio.sleep(0.001)
    return round((time.monotonic_ns() - since_ns) / 1e6, 3)


__all__ = ["PAUSED", "RUNNING", "SUPERSEDED", "SUPERSEDED_WHY", "clear", "forget", "hold_for", "pause", "quiesce",
           "resume", "state", "supersede", "wait"]
