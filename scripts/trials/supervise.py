"""
The clock of the trials (scripts/trials/run_all.py): each trial is one child process with its own cap of TRIAL time,
the run has one budget of trial time (5 hours), and time while the owner uses the GPU is not counted.

GPU busy: the same rule the training benches wait on (scripts/training/lora_backend_bench.py busy_reason: a chat turn
running on the live CarlEgid, /api/chat-active/all on 8780, or ComfyUI busy on the card). The heat ladder is left to
each bench's own guard (bench_pc51 cools before each variant, the training worker has its thermal guard), so the
limit given to busy_reason is out of reach.

While the GPU is busy, a GPU trial is paused, in one of three ways (Trial.pause in trial_plan.py):
  freeze   the child's process group gets SIGSTOP, then SIGCONT when the GPU is free (its GPU work is its own)
  yield    the staging engine's running turns are stopped (POST /api/chat-active/all/stop, live_chat_guard.py's
           yield), then the group is frozen as above: the work in flight counts as contended
  self     the trial pauses itself (its wrapper stops / resumes its run, or the bench's LiveChatGuard waits); the
           supervisor only stops the clock
In every mode the paused time is left out of the trial's cap and of the run's budget. A cap reached (or the run's
budget spent) stops the child cleanly: SIGCONT, SIGTERM to its group, GRACE_S, then SIGKILL.

Everything with a clock, a detector or a process is passed in: the tests use fakes (no GPU, no process, no waiting).
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
POLL_S = 15.0
GRACE_S = 30.0
MAX_PAUSE_S = 3 * 3600.0          # one pause longer than this stops the trial (and the run): the GPU stays taken
OUT_OF_REACH_C = 10_000           # busy_reason's heat limit, never reached: heat is the benches' own business

Detector = Callable[[], str]      # '' = the GPU is free, else why it is not


def gpu_busy_reason() -> str:
    """lora_backend_bench.busy_reason without its heat rule: a chat on the live CarlEgid, or ComfyUI on the card."""
    if str(SCRIPTS / "training") not in sys.path:
        sys.path.insert(0, str(SCRIPTS / "training"))
    from lora_backend_bench import busy_reason
    return busy_reason(OUT_OF_REACH_C)


def yield_staging(engine: str) -> int:
    """The staging engine's running turns stopped (the live chat guard's yield); how many."""
    if str(SCRIPTS / "bench") not in sys.path:
        sys.path.insert(0, str(SCRIPTS / "bench"))
    from live_chat_guard import STOP, _request, live_engine_problem
    if not engine or live_engine_problem(engine):
        return 0                                            # never a turn of the live CarlEgid
    try:
        return len(_request(engine.rstrip("/") + STOP, "POST", timeout=30).get("conversation_ids") or [])
    except (OSError, ValueError):
        return 0


OLLAMA = "http://127.0.0.1:11434"


def _ollama(path: str, body: dict | None = None, base: str = OLLAMA, timeout: float = 60) -> dict:
    import urllib.request

    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read() or b"{}")


def free_ollama_gpu(log=print, call=_ollama) -> list[str]:
    """Before a GPU trial: every model Ollama holds is unloaded (keep_alive 0), whoever loaded it; nothing is stopped
    and the next request of its program loads it again. Live 2026-12-12: another application's qwen3.5:4b (4.5 GB)
    stayed in the card, and the guided training (2.3 GB usable of 8) and Z-Image (0.8 GB free) were not measured.
    The names unloaded ([] = none, or Ollama not reachable)."""
    try:
        loaded = [str(m.get("name") or m.get("model") or "") for m in call("/api/ps").get("models") or []]
    except (OSError, ValueError):
        return []
    done = []
    for name in [n for n in loaded if n]:
        try:
            call("/api/generate", {"model": name, "keep_alive": 0})
            done.append(name)
        except (OSError, ValueError) as exc:
            log(f"could not unload {name} from Ollama: {exc}")
    if done:
        log(f"Ollama models unloaded before the GPU trial: {', '.join(done)}")
    return done


# --------------------------------------------------------------------------- #
# The run's budget (shared by the GPU lane and the CPU lane)
# --------------------------------------------------------------------------- #

class Budget:
    """Trial time of the whole run: wall time since start minus the GPU lane's pauses, plus what a --resume found
    already spent in the folder."""

    def __init__(self, cap_s: float, clock: Callable[[], float] = time.monotonic, spent_s: float = 0.0):
        self.cap_s, self.clock, self.spent_before = cap_s, clock, spent_s
        self.started = clock()
        self.paused_s = 0.0
        self._lock = threading.Lock()

    def add_pause(self, seconds: float) -> None:
        with self._lock:
            self.paused_s += seconds

    def used(self, open_pause: float = 0.0) -> float:
        with self._lock:
            return self.spent_before + self.clock() - self.started - self.paused_s - open_pause

    def left(self, open_pause: float = 0.0) -> float:
        return self.cap_s - self.used(open_pause)


# --------------------------------------------------------------------------- #
# A child process
# --------------------------------------------------------------------------- #

class Child:
    """A real child in its own process group (signals reach its children too)."""

    def __init__(self, command: list[str], env: dict, cwd: Path, log: Path):
        log.parent.mkdir(parents=True, exist_ok=True)
        self._log = log.open("a", encoding="utf-8")
        self._log.write(f"$ {' '.join(command)}\n")
        self._log.flush()
        self.process = subprocess.Popen(command, cwd=str(cwd), env=env, stdout=self._log, stderr=subprocess.STDOUT,
                                        stdin=subprocess.DEVNULL, start_new_session=True)

    def poll(self) -> int | None:
        code = self.process.poll()
        if code is not None and not self._log.closed:
            self._log.close()
        return code

    def signal(self, sig: int) -> None:
        try:
            os.killpg(self.process.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def wait(self, timeout: float) -> int | None:
        try:
            return self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None


Spawn = Callable[[list, dict, Path, Path], "Child"]


@dataclass
class Outcome:
    exit_code: int | None = None
    active_s: float = 0.0
    paused_s: float = 0.0
    pauses: list[dict] = field(default_factory=list)
    stopped: str = ""          # '' its end; "cap" its own cap; "budget" the run's 5 h; "pause" too long; "interrupted"
    yielded: int = 0                    # staging turns stopped by a yield pause

    def as_dict(self) -> dict:
        return {"exit_code": self.exit_code, "active_s": round(self.active_s, 1), "paused_s": round(self.paused_s, 1),
                "pauses": self.pauses, "stopped": self.stopped, "yielded": self.yielded}


@dataclass
class Supervisor:
    budget: Budget
    detector: Detector = gpu_busy_reason
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    spawn: Spawn = Child
    yielder: Callable[[str], int] = yield_staging
    poll_s: float = POLL_S
    grace_s: float = GRACE_S
    max_pause_s: float = MAX_PAUSE_S
    log: Callable[[str], None] = lambda text: print(text, flush=True)
    abort: threading.Event = field(default_factory=threading.Event)     # set: the running child is stopped
    free: Callable[..., object] | None = None    # free_ollama_gpu in a real run: before each GPU trial

    def wait_free(self, counts_in_budget: bool = False) -> float:
        """Before a GPU trial: waits while the GPU is busy. The wait is a pause of the run (not trial time), unless
        `counts_in_budget`. Returns the seconds waited (-1 when it gave up after max_pause_s)."""
        if self.free is not None:
            self.free(self.log)
        reason = self.detector()
        if not reason:
            return 0.0
        started = self.clock()
        self.log(f"waiting before the next trial: {reason}")
        while reason:
            if self.clock() - started >= self.max_pause_s:
                self._close_pause(started, counts_in_budget)
                return -1.0
            self.sleep(self.poll_s)
            reason = self.detector()
        return self._close_pause(started, counts_in_budget)

    def _close_pause(self, started: float, counts_in_budget: bool) -> float:
        seconds = self.clock() - started
        if not counts_in_budget:
            self.budget.add_pause(seconds)
        return seconds

    def run(self, command: list[str], env: dict, cwd: Path, log: Path, cap_s: float, pause: str = "freeze",
            engine: str = "", gpu: bool = True) -> Outcome:
        """The child to its end, its cap or the run's budget, paused while the GPU is busy (GPU trials only)."""
        out = Outcome()
        child = self.spawn(command, env, cwd, log)
        try:
            return self._watch(child, out, cap_s, pause, engine, gpu)
        except BaseException:                       # Ctrl+C / SIGTERM: the child never outlives the runner
            out.stopped = "interrupted"
            self._stop(child)
            raise

    def _watch(self, child, out: Outcome, cap_s: float, pause: str, engine: str, gpu: bool) -> Outcome:
        started = self.clock()
        paused_since: float | None = None
        reason = ""
        while True:
            code = child.poll()
            now = self.clock()
            open_pause = now - paused_since if paused_since is not None else 0.0
            out.active_s = now - started - out.paused_s - open_pause
            if code is not None:
                if paused_since is not None:
                    self._resume(child, pause, out, paused_since, now, reason, gpu)
                out.exit_code = code
                return out
            stop = ("interrupted" if self.abort.is_set() else
                    "budget" if self.budget.left(open_pause if gpu else 0.0) <= 0 else
                    "cap" if out.active_s >= cap_s else
                    "pause" if paused_since is not None and open_pause >= self.max_pause_s else "")
            if stop:
                if paused_since is not None:
                    self._resume(child, pause, out, paused_since, now, reason, gpu)
                out.stopped = stop
                out.exit_code = self._stop(child)
                return out
            if gpu:
                busy = self.detector()
                if busy and paused_since is None:
                    paused_since, reason = now, busy
                    self.log(f"GPU busy ({busy}): the trial pauses ({pause})")
                    if pause == "yield":
                        out.yielded += self.yielder(engine)
                    if pause in ("freeze", "yield"):
                        child.signal(signal.SIGSTOP)
                elif not busy and paused_since is not None:
                    self._resume(child, pause, out, paused_since, now, reason, gpu)
                    paused_since = None
                    self.log("GPU free again: the trial goes on")
            self.sleep(self.poll_s)

    def _resume(self, child, pause: str, out: Outcome, since: float, now: float, reason: str, gpu: bool) -> None:
        if pause in ("freeze", "yield"):
            child.signal(signal.SIGCONT)
        out.paused_s += now - since
        out.pauses.append({"after_s": round(out.active_s, 1), "seconds": round(now - since, 1), "reason": reason})
        if gpu:
            self.budget.add_pause(now - since)

    def _stop(self, child) -> int | None:
        child.signal(signal.SIGCONT)
        child.signal(signal.SIGTERM)
        code = child.wait(self.grace_s)
        if code is None:
            child.signal(signal.SIGKILL)
            code = child.wait(self.grace_s)
        return code
