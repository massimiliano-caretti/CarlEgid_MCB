import pytest

from metricsdb import Client, MemoryBackend
from metricsdb.alerts import Rule, check
from metricsdb.dashboard import panel


def client():
    return Client(MemoryBackend({"cpu": [(0, 10.0), (30, 20.0), (60, 50.0), (130, 1.0)]}))


def test_buckets():
    assert client().fetch_series("cpu", 0, 180, 60) == [(0, 15.0), (60, 50.0), (120, 1.0)]


def test_bad_range():
    with pytest.raises(ValueError):
        client().fetch_series("cpu", 100, 0)


def test_dashboard_and_alerts():
    assert panel(client(), "cpu", 180, minutes=3) == ["  00:00     15.00", "  00:01     50.00", "  00:02      1.00"]
    assert check(client(), [Rule("cpu", 0.5, window_s=180, step_s=60)], 180) == ["cpu"]
