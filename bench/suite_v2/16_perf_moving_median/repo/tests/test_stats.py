import pytest

from sensors.report import daily_report
from sensors.stats import moving_median, spikes


def test_odd_and_even_windows():
    assert moving_median([5, 1, 3, 2, 4], 3) == [3, 2, 3]
    assert moving_median([1, 2, 3, 4], 2) == [1.5, 2.5, 3.5]


def test_errors_and_short_series():
    with pytest.raises(ValueError):
        moving_median([1, 2], 0)
    assert moving_median([1, 2], 3) == []


def test_spikes_and_report():
    data = [20, 20, 21, 35, 20, 21, 20]
    assert spikes(data, 3, 5) == [3]
    assert daily_report("t1", data, 3, 5) == "t1: 7 readings, median range 20.0-21.0, 1 spikes"
