"""
What a coding turn cost the machine (BENCH-HONEST): the engine's peak resident memory, the GPU memory in use at its
peak and the GPU's busy seconds while the turn ran, sampled OFF the event loop.

    window = begin()          at the start of a coding turn (engine/agents/strategy/harness_choice.mark_turn): a few
                              microseconds, no I/O; the first open window starts the sampler thread
    end(window) -> dict       at its end (solution_cost.record_turn, already in a worker thread): {peak_rss_mb,
                              peak_vram_mb, gpu_seconds}; None for what was not measured (no sample yet, no NVIDIA GPU)

One daemon thread for the whole engine samples while at least one window is open and stops when none is: the process'
resident memory from /proc/self/statm every SAMPLE_S (Linux; elsewhere resource.getrusage's lifetime peak, marked
"process_peak"), and, when nvidia-smi exists, the GPU's memory used and utilisation every GPU_EVERY samples (one short
subprocess in the thread). gpu_seconds = the sum of utilisation x the interval: the seconds the GPU was busy, for every
program on it (a shared GPU is not split per program). A window left open (a turn that ended without recording) closes
by itself after MAX_OPEN_S. Measurement only: nothing a model sees changes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time

SAMPLE_S = 1.0
GPU_EVERY = 2                       # nvidia-smi every 2 samples
MAX_OPEN_S = 4 * 3600.0
_PAGE_MB = (os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096) / (1024 * 1024)


class Window:
    """The peaks of one turn, updated by the sampler thread."""

    __slots__ = ("opened", "peak_rss_mb", "peak_vram_mb", "gpu_seconds", "rss_source")

    def __init__(self) -> None:
        self.opened = time.monotonic()
        self.peak_rss_mb: float | None = None
        self.peak_vram_mb: float | None = None
        self.gpu_seconds: float | None = None
        self.rss_source = ""

    def result(self) -> dict:
        return {"peak_rss_mb": None if self.peak_rss_mb is None else round(self.peak_rss_mb, 1),
                "peak_vram_mb": None if self.peak_vram_mb is None else round(self.peak_vram_mb, 1),
                "gpu_seconds": None if self.gpu_seconds is None else round(self.gpu_seconds, 1),
                **({"rss_source": self.rss_source} if self.rss_source else {})}


def rss_mb() -> tuple[float | None, str]:
    """The engine's resident memory now (Linux), else its lifetime peak (getrusage), else None."""
    try:
        with open("/proc/self/statm", "rb") as handle:
            return int(handle.read().split()[1]) * _PAGE_MB, ""
    except (OSError, ValueError, IndexError):
        pass
    try:
        import resource
        import sys

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak / (1024 * 1024 if sys.platform == "darwin" else 1024), "process_peak"
    except (ImportError, OSError, ValueError):
        return None, ""


def gpu_now(nvidia_smi: str | None) -> tuple[float, float] | None:
    """(MB of GPU memory used, utilisation 0..1) summed / averaged over the GPUs, or None."""
    if not nvidia_smi:
        return None
    try:
        done = subprocess.run([nvidia_smi, "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=5)
        rows = [[float(part) for part in line.split(",")] for line in done.stdout.splitlines() if line.strip()]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if done.returncode != 0 or not rows:
        return None
    return sum(row[0] for row in rows), sum(row[1] for row in rows) / len(rows) / 100.0


class Sampler:
    """The engine's one sampler (a daemon thread alive while a window is open)."""

    def __init__(self, sample_s: float = SAMPLE_S, gpu_every: int = GPU_EVERY, nvidia_smi: str | None = None,
                 read_rss=rss_mb, read_gpu=gpu_now) -> None:
        self.sample_s, self.gpu_every = sample_s, max(1, gpu_every)
        self._nvidia_smi = nvidia_smi
        self._read_rss, self._read_gpu = read_rss, read_gpu
        self._lock = threading.Lock()
        self._windows: set[Window] = set()
        self._thread: threading.Thread | None = None
        self._wake = threading.Event()

    def begin(self) -> Window:
        window = Window()
        with self._lock:
            self._windows.add(window)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="turn-resources", daemon=True)
                self._thread.start()
        return window

    def end(self, window: Window | None) -> dict:
        if window is None:
            return Window().result()
        with self._lock:
            self._windows.discard(window)
        self._add_rss([window])                  # the end itself (a turn shorter than one sample still has a value)
        return window.result()

    def _add_rss(self, windows) -> None:
        value, source = self._read_rss()
        if value is None:
            return
        for window in windows:
            window.peak_rss_mb = value if window.peak_rss_mb is None else max(window.peak_rss_mb, value)
            window.rss_source = source

    def _open(self) -> list[Window]:
        now = time.monotonic()
        with self._lock:
            for stale in [w for w in self._windows if now - w.opened > MAX_OPEN_S]:
                self._windows.discard(stale)
            return list(self._windows)

    def _run(self) -> None:
        if self._nvidia_smi is None:
            self._nvidia_smi = shutil.which("nvidia-smi") or ""
        tick, last_gpu = 0, None
        while True:
            windows = self._open()
            if not windows:
                with self._lock:
                    if not self._windows:                # nothing open: the thread ends (begin starts another)
                        self._thread = None
                        return
                continue
            self._add_rss(windows)
            if tick % self.gpu_every == 0:
                gpu, now = self._read_gpu(self._nvidia_smi), time.monotonic()
                if gpu is not None:
                    used, busy = gpu
                    for window in windows:
                        window.peak_vram_mb = used if window.peak_vram_mb is None else max(window.peak_vram_mb, used)
                        if last_gpu is not None:
                            # the busy share since the last reading, only for the part of it the window was open
                            span = now - max(last_gpu, window.opened)
                            window.gpu_seconds = (window.gpu_seconds or 0.0) + busy * max(0.0, span)
                last_gpu = now
            tick += 1
            self._wake.wait(self.sample_s)


_SAMPLER = Sampler()


def begin() -> Window:
    return _SAMPLER.begin()


def end(window: Window | None) -> dict:
    return _SAMPLER.end(window)


_BY_RUN: dict[str, Window] = {}
_BY_RUN_LOCK = threading.Lock()


def begin_run(run_id: str | None) -> None:
    """A window for the run `run_id` (None: nothing). Never raises."""
    if not run_id:
        return
    try:
        window = begin()
        with _BY_RUN_LOCK:
            stale = [key for key, item in _BY_RUN.items() if time.monotonic() - item.opened > MAX_OPEN_S]
            for key in stale:
                del _BY_RUN[key]
            _BY_RUN[str(run_id)] = window
    except Exception:                            # measurement only: a turn never fails for it
        return


def end_run(run_id: str | None) -> dict:
    """The run's resources (every value None when it had no window)."""
    with _BY_RUN_LOCK:
        window = _BY_RUN.pop(str(run_id), None) if run_id else None
    return end(window)
