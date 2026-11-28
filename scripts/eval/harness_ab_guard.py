"""
The owner's rule for every long GPU run: nobody may be disturbed. The A/B starts only when no chat of any user has a
turn in progress (GET /api/chat-active/all); while it runs,
a chat that starts (any conversation but the A/B's own) stops the current run and pauses the A/B until every chat
is idle again, at most pause_max_s, then the A/B ends with its valid partial result.

The clocks: RealClock (monotonic seconds, real sleep) and VirtualClock (the dry run: sleeping and the fake runs
advance it, so a 3-hour budget is walked through in seconds).

The stricter guards of the long runs (docs/research/2026-11-26-learning-L0-plan.md section 4):
  quiet_for(600)   both endpoints empty for 10 minutes in a row before a run starts (any activity restarts the count)
  Watchdog         a thread polling every ~3 s while a call is in flight: a chat turn that starts cancels the call AT
                   ONCE (its abort callback closes the request); the row is asked again later
  HardCap          the hard 2 h cap, waiting included, from the run's start
  unload           the model unloaded at the end (keep_alive 0)
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Callable

POLL_S = 15.0
QUIET_S = 600.0
WATCH_POLL_S = 3.0
MAX_CAP_S = 7200.0


class RealClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds))


class VirtualClock:
    def __init__(self, start: float = 0.0):
        self.current = start

    def now(self) -> float:
        return self.current

    def sleep(self, seconds: float) -> None:
        self.current += max(0.0, seconds)

    advance = sleep


class ChatGuard:
    """Reads the two owner endpoints; own_ids are the A/B's own conversations (never counted as somebody's chat)."""

    def __init__(self, get_json: Callable[[str], object], clock, poll_s: float = POLL_S):
        self.get_json, self.clock, self.poll_s = get_json, clock, poll_s
        self.own_ids: set[str] = set()
        self._lock = threading.Lock()

    def _ids(self, path: str, key: str) -> list[str] | None:
        try:
            data = self.get_json(path)
        except Exception:                                       # the engine did not answer: treated as not idle
            return None
        if not isinstance(data, dict) or not isinstance(data.get(key), list):
            return None
        return [str((item.get("person") or item.get("id")) if isinstance(item, dict) else item) for item in data[key]]

    def foreign_chats(self) -> list[str] | None:
        """The conversations with a turn in progress that are not the A/B's (None = the engine did not answer)."""
        ids = self._ids("/api/chat-active/all", "conversation_ids")
        if ids is None:
            return None
        with self._lock:
            return [i for i in ids if i not in self.own_ids]

    def start_problems(self) -> list[str]:
        """Why the A/B may not start now ([] = it may)."""
        problems = []
        chats = self.foreign_chats()
        if chats is None:
            problems.append("the engine did not answer GET /api/chat-active/all (is CarlEgid running?)")
        elif chats:
            problems.append(f"{len(chats)} chat(s) have a turn in progress")
        return problems

    def busy(self) -> bool:
        chats = self.foreign_chats()
        return chats is None or bool(chats)

    def idle_now(self) -> bool:
        """No chat turn in progress (an engine that does not answer is never idle)."""
        return self.foreign_chats() == []

    def quiet_for(self, seconds: float = QUIET_S, max_wait_s: float = QUIET_S * 3,
                  say: Callable[[str], None] = print) -> float | None:
        """Seconds waited until the endpoint stayed empty for `seconds` in a row; None when max_wait_s passed first."""
        waited, quiet_since, told = 0.0, None, False
        while True:
            if self.idle_now():
                quiet_since = waited if quiet_since is None else quiet_since
                if waited - quiet_since >= seconds:
                    return waited
            else:
                if not told:
                    say(f"    not quiet: waiting for {seconds / 60:.0f} quiet minutes (at most {max_wait_s / 60:.0f})")
                    told = True
                quiet_since = None
            if waited >= max_wait_s:
                return None
            self.clock.sleep(self.poll_s)
            waited += self.poll_s

    def wait_idle(self, pause_max_s: float, say: Callable[[str], None] = print) -> float | None:
        """Seconds waited until every chat is idle; None when pause_max_s passed first (the A/B must end)."""
        waited = 0.0
        if not self.busy():
            return waited
        say(f"    a chat is in progress: the A/B pauses (at most {pause_max_s / 60:.0f} min)")
        while waited < pause_max_s:
            self.clock.sleep(self.poll_s)
            waited += self.poll_s
            if not self.busy():
                say(f"    every chat idle again after {waited:.0f} s: the A/B goes on")
                return waited
        return None


class IdleGuard:
    """The dry run's guard: idle always, except the scripted polls (1-based) that see a chat (a test of the pause)."""

    def __init__(self, clock, busy_at: tuple[int, ...] = (), poll_s: float = POLL_S):
        self.clock, self.busy_at, self.poll_s = clock, set(busy_at), poll_s
        self.own_ids: set[str] = set()
        self.polls = 0

    def start_problems(self) -> list[str]:
        return []

    def busy(self) -> bool:
        self.polls += 1
        return self.polls in self.busy_at

    def idle_now(self) -> bool:
        return not self.busy()

    wait_idle = ChatGuard.wait_idle
    quiet_for = ChatGuard.quiet_for


class Watchdog:
    """
    Polls busy() every poll_s on its own thread while a run is on. A poll that sees a chat sets `tripped` and calls the
    abort callback of the call in flight (watching(abort)), so the request ends at once, not at its end. The caller
    then raises its own "cancelled", waits for quiet and asks the row again. reset() clears it for the next call.
    """

    def __init__(self, busy: Callable[[], bool], poll_s: float = WATCH_POLL_S):
        self.busy, self.poll_s = busy, poll_s
        self.tripped = threading.Event()
        self._stop = threading.Event()
        self._abort: Callable[[], None] | None = None
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.polls = 0

    def start(self) -> "Watchdog":
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="lrn-watchdog", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.poll_s + 5)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.poll()
            self._stop.wait(self.poll_s)

    def poll(self) -> bool:
        """One check (the thread's, or a test's): True when it tripped now."""
        self.polls += 1
        try:
            busy = self.busy()
        except Exception:                                   # a failing check is treated as somebody's chat
            busy = True
        if not busy:
            return False
        self.tripped.set()
        with self._lock:
            abort = self._abort
        if abort is not None:
            try:
                abort()
            except Exception:                               # the request may already be closing
                pass
        return True

    @contextmanager
    def watching(self, abort: Callable[[], None]):
        """While the block runs, a trip calls abort(); a trip before it starts aborts it at once."""
        with self._lock:
            self._abort = abort
        if self.tripped.is_set():
            abort()
        try:
            yield self
        finally:
            with self._lock:
                self._abort = None

    def reset(self) -> None:
        self.tripped.clear()


class HardCap:
    """The run's hard cap from its start, waiting included (at most MAX_CAP_S: the owner's 2 h ceiling)."""

    def __init__(self, clock, seconds: float, limit_s: float = MAX_CAP_S):
        if seconds > limit_s:
            raise ValueError(f"the cap is at most {limit_s / 60:.0f} min, not {seconds / 60:.0f}")
        self.clock, self.seconds = clock, float(seconds)
        self.started = clock.now()

    def used(self) -> float:
        return self.clock.now() - self.started

    def remaining(self) -> float:
        return max(0.0, self.seconds - self.used())

    def allows(self, expected_s: float) -> bool:
        """True when a step expected to take expected_s still ends inside the cap."""
        return self.remaining() >= expected_s


def unload(post_json: Callable[[str, dict], object], model: str) -> bool:
    """The model unloaded from Ollama (POST /api/generate keep_alive 0); False when Ollama did not answer."""
    try:
        post_json("/api/generate", {"model": model, "keep_alive": 0})
        return True
    except Exception:
        return False
