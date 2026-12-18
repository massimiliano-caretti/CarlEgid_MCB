"""
The owner's manual pause of the trials (owner 2026-12-18: "pause them whenever I want without losing the results").
scripts/trials/pause.py writes or removes the control file; the runner (run_all.py, trial_runner.py, supervise.py)
reads it at every poll and writes what it is doing into the run's state file, which pause.py status reads.

Files, in the run's folder (data/trials/<date>/):
  PAUSE.json      the control file: present = paused. {"mode": "pause" | "free_gpu", "since", "id", "requested"}.
                  Written atomically; a file that cannot be read still means "paused" (mode pause): the safe side.
  RUN_STATE.json  the runner's state: its PID, preparing / running / paused / finished, the trials in progress, done
                  and left, the trial time used, the models and staging copies of the run, the last pause it freed.

Modes:
  pause     the GPU trial in progress pauses as for a busy GPU (supervise.py: freeze / yield / self), with no time
            limit; no new trial starts; the paused time counts neither in a trial's cap nor in the 5 hours.
  free_gpu  the GPU trial in progress is stopped cleanly at once and recorded "paused" (never failed, never
            not_measured); the staging copies, the processes the GPU trials started (llama-server included) and the
            run's models in Ollama are stopped or unloaded; on resume the trial runs again from its start (or from its
            own checkpoint: the screens).
A CPU trial in progress always runs to its end (it does not use the GPU); the next one waits for the resume.

The processes of a GPU trial carry RUN_ENV / LANE_ENV in their environment (inherited by every descendant, even one
started in a session of its own, as staging.py starts its engines): free_gpu stops exactly those. The trials that
pause themselves ("self") see the pause through PAUSE_ENV: scripts/bench/live_chat_guard.py and
scripts/training/lora_backend_bench.py report it as a live chat, so they wait (and yield their staging turns) as for
the owner's chat.

Everything with a clock, a process table or a network call is passed in: the tests use fakes.
"""

from __future__ import annotations

import json
import os
import secrets
import signal
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

CONTROL = "PAUSE.json"
STATE = "RUN_STATE.json"
PAUSE, FREE_GPU = "pause", "free_gpu"
RUN_ENV = "CARLEGID_TRIAL_RUN"            # the run's folder, in every trial process's environment
LANE_ENV = "CARLEGID_TRIAL_LANE"          # gpu | cpu
PAUSE_ENV = "CARLEGID_TRIALS_PAUSE_FILE"  # the control file's path (GPU trials only): self-pausing trials read it
OWNER_REASON = "paused by the owner"
GRACE_S = 20.0


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _write_json(path: Path, data: dict) -> None:
    """Atomic: a reader never sees half a file (the runner and pause.py read each other's files at any moment)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(3)}")
    temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(temporary, path)


def _read_json(path: Path) -> dict | None:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


# --------------------------------------------------------------------------- #
# The control file
# --------------------------------------------------------------------------- #

def control_path(out: Path) -> Path:
    return Path(out) / CONTROL


def read_control(out: Path) -> dict | None:
    """None = not paused; else {"mode", "since", "id"}. An unreadable file is a pause (mode pause)."""
    found = _read_json(control_path(out))
    if found is None:
        return None
    mode = found.get("mode") if found.get("mode") in (PAUSE, FREE_GPU) else PAUSE
    return {"mode": mode, "since": str(found.get("since") or ""), "id": str(found.get("id") or "unreadable"),
            "requested": found.get("requested") or []}


def request_pause(out: Path, free_gpu: bool = False, now: Callable[[], str] = _now) -> tuple[dict, str]:
    """Writes (or upgrades) the control file. Twice in a row keeps the first `since`; pause then --free-gpu upgrades
    the mode (a new id: the runner frees the GPU once for it); --free-gpu then pause keeps free_gpu."""
    current = read_control(out)
    wanted = FREE_GPU if free_gpu else PAUSE
    if current is None:
        data = {"mode": wanted, "since": now(), "id": secrets.token_hex(6), "requested": [now()]}
        _write_json(control_path(out), data)
        return data, f"paused ({'the GPU is being freed' if free_gpu else 'the trial in progress is held'})"
    data = {**current, "requested": [*current["requested"], now()][-20:]}
    if wanted == FREE_GPU and current["mode"] != FREE_GPU:
        data.update(mode=FREE_GPU, id=secrets.token_hex(6))
        message = "already paused since {}: now freeing the GPU too".format(current["since"])
    elif wanted == PAUSE and current["mode"] == FREE_GPU:
        message = f"already paused since {current['since']} with the GPU freed: kept as it is"
    else:
        message = f"already paused since {current['since']} ({current['mode']}): nothing changed"
    _write_json(control_path(out), data)
    return data, message


def release(out: Path) -> bool:
    """Removes the control file; False when there was none (a resume twice in a row is harmless)."""
    try:
        control_path(out).unlink()
        return True
    except FileNotFoundError:
        return False


# --------------------------------------------------------------------------- #
# The runner's state
# --------------------------------------------------------------------------- #

def read_state(out: Path) -> dict:
    return _read_json(Path(out) / STATE) or {}


class RunState:
    """RUN_STATE.json, written by the runner (both lanes: one lock) at each event and, while a trial runs, at most
    every `every_s` seconds."""

    def __init__(self, out: Path, clock: Callable[[], float] = time.monotonic, every_s: float = 30.0, **fields):
        import threading

        self.out, self.clock, self.every_s = Path(out), clock, every_s
        self.data: dict = {"pid": os.getpid(), "state": "starting", "started": _now(), "current": {}, **fields}
        self._lock, self._last = threading.Lock(), -1e18

    def update(self, force: bool = True, **fields) -> None:
        with self._lock:
            for key, value in fields.items():
                if key == "current":
                    self.data["current"] = {**self.data.get("current", {}), **value}
                    self.data["current"] = {k: v for k, v in self.data["current"].items() if v}
                else:
                    self.data[key] = value
            if not force and self.clock() - self._last < self.every_s:
                return
            self._last = self.clock()
            self.data["updated"] = _now()
            try:
                _write_json(self.out / STATE, self.data)
            except OSError:
                pass                                    # a full disk never stops a trial


def runner_alive(state: dict, proc: Path = Path("/proc")) -> bool:
    """The PID of the state file is a run_all.py still running (not a PID reused by another program)."""
    pid = state.get("pid")
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        return b"run_all.py" in (proc / str(pid) / "cmdline").read_bytes()
    except OSError:
        return False


def latest_run(trials_root: Path, alive: Callable[[dict], bool] = runner_alive) -> Path | None:
    """The run folder pause.py acts on: the one whose runner is alive, else the last state written, else the last
    folder holding a result."""
    folders = [path for path in Path(trials_root).iterdir() if path.is_dir()] if Path(trials_root).is_dir() else []
    live = [path for path in folders if alive(read_state(path))]
    if live:
        return max(live, key=lambda path: (path / STATE).stat().st_mtime)
    stated = [path for path in folders if (path / STATE).is_file()]
    if stated:
        return max(stated, key=lambda path: (path / STATE).stat().st_mtime)
    with_results = [path for path in folders if any(path.glob("*.json"))]
    return max(with_results, key=lambda path: path.stat().st_mtime) if with_results else None


# --------------------------------------------------------------------------- #
# Freeing the GPU
# --------------------------------------------------------------------------- #

def trial_env(out: Path, lane: str) -> dict[str, str]:
    """The variables every process of a trial carries (and its descendants inherit)."""
    found = {RUN_ENV: str(out), LANE_ENV: lane}
    if lane == "gpu":
        found[PAUSE_ENV] = str(control_path(out))
    return found


def _proc_environ(pid: int, proc: Path) -> bytes:
    try:
        return (proc / str(pid) / "environ").read_bytes()
    except OSError:
        return b""


def trial_processes(out: Path, lane: str = "gpu", proc: Path = Path("/proc")) -> list[int]:
    """The PIDs whose environment names this run and this lane (this process excluded)."""
    want = (f"{RUN_ENV}={out}".encode(), f"{LANE_ENV}={lane}".encode())
    found = []
    for entry in proc.iterdir() if proc.is_dir() else []:
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        environ = _proc_environ(int(entry.name), proc).split(b"\0")
        if all(item in environ for item in want):
            found.append(int(entry.name))
    return sorted(found)


def stop_processes(pids: Iterable[int], kill: Callable[[int, int], None] = os.kill,
                   alive: Callable[[int], bool] | None = None, sleep: Callable[[float], None] = time.sleep,
                   grace_s: float = GRACE_S) -> dict[int, str]:
    """SIGCONT then SIGTERM to each, `grace_s` for them to end, SIGKILL to the ones left."""
    alive = alive or (lambda pid: Path(f"/proc/{pid}").exists())

    def send(pid: int, sig: int) -> None:
        try:
            kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    pids = list(pids)
    for pid in pids:
        send(pid, signal.SIGCONT)
        send(pid, signal.SIGTERM)
    waited = 0.0
    while waited < grace_s and any(alive(pid) for pid in pids):
        sleep(0.5)
        waited += 0.5
    found = {}
    for pid in pids:
        if alive(pid):
            send(pid, signal.SIGKILL)
            found[pid] = "killed"
        else:
            found[pid] = "stopped"
    return found


def unload_models(names: Iterable[str], call=None, log=print) -> list[str]:
    """The run's models that Ollama holds now, unloaded (keep_alive 0; a request in flight ends first). Other
    programs' models are left alone. [] when none is loaded or Ollama does not answer."""
    if call is None:
        from supervise import _ollama as call
    wanted = {name for name in names if name}
    try:
        loaded = [str(m.get("name") or m.get("model") or "") for m in call("/api/ps").get("models") or []]
    except (OSError, ValueError):
        return []
    done = []
    for name in loaded:
        if name in wanted or name.removesuffix(":latest") in wanted:
            try:
                call("/api/generate", {"model": name, "keep_alive": 0})
                done.append(name)
            except (OSError, ValueError) as exc:
                log(f"could not unload {name} from Ollama: {exc}")
    return done


def free_gpu(out: Path, models: Iterable[str], stop_staging: Callable[[], object] = lambda: None,
             find: Callable[[Path], list[int]] | None = None, stop: Callable[[list[int]], dict] | None = None,
             unload: Callable[[Iterable[str]], list[str]] | None = None, log=print) -> dict:
    """What --free-gpu does once per pause: the shared staging copy stopped, every process the GPU trials started
    (their own staging copies, llama-server...) stopped, the run's models unloaded from Ollama. What it did."""
    report: dict = {}
    try:
        stop_staging()
        report["staging"] = "stopped"
    except Exception as exc:                                    # noqa: BLE001 - the rest is still freed
        report["staging"] = f"not stopped: {exc}"
    pids = (find or trial_processes)(Path(out))
    report["processes"] = {str(pid): why for pid, why in ((stop or stop_processes)(pids) if pids else {}).items()}
    report["ollama_unloaded"] = (unload or (lambda names: unload_models(names, log=log)))(models)
    log(f"GPU freed: shared staging {report['staging']}; {len(pids)} trial process(es) stopped; Ollama models "
        f"unloaded: {', '.join(report['ollama_unloaded']) or 'none loaded'}")
    return report
