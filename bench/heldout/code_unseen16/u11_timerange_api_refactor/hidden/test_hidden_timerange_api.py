import dataclasses
import warnings

import pytest

import metricsdb
from metricsdb import Client, MemoryBackend
from metricsdb.alerts import Rule, check, firing
from metricsdb.dashboard import panel
from metricsdb.timerange import TimeRange

POINTS = {"cpu": [(0, 10.0), (30, 20.0), (60, 50.0), (130, 1.0), (250, 7.0)]}
EXPECTED_120 = [(0, 26.666666666666668), (120, 1.0), (240, 7.0)]


def client():
    return Client(MemoryBackend(POINTS))


def test_timerange_value_object():
    window = TimeRange(5, 10)
    assert (window.start, window.end) == (5, 10)
    assert TimeRange(5, 10) == TimeRange(start=5, end=10)
    with pytest.raises(dataclasses.FrozenInstanceError):
        window.start = 1
    with pytest.raises(ValueError):
        TimeRange(10, 5)
    assert metricsdb.TimeRange is TimeRange


def test_new_form_without_warning():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert client().fetch_series("cpu", TimeRange(0, 300), step=120) == EXPECTED_120
        assert client().fetch_series("cpu", TimeRange(0, 180)) == [(0, 15.0), (60, 50.0), (120, 1.0)]


@pytest.mark.parametrize("args, kwargs", [((0, 300, 120), {}), ((0, 300), {"step": 120}),
                                          ((), {"start": 0, "end": 300, "step": 120}), ((0,), {"end": 300, "step": 120})])
def test_old_forms_warn_and_agree(args, kwargs):
    with pytest.warns(DeprecationWarning):
        assert client().fetch_series("cpu", *args, **kwargs) == EXPECTED_120


def test_old_default_step_warns():
    with pytest.warns(DeprecationWarning):
        assert client().fetch_series("cpu", 0, 180) == [(0, 15.0), (60, 50.0), (120, 1.0)]


def test_internal_callers_use_new_form():
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        assert panel(client(), "cpu", 180, minutes=3) == ["  00:00     15.00", "  00:01     50.00", "  00:02      1.00"]
        assert check(client(), [Rule("cpu", 0.5, window_s=180, step_s=60)], 180) == ["cpu"]
        assert firing(client(), Rule("cpu", 100.0), 300) is False
