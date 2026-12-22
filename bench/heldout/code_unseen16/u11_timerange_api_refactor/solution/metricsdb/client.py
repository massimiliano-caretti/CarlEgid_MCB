from __future__ import annotations

import warnings

from metricsdb.backend import MemoryBackend
from metricsdb.timerange import TimeRange

DEPRECATED = ("fetch_series(name, start, end, step) is deprecated: "
              "use fetch_series(name, TimeRange(start, end), step=...)")


class Client:
    def __init__(self, backend: MemoryBackend):
        self.backend = backend

    def fetch_series(self, name: str, window=None, *legacy, step: int | None = None, start: int | None = None,
                     end: int | None = None) -> list[tuple[int, float]]:
        """Mean value per bucket of `step` seconds in the window: (bucket start, mean), empty buckets left out.

        New form: fetch_series(name, TimeRange(start, end), step=60). The old form fetch_series(name, start, end,
        step) still works for one release, with a DeprecationWarning."""
        if isinstance(window, TimeRange) and not legacy and start is None and end is None:
            return self._series(name, window, 60 if step is None else step)
        warnings.warn(DEPRECATED, DeprecationWarning, stacklevel=2)
        rest = list(legacy)
        old_start = start if start is not None else window
        old_end = end if end is not None else (rest.pop(0) if rest else None)
        if rest and step is None:
            step = rest.pop(0)
        if rest or old_start is None or old_end is None:
            raise TypeError("fetch_series(name, TimeRange(start, end), step=...)")
        return self._series(name, TimeRange(old_start, old_end), 60 if step is None else step)

    def _series(self, name: str, window: TimeRange, step: int) -> list[tuple[int, float]]:
        if step <= 0:
            raise ValueError("step must be positive")
        buckets: dict[int, list[float]] = {}
        for timestamp, value in self.backend.read(name, window.start, window.end):
            bucket = window.start + (timestamp - window.start) // step * step
            buckets.setdefault(bucket, []).append(value)
        return [(bucket, sum(values) / len(values)) for bucket, values in sorted(buckets.items())]

    def last_value(self, name: str, now: int, lookback: int = 300) -> float | None:
        points = self.backend.read(name, now - lookback, now + 1)
        return points[-1][1] if points else None
