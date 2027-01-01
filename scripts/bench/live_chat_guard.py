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

Daytime runs (the coding bench against OpenHands, docs/BENCH_OPENHANDS.md): the same Ollama and GPU serve the
owner's chats and other programs too, so a bench may watch more than the live chats. bench_guard(..., ollama=URL,
quiet_s=QUIET_S) makes the guard's activity foreign_activity(): the live chats plus every other program with a request
in that Ollama (engine/llm/residency/ollama_clients.foreign_requests; the processes serving the bench's own engine
port are the bench's, not foreign). Before each task the guard then waits until nothing was seen for quiet_s seconds
(the wait is a recorded pause, never part of a task's budget); a task anything overlapped is "disturbed": run again
DISTURBED_RERUNS time(s), and disturbed again it is NOT_MEASURED (row_fields(..., last_try=True)): never a failure,
never a pass. superseded() tells the attempts that ran again: kept in the raw rows, never counted.

The live engine (CARLEGID_LIVE_ENGINE, default https://127.0.0.1:8780, then plain http) is only READ: GET
/api/chat-active/all. Not answering = not running = nobody chats there; CARLEGID_LIVE_ENGINE=off = no live app and no
guard at all (the tests). A bench pointed at the live engine itself
would write chats into the owner's data: live_engine_problem() says so before any run, and the guard never stops a
turn on it.
"""

from __future__ import annotations

import json
import os
import signal
import ssl
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urlsplit

POLL_S = 10.0
LIVE_PORTS = (8780, 8781)                 # the live engine and its interface (CLAUDE.md); staging is 8783-8785
STAGING_PORTS = (8783, 8784, 8785)        # the benches' and trials' own staging engines (CLAUDE.md): never foreign
CONFIRM_S = 2.0                           # a request to Ollama counts only when it is still there this much later:
                                          # a quick look (/api/ps, /api/tags) is no load, a generation lasts
ACTIVE = "/api/chat-active/all"
QUIET = "/api/bench/quiet"                # the live engine's quiet benchmark mode (owner only: this computer)
STOP = "/api/chat-active/all/stop"
PAUSE_ENV = "CARLEGID_TRIALS_PAUSE_FILE"  # scripts/trials/owner_pause.py: set by the trials runner only
OWNER_PAUSE = "paused-by-the-owner"
QUIET_S = 60.0                            # daytime benches: the quiet wanted after the last foreign activity
DAYTIME_POLL_S = 5.0                      # daytime benches: how often a running task looks (a GET, a process read)
DISTURBED_RERUNS = 1                      # a disturbed task runs again once; disturbed again it is not measured
NOT_MEASURED = "not measured (disturbed)"
SEEN_MAX = 5                              # the distinct activities a row names


def owner_paused() -> bool:
    """The trials runner's control file exists: the owner paused the trials (pause.py)."""
    path = os.environ.get(PAUSE_ENV, "")
    return bool(path) and os.path.exists(path)


_answered: list[str] = []          # the base that answered last: asked first, so that a plain-http engine does not log an
#                                    "Invalid HTTP request" (the https attempt) at every poll of a trial


def _ask(bases: list[str] | None, path: str, get: Callable[[str], dict]) -> dict | None:
    """The first answer of the live engine's bases, the one that answered last first; None when none answers."""
    listed = live_bases() if bases is None else bases
    for base in sorted(listed, key=lambda item: item not in _answered):
        try:
            found = get(base + path)
        except (OSError, ValueError):
            continue                               # https to a plain engine fails at once: try the next base
        _answered[:] = [base]
        return found
    return None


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
    return [str(item) for item in (_ask(bases, ACTIVE, get) or {}).get("conversation_ids") or []]


def live_quiet(bases: list[str] | None = None, get: Callable[[str], dict] = _request) -> bool:
    """The live engine holds its quiet benchmark mode (engine/llm/residency/quiet.py: no background model work of its
    own); False when it does not answer."""
    return bool((_ask(bases, QUIET, get) or {}).get("on"))


def chat_labels(ids: Iterable[str]) -> list[str]:
    """live_chats()' ids as the activity they are (the owner's pause of the trials is not a chat)."""
    return ["the owner's pause of the trials" if item == OWNER_PAUSE else f"chat {item} on the live CarlEgid"
            for item in ids]


def _foreign_requests(url: str) -> list | None:
    """engine/llm/residency/ollama_clients.foreign_requests, imported on first use (scripts only)."""
    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)
    from engine.llm.residency.ollama_clients import foreign_requests
    return foreign_requests(url)


def port_owners(ports: Iterable[int]) -> set[int]:
    """The processes listening on `ports` here and all their descendants (a staging engine runs in a session of its
    own: it is no child of the bench that asks it). Empty when the process table cannot be read."""
    wanted = {port for port in ports if port}
    if not wanted:
        return set()
    try:
        import psutil

        found = {item.pid for item in psutil.net_connections(kind="tcp") if item.pid and item.laddr
                 and item.laddr.port in wanted and item.status == psutil.CONN_LISTEN}
        for pid in list(found):
            try:
                found |= {child.pid for child in psutil.Process(pid).children(recursive=True)}
            except psutil.Error:
                continue
        return found
    except Exception:                                   # noqa: BLE001 - no psutil, or access denied: nothing excluded
        return set()


def ollama_clients(url: str, own_ports: Iterable[int] = (), probe: Callable[[str], list | None] | None = None,
                   owners: Callable[[Iterable[int]], set[int]] = port_owners, confirm_s: float = CONFIRM_S,
                   sleep: Callable[[float], None] = time.sleep) -> list[str]:
    """Every other program with a request in the Ollama at `url` now, named ([] = quiet, or it cannot be told). The
    processes serving `own_ports` (the arm's own engine) are the bench's own work, never foreign. A program counts
    only when its request is still there `confirm_s` later (CONFIRM_S): another app's quick look at Ollama never
    stalls a bench (live 2026-12-23: the coding rematch waited 35 minutes for a 60-second quiet that never came)."""
    look = probe or _foreign_requests
    clients = look(url) if url else None
    if clients and confirm_s > 0:
        sleep(confirm_s)
        still = {client.pid for client in look(url) or []}
        clients = [client for client in clients if client.pid in still]
    if not clients:
        return []
    own = owners(tuple(own_ports)) if own_ports else set()
    return [f"{client.name} (pid {client.pid}) is asking Ollama something" for client in clients
            if client.pid not in own]


def foreign_activity(ollama: str = "", own_ports: Iterable[int] = (), chats: Callable[[], list[str]] | None = None,
                     clients: Callable[..., list[str]] = ollama_clients,
                     quiet: Callable[[], bool] | None = None) -> Callable[[], list[str]]:
    """The activity a daytime bench yields to, as one callable for LiveChatGuard: the live CarlEgid's chats (and the
    owner's pause of the trials), then the other programs asking `ollama` ("" = Ollama not watched). While the live
    CarlEgid holds its quiet benchmark mode, its own requests to Ollama are no activity: they are its look at the
    models, never background model work (the owner's turns there count as its chats). Live 2026-12-23: its quick
    looks, slowed while Ollama loaded the arm's model, stopped measured tasks. Two GETs and one read of the process
    table: no model call, nothing that loads the machine."""
    own = tuple(own_ports)

    def activity() -> list[str]:
        if not ollama:
            return chat_labels((chats or live_chats)())
        live = tuple(LIVE_PORTS) if (quiet or live_quiet)() else ()
        return [*chat_labels((chats or live_chats)()), *clients(ollama, own + live)]
    return activity


def superseded(row: dict) -> bool:
    """A disturbed attempt that ran again: kept in the raw rows, never counted (not even as not measured)."""
    return bool(row.get("live_yielded")) and not row.get("not_measured")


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


def bench_guard(base: str, off: bool = False, ollama: str = "", quiet_s: float = 0.0,
                poll_s: float = POLL_S, own_ports: Iterable[int] = ()) -> LiveChatGuard | NoGuard:
    """The guard of a bench whose engine is `base` ("" = no engine: the minimal loop or --raw talk to Ollama, which the
    live CarlEgid shares). A NoGuard (it never waits, adds nothing to a row) when `off` (grading another tool's
    answers uses no model), with no live app (CARLEGID_LIVE_ENGINE=off), or on the live engine itself: there the
    bench's own turns are live chats, and it keeps the rules of a run on the live app (quiet mode, the owner's go).
    `ollama` (a daytime bench): the other programs asking that Ollama count as activity too (the processes serving
    `base`'s port, and `own_ports`, are the bench's own); `quiet_s`: the quiet wanted before each task after the last
    activity."""
    if off or not live_bases() or (base and live_engine_problem(base)):
        return NoGuard()
    own = ((_port(base),) if base else ()) + tuple(own_ports)
    chats = foreign_activity(ollama, own) if ollama else live_chats
    return LiveChatGuard(staging=base, chats=chats, quiet_s=quiet_s, poll_s=poll_s).start()


def rerun_yielded(numbers, results: list[dict], most: int = 3):
    """(attempt, rerun) for each attempt number; the same attempt again, at most `most` times, while the row the bench
    appended to `results` for it was yielded to a live chat (rerun 1, 2...: the bench keeps each try's folder apart).
    An attempt yielded `most` times more stays skipped (the daytime benches: most=DISTURBED_RERUNS, and the last try
    is recorded NOT_MEASURED: rerun == most is row_fields' last_try)."""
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
    """`chats` is the activity the bench yields to: live_chats (the live CarlEgid's chats), or foreign_activity() for
    a daytime bench (those plus the other programs asking Ollama); each call returns what is active now ([] = quiet).
    `quiet_s`: wait_idle() returns only after `quiet_s` seconds with nothing seen (0 = as soon as nothing is active)."""

    def __init__(self, staging: str = "", poll_s: float = POLL_S, chats: Callable[[], list[str]] = live_chats,
                 stop: Callable[[str], dict] | None = None, sleep: Callable[[float], None] = time.sleep,
                 log: Callable[[str], None] = lambda text: print(text, flush=True), quiet_s: float = 0.0,
                 clock: Callable[[], float] = time.monotonic):
        self.staging = "" if not staging or live_engine_problem(staging) else staging.rstrip("/")
        self.poll_s, self.chats, self.sleep, self.log = poll_s, chats, sleep, log
        self.quiet_s, self.clock = max(0.0, quiet_s), clock
        self.stop = stop or (lambda base: _request(base + STOP, "POST", timeout=30))
        self.pauses: list[dict] = []
        self.yields = self.contended_runs = self.discarded = 0
        self._lock, self._done = threading.Lock(), threading.Event()
        self._in_run = self._contended = self._yielded = False
        self._last_active: float | None = None          # when activity was last seen (the quiet counts from there)
        self._seen: list[str] = []                       # what overlapped the open run (at most SEEN_MAX, distinct)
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

    def _look(self) -> list[str]:
        """One reading of the activity; remembers when something was last active."""
        found = list(self.chats() or [])
        if found:
            with self._lock:
                self._last_active = self.clock()
        return found

    def check(self) -> bool:
        """One look at the activity (the thread's step; callable directly in tests). True = something is active."""
        found = self._look()
        active = bool(found)
        with self._lock:
            if not (active and self._in_run):
                return active
            self._contended = True
            self._seen += [item for item in found if item not in self._seen][:max(0, SEEN_MAX - len(self._seen))]
            if self._yielded or not self.staging:
                return active
            self._yielded = True
        try:
            stopped = self.stop(self.staging).get("conversation_ids") or []
            self.yields += 1
            self.log(f"{found[0]}: stopped {len(stopped)} staging turn(s), this run is yielded")
        except (OSError, ValueError) as exc:
            self.log(f"{found[0]}: the staging turns could not be stopped ({exc})")
        return active

    @property
    def run_disturbed(self) -> bool:
        """The open run has been overlapped by some activity so far (a driver may stop it early: it will not count)."""
        with self._lock:
            return self._in_run and self._contended

    # ------------------------------------------------------------------ the bench's calls
    def _quiet_left(self, active: bool) -> float:
        """Seconds still to wait: a poll while something is active, else what is left of the quiet period."""
        if active:
            return self.poll_s or 1.0
        with self._lock:
            last = self._last_active
        return 0.0 if last is None else max(0.0, self.quiet_s - (self.clock() - last))

    def wait_idle(self) -> float:
        """Blocks while something is active, then until `quiet_s` passed since it was last seen; the pause is
        recorded (never part of a task's budget). Returns its seconds (0 = nothing to wait for)."""
        found = self._look()
        left = self._quiet_left(bool(found))
        if not left:
            return 0.0
        started, at = self.clock(), datetime.now().isoformat(timespec="seconds")
        seen = list(found)
        self.log(f"waiting: {', '.join(found[:3])}" if found else
                 f"waiting {round(left)} s more of quiet after the last activity")
        while left:
            self.sleep(min(self.poll_s, left) or left)
            found = self._look()
            seen += [item for item in found if item not in seen]
            left = self._quiet_left(bool(found))
        seconds = round(self.clock() - started, 1)
        self.pauses.append({"at": at, "seconds": seconds, "seen": seen[:SEEN_MAX]})
        self.log(f"quiet again after {seconds} s: going on")
        return seconds

    def run_started(self) -> None:
        with self._lock:
            self._in_run, self._contended, self._yielded, self._seen = True, False, False, []

    def run_ended(self) -> dict:
        self.check()                                  # activity that started since the last poll counts too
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
        """Waits while something is active (and for the quiet after it), then opens the run. Returns the pause (s)."""
        pause = self.wait_idle()
        self.run_started()
        return pause

    def row_fields(self, pause: float, last_try: bool = False) -> dict:
        """The fields a result row records. A task some activity overlapped is skipped, never failed or counted: its
        staging turn was stopped (yielded), or, with nothing to stop (the minimal loop, --raw, another tool), it
        shared the GPU, so its pass / fail and its time mean nothing and the arms of an A/B stay comparable. Rerun it;
        on its `last_try` it is recorded NOT_MEASURED ("not_measured": "disturbed")."""
        state = self.run_ended()
        fields: dict = {"live_pause_s": pause, "live_contended": state["contended"]}
        if state["contended"]:
            with self._lock:
                fields["disturbed_by"] = list(self._seen)
            why = ("yielded to a live chat or another program (its staging turn was stopped)" if state["yielded"] else
                   "a live chat or another program ran meanwhile (it shared the GPU)")
            fields["live_yielded"] = True
            fields["skipped"] = f"{NOT_MEASURED}: {why}" if last_try else f"{why}: run again"
            if last_try:
                fields["not_measured"] = "disturbed"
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

    def row_fields(self, pause: float, last_try: bool = False) -> dict:
        return {}

    @property
    def run_disturbed(self) -> bool:
        return False

    def measure(self, call: Callable[[], object], errors: tuple = ()) -> object:
        return call()

    def close(self) -> None:
        pass

    def summary(self) -> None:
        return None
