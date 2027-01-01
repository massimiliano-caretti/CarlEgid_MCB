from __future__ import annotations

from bisect import bisect_left, insort


class MemoryBackend:
    """Points (timestamp in seconds, value) per metric, kept sorted by time."""

    def __init__(self, points: dict[str, list[tuple[int, float]]] | None = None):
        self._points: dict[str, list[tuple[int, float]]] = {}
        for name, items in (points or {}).items():
            for timestamp, value in items:
                self.write(name, timestamp, value)

    def write(self, name: str, timestamp: int, value: float) -> None:
        insort(self._points.setdefault(name, []), (timestamp, float(value)))

    def read(self, name: str, start: int, end: int) -> list[tuple[int, float]]:
        """Points with start <= timestamp < end."""
        points = self._points.get(name, [])
        low = bisect_left(points, (start, float("-inf")))
        high = bisect_left(points, (end, float("-inf")))
        return points[low:high]

    def names(self) -> list[str]:
        return sorted(self._points)
