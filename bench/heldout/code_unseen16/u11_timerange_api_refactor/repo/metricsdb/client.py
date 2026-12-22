from __future__ import annotations

from metricsdb.backend import MemoryBackend


class Client:
    def __init__(self, backend: MemoryBackend):
        self.backend = backend

    def fetch_series(self, name: str, start: int, end: int, step: int = 60) -> list[tuple[int, float]]:
        """Mean value per bucket of `step` seconds in [start, end): (bucket start, mean), empty buckets left out."""
        if end < start:
            raise ValueError("end is before start")
        if step <= 0:
            raise ValueError("step must be positive")
        buckets: dict[int, list[float]] = {}
        for timestamp, value in self.backend.read(name, start, end):
            bucket = start + (timestamp - start) // step * step
            buckets.setdefault(bucket, []).append(value)
        return [(bucket, sum(values) / len(values)) for bucket, values in sorted(buckets.items())]

    def last_value(self, name: str, now: int, lookback: int = 300) -> float | None:
        points = self.backend.read(name, now - lookback, now + 1)
        return points[-1][1] if points else None
