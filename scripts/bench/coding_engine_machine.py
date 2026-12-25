"""
Was the machine ours while a measure ran? (coding_engine_ab.py). On 2026-12-25 a CPU load of 40 from other programs took
the 9B from 30 to 1-2 tokens/s: such a number says nothing about an engine, so the measure is void and taken again.

    watch = MachineWatch(max_cores=4, max_gpu_mb=100)
    watch.wait_calm(600)          # before: until the other programs use little CPU and no GPU program is there
    watch.begin(); ...measure...; why = watch.end()       # "" = calm, else why the measure is void

The CPU: the seconds every core worked, less those of the bench's own processes (this process and its children, the
servers on the staging ports, Ollama), per second of the measure = the cores other programs kept busy. The load average
is not used: it counts the bench's own threads and lags by a minute. The GPU: a compute process of another program with
more than max_gpu_mb, looked for before, after and every POLL_S. Who asks Ollama is live_chat_guard's work, not this.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Iterable

POLL_S = 10.0
CALM_S = 5.0                         # one look at the CPU before a measure lasts this long; none is taken when a calm
                                     # measure ended less than this ago


def _family(pids: Iterable[int]) -> dict[int, object]:
    """The processes and all their descendants, by pid."""
    import psutil

    found: dict[int, object] = {}
    for pid in pids:
        try:
            process = psutil.Process(pid)
            for item in (process, *process.children(recursive=True)):
                found[item.pid] = item
        except psutil.Error:
            continue
    return found


def own_processes() -> dict[int, object]:
    """This process, the servers on the staging ports and Ollama, each with its descendants."""
    import os

    import psutil
    from live_chat_guard import STAGING_PORTS, port_owners

    ollama = [item.pid for item in psutil.process_iter(["name"]) if (item.info["name"] or "").startswith("ollama")]
    return _family([os.getpid(), *port_owners(STAGING_PORTS), *ollama])


def busy_seconds() -> tuple[float, float]:
    """(CPU seconds of the whole machine so far, those of the bench's own processes). A process that ended is counted
    through its parent (children_user / children_system)."""
    import psutil

    times, own = psutil.cpu_times(), 0.0
    for process in own_processes().values():
        try:
            own += sum(process.cpu_times()[:4])
        except psutil.Error:
            continue
    return sum(getattr(times, name, 0.0) for name in ("user", "nice", "system", "irq", "softirq")), own


def gpu_programs(max_mb: float) -> list[str]:
    """The other programs' compute processes on the GPU that hold more than max_mb."""
    from coding_bench_env import gpu_snapshot

    processes = gpu_snapshot()["processes"]
    own = own_processes() if processes else {}
    return [f"{item['name'] or 'a program'} (pid {item['pid']}) on the GPU" for item in processes
            if item["pid"] not in own and (item["used_memory_mb"] is None or item["used_memory_mb"] > max_mb)]


class MachineWatch:
    def __init__(self, max_cores: float, max_gpu_mb: float = 100, busy: Callable[[], tuple[float, float]] = busy_seconds,
                 gpu: Callable[[float], list[str]] = gpu_programs, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, poll_s: float = POLL_S,
                 log: Callable[[str], None] = lambda text: None):
        self.max_cores, self.max_gpu_mb, self.busy, self.gpu = max_cores, max_gpu_mb, busy, gpu
        self.clock, self.sleep, self.poll_s, self.log = clock, sleep, poll_s, log
        self.voided = 0
        self.cores = 0.0                              # what the last measure's other programs used
        self._seen: list[str] = []
        self._start = (0.0, 0.0, 0.0)
        self._done: threading.Event | None = None
        self._calm_at: float | None = None            # when a measure last ended calm

    def _mark(self) -> tuple[float, float, float]:
        return (self.clock(), *self.busy())

    def _others(self, start: tuple[float, float, float]) -> float:
        at, total, own = self._mark()
        return max(0.0, (total - start[1]) - (own - start[2])) / max(at - start[0], 1e-6)

    def look(self) -> None:
        self._seen += [item for item in self.gpu(self.max_gpu_mb) if item not in self._seen]

    def wait_calm(self, limit_s: float) -> bool:
        """True as soon as one look finds the machine calm (at once after a calm measure); False when it did not within
        limit_s."""
        began, said = self.clock(), False
        if self._calm_at is not None and began - self._calm_at < CALM_S:
            return True
        while True:
            start = self._mark()
            self.sleep(CALM_S)
            cores, programs = self._others(start), self.gpu(self.max_gpu_mb)
            if cores <= self.max_cores and not programs:
                return True
            if not said:
                self.log(f"waiting for a calm machine: {self._why(cores, programs)}")
                said = True
            if self.clock() - began >= limit_s:
                return False
            self.sleep(self.poll_s)

    def begin(self) -> None:
        self._seen, self._start, self._done = [], self._mark(), threading.Event()
        self.look()
        if self.poll_s > 0:
            threading.Thread(target=self._poll, args=(self._done,), daemon=True, name="machine-watch").start()

    def _poll(self, done: threading.Event) -> None:
        while not done.wait(self.poll_s):
            self.look()

    def end(self) -> str:
        if self._done is not None:
            self._done.set()
        self.look()
        self.cores = round(self._others(self._start), 2)
        why = self._why(self.cores, self._seen)
        self.voided += bool(why)
        self._calm_at = None if why else self.clock()
        return why

    def _why(self, cores: float, programs: list[str]) -> str:
        busy = [f"other programs kept {cores:.1f} CPU cores busy (at most {self.max_cores:g})"] \
            if cores > self.max_cores else []
        return "; ".join([*busy, *programs])


__all__ = ["CALM_S", "MachineWatch", "busy_seconds", "gpu_programs", "own_processes"]
