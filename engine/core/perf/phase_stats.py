"""
Rolling durations per named phase: the last WINDOW samples of each phase, summarised as count, p50, p90 and max in
milliseconds. Thread-safe; cheap (one perf_counter pair and a deque append per sample). Measuring only.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Iterator

WINDOW = 200                      # samples kept per phase


# --------------------------------------------------------------------------- #
# The statistics
# --------------------------------------------------------------------------- #

def _percentile(ordered: list[float], share: float) -> float:
    """The nearest-rank percentile of an ordered, non-empty list."""
    index = min(len(ordered) - 1, max(0, round(share * (len(ordered) - 1))))
    return ordered[index]


class PhaseStats:
    """Durations per phase name; `enabled` False makes timed() a no-op (performance.phase_timings)."""

    def __init__(self, window: int = WINDOW):
        self._window = window
        self._samples: dict[str, deque[float]] = {}
        self._totals: dict[str, int] = {}
        self._lock = threading.Lock()
        self.enabled = True

    def add(self, name: str, seconds: float) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._samples.setdefault(name, deque(maxlen=self._window)).append(seconds * 1000.0)
            self._totals[name] = self._totals.get(name, 0) + 1

    @contextmanager
    def timed(self, name: str) -> Iterator[None]:
        """Time the block (an awaited phase included: wall time) under `name`; an exception is timed too."""
        if not self.enabled:
            yield
            return
        start = time.perf_counter()
        try:
            yield
        finally:
            self.add(name, time.perf_counter() - start)

    def summary(self) -> dict[str, dict]:
        """{phase: {count (since start), window, p50_ms, p90_ms, max_ms}} in the order of the names."""
        with self._lock:
            copies = {name: sorted(samples) for name, samples in self._samples.items()}
            totals = dict(self._totals)
        return {name: {"count": totals[name], "window": len(ordered),
                       "p50_ms": round(_percentile(ordered, 0.5), 2), "p90_ms": round(_percentile(ordered, 0.9), 2),
                       "max_ms": round(ordered[-1], 2)}
                for name, ordered in sorted(copies.items()) if ordered}

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
            self._totals.clear()


PHASES = PhaseStats()
