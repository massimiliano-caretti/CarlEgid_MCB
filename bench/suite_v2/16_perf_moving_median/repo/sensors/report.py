from __future__ import annotations

from typing import Sequence

from sensors.stats import moving_median, spikes


def daily_report(name: str, readings: Sequence[float], window: int = 5, threshold: float = 3.0) -> str:
    smooth = moving_median(readings, window)
    found = spikes(readings, window, threshold)
    if not smooth:
        return f"{name}: not enough readings"
    return (f"{name}: {len(readings)} readings, median range {min(smooth):.1f}-{max(smooth):.1f}, "
            f"{len(found)} spikes")
