import random

import pytest

from sensors.report import daily_report
from sensors.stats import moving_median, spikes


def _reference(values, window):
    out = []
    for end in range(window, len(values) + 1):
        ordered = sorted(values[end - window:end])
        m = window // 2
        out.append(ordered[m] if window % 2 else (ordered[m - 1] + ordered[m]) / 2)
    return out


@pytest.mark.parametrize("window", [1, 2, 3, 4, 7, 10, 31])
def test_matches_reference(window):
    rng = random.Random(window)
    values = [rng.choice([rng.randint(0, 9), rng.random() * 10]) for _ in range(400)]   # many duplicates
    assert moving_median(values, window) == _reference(values, window)


def test_inputs():
    assert moving_median((3, 1, 2), 3) == [2]          # tuples are accepted
    assert moving_median([], 1) == []
    with pytest.raises(ValueError, match="window"):
        moving_median([1, 2, 3], -1)
    assert spikes([1, 1, 1], 5, 1) == []
    assert daily_report("x", [1, 2], 5) == "x: not enough readings"
