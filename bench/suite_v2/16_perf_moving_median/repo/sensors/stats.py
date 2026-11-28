from __future__ import annotations

from typing import Sequence


def moving_median(values: Sequence[float], window: int) -> list[float]:
    """
    Median of every full window of `window` consecutive values (len(values) - window + 1 results).
    Even windows: mean of the two middle values. window must be >= 1; fewer values than the window -> [].
    """
    if window < 1:
        raise ValueError("window must be at least 1")
    result = []
    middle = window // 2
    for end in range(window, len(values) + 1):
        ordered = sorted(values[end - window:end])
        if window % 2:
            result.append(ordered[middle])
        else:
            result.append((ordered[middle - 1] + ordered[middle]) / 2)
    return result


def spikes(values: Sequence[float], window: int, threshold: float) -> list[int]:
    """Indexes (of the window's last value) where the value differs from the moving median by more than threshold."""
    medians = moving_median(values, window)
    return [i + window - 1 for i, median in enumerate(medians) if abs(values[i + window - 1] - median) > threshold]
