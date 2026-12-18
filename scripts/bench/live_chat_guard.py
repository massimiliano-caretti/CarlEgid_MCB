"""
The owner's GPU rule for the long benches (decisions of 2026-12-01): they run on a STAGING engine (its own data, ports
8783-8785), never while someone chats on the live CarlEgid, and they yield when a chat starts there.

    guard = LiveChatGuard(staging=ENGINE).start()     # a thread polls the live engine every POLL_S seconds
    guard.wait_idle()                                 # before each run: blocks while a live chat runs (a recorded pause)
    guard.run_started()
    ...one run...
    state = guard.run_ended()                         # {"contended": a live chat ran meanwhile, "yielded": ...}
    row = guard.measure(lambda: one_run(), httpx.HTTPError)   # the three calls above, rerun until no live chat overlaps
    guard.close(); guard.summary()                    # {"pauses", "paused_s", "yields", "contended_runs", "discarded"}

While a run is in progress and a live chat starts, the guard stops the STAGING engine's running turns (POST
/api/chat-active/all/stop, the owner route, from this computer with no session) so the GPU goes to the live chat
within about POLL_S seconds: that run is "yielded" and the bench discards or reruns it, never counts it as a failure.
A run with no staging turn to stop (the minimal loop or --raw talk to Ollama directly) cannot give the GPU back
before its current call ends: it is "contended", and it too is discarded or rerun, never counted.

The owner's pause of the trials (scripts/trials/pause.py) counts as a live chat: the trials runner names its control
file in CARLEGID_TRIALS_PAUSE_FILE for its GPU trials, and while that file exists live_chats() reports OWNER_PAUSE, so
a bench waits and yields exactly as for the owner's chat (unset, as everywhere else, nothing changes).

The live engine (CARLEGID_LIVE_ENGINE, default https://127.0.0.1:8780, then plain http) is only READ: GET
/api/chat-active/all. Not answering = not running = nobody chats there; CARLEGID_LIVE_ENGINE=off = no live app (the
tests). A bench pointed at the live engine itself
would write chats into the owner's data: live_engine_problem() says so before any run, and the guard never stops a
turn on it.
"""

from __future__ import annotations

import json
import os
import signal
import ssl
import threading
import time
import urllib.request
from datetime import datetime
from typing import Callable
from urllib.parse import urlsplit

POLL_S = 10.0
LIVE_PORTS = (8780, 8781)                 # the live engine and its interface (CLAUDE.md); staging is 8783-8785
ACTIVE = "/api/chat-active/all"
STOP = "/api/chat-active/all/stop"
PAUSE_ENV = "CARLEGID_TRIALS_PAUSE_FILE"  # scripts/trials/owner_pause.py: set by the trials runner only
OWNER_PAUSE = "paused-by-the-owner"


def owner_paused() -> bool:
    """The trials runner's control file exists: the owner paused the trials (pause.py)."""
    path = os.environ.get(PAUSE_ENV, "")
    return bool(path) and os.path.exists(path)


def live_bases() -> list[str]:
    """Where the live engine answers; [] with CARLEGID_LIVE_ENGINE=off (no live app to yield to: the tests)."""
    named = os.environ.get("CARLEGID_LIVE_ENGINE", "").rstrip("/")
    if named == "off":
        return []
    return [named] if named else ["https://127.0.0.1:8780", "http://127.0.0.1:8780"]


def _request(url: str, method: str = "GET", timeout: float = 5.0) -> dict:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE           # CarlEgid's own self-signed certificate, loopback only
    data = b"{}" if method == "POST" else None
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout, context=context) as answer:
        found = json.loads(answer.read().decode("utf-8") or "{}")
    return found if isinstance(found, dict) else {}


def live_chats(bases: list[str] | None = None, get: Callable[[str], dict] = _request) -> list[str]:
    """The live engine's chats with a turn running ([] when it does not answer: nobody chats there); the owner's
    pause of the trials counts as one."""
    if owner_paused():
        return [OWNER_PAUSE]
    for base in live_bases() if bases is None else bases:
        try:
            return [str(item) for item in get(base + ACTIVE).get("conversation_ids") or []]
        except (OSError, ValueError):
            continue                               # https to a plain engine fails at once: try the next base
    return []


def _port(url: str) -> int | None:
    try:
        parts = urlsplit(url)
        return parts.port or {"https": 443, "http": 80}.get(parts.scheme)
    except ValueError:
        return None


def live_engine_problem(engine: str) -> str:
    """'' when `engine` is not the owner's live engine; else why a bench that writes chats must not use it."""
    live = {_port(base) for base in live_bases()} | set(LIVE_PORTS)
    host = (urlsplit(engine).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1") and _port(engine) in live:
        return (f"{engine} is the live CarlEgid: this bench writes chats, files and tasks. Point CARLEGID_ENGINE "
                "(or --engine) at a staging engine (ports 8783-8785), or pass --allow-live to write into the live data.")
    return ""


def bench_guard(base: str, off: bool = False) -> LiveChatGuard | NoGuard:
    """The guard of a bench whose engine is `base` ("" = no engine: the minimal loop or --raw talk to Ollama, which the
    live CarlEgid shares). A NoGuard (it never waits, adds nothing to a row) when `off` (grading another tool's
    answers uses no model), with no live app (CARLEGID_LIVE_ENGINE=off), or on the live engine itself: there the
    bench's own turns are live chats, and it keeps the rules of a run on the live app (quiet mode, the owner's go)."""
    if off or not live_bases() or (base and live_engine_problem(base)):
        return NoGuard()
    return LiveChatGuard(staging=base).start()


def rerun_yielded(numbers, results: list[dict], most: int = 3):
    """(attempt, rerun) for each attempt number; the same attempt again, at most `most` times, while the row the bench
    appended to `results` for it was yielded to a live chat (rerun 1, 2...: the bench keeps each try's folder apart).
    An attempt yielded `most` times more stays skipped."""
    for number in numbers:
        for rerun in range(most + 1):
            yield number, rerun
            if not (results and results[-1].get("live_yielded")):
                break


def stop_on_sigterm() -> None:
    """SIGTERM ends the bench like Ctrl+C: its `finally` blocks delete the temporary chats and the partial results
    are recorded."""
    def interrupt(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)


class LiveChatGuard:
    def __init__(self, staging: str = "", poll_s: float = POLL_S, chats: Callable[[], list[str]] = live_chats,
                 stop: Callable[[str], dict] | None = None, sleep: Callable[[float], None] = time.sleep,
                 log: Callable[[str], None] = lambda text: print(text, flush=True)):
        self.staging = "" if not staging or live_engine_problem(staging) else staging.rstrip("/")
        self.poll_s, self.chats, self.sleep, self.log = poll_s, chats, sleep, log
        self.stop = stop or (lambda base: _request(base + STOP, "POST", timeout=30))
        self.pauses: list[dict] = []
        self.yields = self.contended_runs = self.discarded = 0
        self._lock, self._done = threading.Lock(), threading.Event()
        self._in_run = self._contended = self._yielded = False
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ the watch
    def start(self) -> LiveChatGuard:
        self._thread = threading.Thread(target=self._watch, name="live-chat-guard", daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        self._done.set()

    def _watch(self) -> None:
        while not self._done.wait(self.poll_s):
            self.check()

    def check(self) -> bool:
        """One look at the live engine (the thread's step; callable directly in tests). True = a live chat runs."""
        active = bool(self.chats())
        with self._lock:
            if not (active and self._in_run):
                return active
            self._contended = True
            if self._yielded or not self.staging:
                return active
            self._yielded = True
        try:
            stopped = self.stop(self.staging).get("conversation_ids") or []
            self.yields += 1
            self.log(f"live chat started: stopped {len(stopped)} staging turn(s), this run is yielded")
        except (OSError, ValueError) as exc:
            self.log(f"live chat started: the staging turns could not be stopped ({exc})")
        return active

    # ------------------------------------------------------------------ the bench's calls
    def wait_idle(self) -> float:
        """Blocks while a live chat runs; the pause is recorded. Returns its seconds (0 = nobody chatted)."""
        if not self.chats():
            return 0.0
        started, at = time.monotonic(), datetime.now().isoformat(timespec="seconds")
        self.log("a chat is running on the live CarlEgid: waiting (the GPU is the owner's)")
        while self.chats():
            self.sleep(self.poll_s)
        seconds = round(time.monotonic() - started, 1)
        self.pauses.append({"at": at, "seconds": seconds})
        self.log(f"live chat over after {seconds} s: going on")
        return seconds

    def run_started(self) -> None:
        with self._lock:
            self._in_run, self._contended, self._yielded = True, False, False

    def run_ended(self) -> dict:
        self.check()                                  # a chat that started since the last poll counts too
        with self._lock:
            self._in_run = False
            state = {"contended": self._contended, "yielded": self._yielded}
        self.contended_runs += state["contended"]
        return state

    def measure(self, call: Callable[[], object], errors: tuple = ()) -> object:
        """call() for one run that no live chat overlapped: a contended run (or one that raised one of `errors` while
        contended, as a stopped turn may) is discarded and called again after the live chat."""
        while True:
            self.wait_idle()
            self.run_started()
            try:
                result = call()
            except errors:
                if not self.run_ended()["contended"]:
                    raise
            else:
                if not self.run_ended()["contended"]:
                    return result
            self.discarded += 1
            self.log("this run overlapped a live chat: discarded, run again")

    # ------------------------------------------------------------------ the coding bench and the eval: one task / case
    def task_started(self) -> float:
        """Waits while a live chat runs, then opens the run. Returns the pause (seconds)."""
        pause = self.wait_idle()
        self.run_started()
        return pause

    def row_fields(self, pause: float) -> dict:
        """The fields a result row records. A task a live chat overlapped is skipped, never failed or counted: its
        staging turn was stopped (yielded), or, with nothing to stop (the minimal loop, --raw), it shared the GPU with
        the live chat, so its pass / fail and its time mean nothing and the arms of an A/B stay comparable. Rerun it."""
        state = self.run_ended()
        fields = {"live_pause_s": pause, "live_contended": state["contended"]}
        if state["contended"]:
            fields["live_yielded"] = True
            fields["skipped"] = ("yielded to a live chat (its staging turn was stopped)" if state["yielded"] else
                                 "a live chat ran meanwhile (it shared the GPU)") + ": run again"
        return fields

    def summary(self) -> dict:
        return {"pauses": len(self.pauses), "paused_s": round(sum(p["seconds"] for p in self.pauses), 1),
                "yields": self.yields, "contended_runs": self.contended_runs, "discarded": self.discarded}


class NoGuard:
    """The guard of a bench with no live app to yield to: the same calls; none waits or adds a field to a row."""
    def start(self) -> NoGuard:
        return self

    def wait_idle(self) -> float:
        return 0.0

    def run_started(self) -> None:
        pass

    def run_ended(self) -> dict:
        return {"contended": False, "yielded": False}

    def task_started(self) -> float:
        return 0.0

    def row_fields(self, pause: float) -> dict:
        return {}

    def measure(self, call: Callable[[], object], errors: tuple = ()) -> object:
        return call()

    def close(self) -> None:
        pass

    def summary(self) -> None:
        return None
