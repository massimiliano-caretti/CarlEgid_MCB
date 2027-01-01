import warnings

import pytest

from metricsdb import Client, MemoryBackend
from metricsdb.alerts import Rule, check
from metricsdb.dashboard import panel, summary


def client():
    backend = MemoryBackend()
    for second in range(0, 3600, 15):
        backend.write("load", second, (second // 15) % 7)
        backend.write("mem", second, 80.0 if second >= 3000 else 40.0)
    return Client(backend)


def test_dashboard_lines():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        lines = panel(client(), "load", 3600, minutes=3)
    assert lines == ["  00:57      3.75", "  00:58      2.50", "  00:59      3.00"]


def test_alerts_and_summary():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert check(client(), [Rule("mem", 70.0), Rule("load", 5.0), Rule("disk", 1.0)], 3600) == ["mem"]
    assert summary(client(), ["mem", "nope"], 3600) == {"mem": 80.0, "nope": None}


def test_errors_kept():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with pytest.raises(ValueError):
            client().fetch_series("load", 100, 0)
        with pytest.raises(ValueError):
            client().fetch_series("load", 0, 100, 0)
        assert client().fetch_series("nothing", 0, 100) == []
