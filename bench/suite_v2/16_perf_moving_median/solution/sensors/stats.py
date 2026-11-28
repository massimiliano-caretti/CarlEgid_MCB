from __future__ import annotations

from bisect import bisect_left, insort
from typing import Sequence


def moving_median(values: Sequence[float], window: int) -> list[float]:
    """
    Median of every full window of `window` consecutive values (len(values) - window + 1 results).
    Even windows: mean of the two middle values. window must be >= 1; fewer values than the window -> [].
    Sliding sorted window: one insertion and one removal per step (bisect) instead of a sort.
    """
    if window < 1:
        raise ValueError("window must be at least 1")
    if len(values) < window:
        return []
    result = []
    middle = window // 2
    ordered = sorted(values[:window - 1])
    odd = window % 2
    for end in range(window, len(values) + 1):
        insort(ordered, values[end - 1])
        result.append(ordered[middle] if odd else (ordered[middle - 1] + ordered[middle]) / 2)
        del ordered[bisect_left(ordered, values[end - window])]
    return result


def spikes(values: Sequence[float], window: int, threshold: float) -> list[int]:
    """Indexes (of the window's last value) where the value differs from the moving median by more than threshold."""
    medians = moving_median(values, window)
    return [i + window - 1 for i, median in enumerate(medians) if abs(values[i + window - 1] - median) > threshold]
