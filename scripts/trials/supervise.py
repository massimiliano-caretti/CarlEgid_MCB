"""
The clock of the trials (scripts/trials/run_all.py): each trial is one child process with its own cap of TRIAL time,
the run has one budget of trial time (5 hours), and time while the owner uses the GPU is not counted.

GPU busy: the same rule the training benches wait on (scripts/training/lora_backend_bench.py busy_reason: a chat turn
running on the live CarlEgid, /api/chat-active/all on 8780, or ComfyUI busy on the card), then another program with a
request in Ollama now (foreign_ollama_reason). The heat ladder is left to each bench's own guard (bench_pc51 cools
before each variant, the training worker has its thermal guard), so the limit given to busy_reason is out of reach.
Live 2026-12-23 (08:15): another application loaded a 35B model in the shared Ollama and kept it busy; PERF-1c's
staging model waited behind it and three turns failed at 300 s, so the run measured nothing. A request of another
program now pauses the trial instead (the trial's own process tree and its staging engines on 8783-8785 excepted).

While the GPU is busy, a GPU trial is paused, in one of three ways (Trial.pause in trial_plan.py):
  freeze   the child's process group gets SIGSTOP, then SIGCONT when the GPU is free (its GPU work is its own)
  yield    the staging engine's running turns are stopped (POST /api/chat-active/all/stop, live_chat_guard.py's
           yield), then the group is frozen as above: the work in flight counts as contended
  self     the trial pauses itself (its wrapper stops / resumes its run, or the bench's LiveChatGuard waits); the
           supervisor only stops the clock
In every mode the paused time is left out of the trial's cap and of the run's budget. A cap reached (or the run's
budget spent) stops the child cleanly: SIGCONT, SIGTERM to its group, GRACE_S, then SIGKILL.

The owner's manual pause (scripts/trials/pause.py, owner_pause.py; `control` reads its file at every poll):
  pause     the same pause as a busy GPU, in the trial's own mode, but never limited by MAX_PAUSE_S (it may last days)
  free_gpu  the trial is stopped at once as above, Outcome.stopped "owner": the runner records it "paused" and runs it
            again after the resume
A CPU trial never pauses (the runner holds the next one instead).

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
                                  # (a busy GPU only: the owner's manual pause has no limit)
CONTROL_POLL_S = 1.0              # how often the owner's control file is looked at between two polls
OWNER = -2.0                      # wait_free(): the owner paused the run meanwhile (the runner holds, then asks again)
OWNER_REASON = "paused by the owner"
OUT_OF_REACH_C = 10_000           # busy_reason's heat limit, never reached: heat is the benches' own business

Detector = Callable[[], str]      # '' = the GPU is free, else why it is not
Control = Callable[[], "dict | None"]   # None = no manual pause, else {"mode": "pause" | "free_gpu", "since", "id"}


def gpu_busy_reason() -> str:
    """lora_backend_bench.busy_reason without its heat rule (a chat on the live CarlEgid, or ComfyUI on the card), then
    another program asking Ollama (foreign_ollama_reason)."""
    if str(SCRIPTS / "training") not in sys.path:
        sys.path.insert(0, str(SCRIPTS / "training"))
    from lora_backend_bench import busy_reason
    return busy_reason(OUT_OF_REACH_C) or foreign_ollama_reason()


def gpu_temperature() -> int | None:
    """The card's temperature in C (None = cannot be read: no NVIDIA tools)."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout.split()
        return int(out[0]) if out else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


# A container's request reaches the host's Ollama through one of these (rootless podman, docker): the program behind
# it cannot be told, and the trials' own containers (the OpenHands arm, the session container) use them too.
CONTAINER_RELAYS = ("pasta", "pasta.avx2", "slirp4netns", "rootlessport", "rootlessport-child", "docker-proxy",
                    "conmon")


def foreign_ollama_reason(clients: Callable[..., list] | None = None) -> str:
    """'' unless another program has a request in Ollama now (engine/llm/residency/ollama_clients: an established
    connection carrying a request, not an idle keep-alive one); this process tree, the staging engines and the
    container relays are never foreign; one still asking CONFIRM_S later only (a quick look is no load). One
    process-table read (~50 ms; a second only when someone asks), no model call."""
    if clients is None:
        if str(SCRIPTS / "bench") not in sys.path:
            sys.path.insert(0, str(SCRIPTS / "bench"))
        from live_chat_guard import CONFIRM_S, STAGING_PORTS, _foreign_requests, port_owners
        own = port_owners(STAGING_PORTS)

        def clients() -> list:                   # still asking CONFIRM_S later: a quick look at Ollama is no load
            first = [c for c in _foreign_requests(OLLAMA) or [] if c.pid not in own]
            if not first:
                return []
            time.sleep(CONFIRM_S)
            still = {c.pid for c in _foreign_requests(OLLAMA) or []}
            return [c for c in first if c.pid in still]
    found = [c for c in clients() if c.name not in CONTAINER_RELAYS]
    if not found:
        return ""
    first = f"{found[0].name} (pid {found[0].pid}) is asking Ollama something"
    return first + (f" (and {len(found) - 1} more)" if len(found) > 1 else "")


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
    """Trial time of the whole run: wall time since start minus the GPU lane's pauses (and the time of a trial the
    owner's --free-gpu threw away), plus what a --resume found already spent in the folder."""

    def __init__(self, cap_s: float, clock: Callable[[], float] = time.monotonic, spent_s: float = 0.0):
        self.cap_s, self.clock, self.spent_before = cap_s, clock, spent_s
        self.started = clock()
        self.paused_s = 0.0
        self.owner_paused_s = 0.0          # the part of paused_s the owner asked for (pause.py)
        self.refunded_s = 0.0              # trial time of stopped-by-the-owner runs that are run again from the start
        self.hold_since: float | None = None   # an open pause of the run between two trials (the runner's hold)
        self._lock = threading.Lock()

    def add_pause(self, seconds: float, owner: float = 0.0) -> None:
        with self._lock:
            self.paused_s += seconds
            self.owner_paused_s += owner

    def refund(self, seconds: float) -> None:
        with self._lock:
            self.refunded_s += max(0.0, seconds)

    def hold(self) -> None:
        """A pause of the whole run starts (between two trials): the budget stops until release()."""
        with self._lock:
            if self.hold_since is None:
                self.hold_since = self.clock()

    def release(self, owner: bool = True) -> float:
        with self._lock:
            if self.hold_since is None:
                return 0.0
            seconds, self.hold_since = self.clock() - self.hold_since, None
            self.paused_s += seconds
            self.owner_paused_s += seconds if owner else 0.0
            return seconds

    def used(self, open_pause: float = 0.0) -> float:
        with self._lock:
            held = self.clock() - self.hold_since if self.hold_since is not None else 0.0
            return (self.spent_before + self.clock() - self.started - self.paused_s - self.refunded_s - held
                    - open_pause)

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
    stopped: str = ""          # '' its end; "cap" its own cap; "budget" the run's 5 h; "pause" too long; "interrupted";
                               # "owner" the owner's --free-gpu (the runner records it "paused" and runs it again)
    yielded: int = 0                    # staging turns stopped by a yield pause
    owner_paused_s: float = 0.0         # the part of paused_s the owner asked for

    def as_dict(self) -> dict:
        return {"exit_code": self.exit_code, "active_s": round(self.active_s, 1), "paused_s": round(self.paused_s, 1),
                "pauses": self.pauses, "stopped": self.stopped, "yielded": self.yielded,
                "owner_paused_s": round(self.owner_paused_s, 1)}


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
    control: Control | None = None               # the owner's manual pause (the runner sets owner_pause.read_control)
    control_poll_s: float = CONTROL_POLL_S
    tick: Callable[[], None] | None = None       # at every poll: the runner refreshes its state file
    temperature: Callable[[], int | None] = gpu_temperature     # wait_free(cool_c=...): the pre-cooling

    def manual(self) -> dict | None:
        if self.control is None:
            return None
        try:
            return self.control()
        except Exception:                                     # noqa: BLE001 - an unreadable control is no pause
            return None

    def _nap(self) -> None:
        """poll_s seconds, cut short when the owner's control changes (a pause, a resume, --free-gpu)."""
        before, slept = (self.manual() or {}).get("id"), 0.0
        step = min(self.control_poll_s, self.poll_s) if self.control_poll_s > 0 else self.poll_s
        while slept < self.poll_s - 1e-9:
            self.sleep(min(step, self.poll_s - slept))
            slept += step
            if (self.manual() or {}).get("id") != before:
                return

    def wait_free(self, counts_in_budget: bool = False, cool_c: int = 0) -> float:
        """Before a GPU trial: waits while the GPU is busy, and (cool_c) until the card is that cool: the trial's bench
        waits for it before each arm, and that first wait used to be trial time (live 2026-12-23, 07:10: inf7-decode
        spent its whole 8-minute cap waiting for an 89 C card to reach 65 C). The wait is a pause of the run (not trial
        time), unless `counts_in_budget`. Returns the seconds waited, -1 when it gave up after max_pause_s, OWNER when
        the owner paused the run meanwhile (the wait so far is a pause; the runner holds, then asks again)."""
        if self.manual():
            return OWNER
        if self.free is not None:
            self.free(self.log)
        reason = self.detector() or self._too_hot(cool_c)
        if not reason:
            return 0.0
        started = self.clock()
        self.log(f"waiting before the next trial: {reason}")
        while reason:
            if self.clock() - started >= self.max_pause_s:
                self._close_pause(started, counts_in_budget)
                return -1.0
            self._nap()
            if self.manual():
                self._close_pause(started, counts_in_budget)
                return OWNER
            reason = self.detector() or self._too_hot(cool_c)
        return self._close_pause(started, counts_in_budget)

    def _too_hot(self, cool_c: int) -> str:
        if not cool_c:
            return ""
        temp = self.temperature()
        return f"GPU at {temp} C: cooling to {cool_c} C first (the trial's bench starts each arm there)" \
            if temp is not None and temp > cool_c else ""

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
        paused_since: float | None = None   # an open pause (a busy GPU or the owner's)
        limit_since: float | None = None    # its busy-GPU stretch: MAX_PAUSE_S counts only this
        owner_since: float | None = None    # its owner's stretch, and the owner's seconds already closed in it
        owner_s = 0.0
        reason = ""

        def close(now: float) -> None:
            owner = owner_s + (now - owner_since if owner_since is not None else 0.0)
            self._resume(child, pause, out, paused_since, now, reason, gpu, owner)

        while True:
            code = child.poll()
            now = self.clock()
            open_pause = now - paused_since if paused_since is not None else 0.0
            out.active_s = now - started - out.paused_s - open_pause
            if self.tick is not None:
                self.tick()
            if code is not None:
                if paused_since is not None:
                    close(now)
                out.exit_code = code
                return out
            manual = self.manual() if gpu else None
            stop = ("interrupted" if self.abort.is_set() else
                    "owner" if manual and manual.get("mode") == "free_gpu" else
                    "budget" if self.budget.left(open_pause if gpu else 0.0) <= 0 else
                    "cap" if out.active_s >= cap_s else
                    "pause" if limit_since is not None and now - limit_since >= self.max_pause_s else "")
            if stop:
                if paused_since is not None:
                    close(now)
                if stop == "owner":
                    self.log("the owner asked to free the GPU: the trial is stopped now and runs again after the resume")
                out.stopped = stop
                out.exit_code = self._stop(child)
                return out
            if gpu:
                busy = self.detector()
                why = f"{OWNER_REASON} ({manual.get('mode')})" if manual else busy
                if why and paused_since is None:
                    paused_since, reason, owner_s = now, why, 0.0
                    self.log(f"{'the owner paused the run' if manual else f'GPU busy ({busy})'}: the trial pauses "
                             f"({pause})")
                    if pause == "yield":
                        out.yielded += self.yielder(engine)
                    if pause in ("freeze", "yield"):
                        child.signal(signal.SIGSTOP)
                elif not why and paused_since is not None:
                    close(now)
                    paused_since = owner_since = limit_since = None
                    self.log("the pause is over: the trial goes on")
                elif why and manual and OWNER_REASON not in reason:
                    reason = f"{reason}; then {why}"
                if paused_since is not None:
                    if manual:                          # the owner's stretch: no limit
                        limit_since = None
                        owner_since = now if owner_since is None else owner_since
                    else:                               # a busy GPU's stretch: MAX_PAUSE_S from its start
                        limit_since = now if limit_since is None else limit_since
                        if owner_since is not None:
                            owner_s, owner_since = owner_s + now - owner_since, None
            self._nap()

    def _resume(self, child, pause: str, out: Outcome, since: float, now: float, reason: str, gpu: bool,
                owner: float = 0.0) -> None:
        if pause in ("freeze", "yield"):
            child.signal(signal.SIGCONT)
        out.paused_s += now - since
        out.owner_paused_s += owner
        out.pauses.append({"after_s": round(out.active_s, 1), "seconds": round(now - since, 1), "reason": reason})
        if gpu:
            self.budget.add_pause(now - since, owner=owner)

    def _stop(self, child) -> int | None:
        child.signal(signal.SIGCONT)
        child.signal(signal.SIGTERM)
        code = child.wait(self.grace_s)
        if code is None:
            child.signal(signal.SIGKILL)
            code = child.wait(self.grace_s)
        return code
