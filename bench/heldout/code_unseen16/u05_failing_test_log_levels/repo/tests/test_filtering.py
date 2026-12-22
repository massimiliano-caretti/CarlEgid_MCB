from logscan.scan import count_by_level, filter_lines

LOG = [
    "2026-01-02T10:00:00 DEBUG [web] request start\n",
    "2026-01-02T10:00:01 INFO [web] GET / 200\n",
    "2026-01-02T10:00:02 WARNING [db] pool almost full\n",
    "2026-01-02T10:00:03 ERROR [db] query timeout\n",
    "2026-01-02T10:00:04 CRITICAL [web] out of memory\n",
]


def test_min_level_keeps_more_severe_lines():
    assert filter_lines(LOG, "WARNING") == [line.rstrip("\n") for line in LOG[2:]]


def test_component_filter():
    assert filter_lines(LOG, "DEBUG", component="db") == [LOG[2].rstrip("\n"), LOG[3].rstrip("\n")]


def test_counts():
    assert count_by_level(LOG) == {"CRITICAL": 1, "DEBUG": 1, "ERROR": 1, "INFO": 1, "WARNING": 1}
