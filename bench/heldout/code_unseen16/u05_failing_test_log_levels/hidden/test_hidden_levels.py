import pytest

from logscan.levels import at_least
from logscan.scan import filter_lines

LOG = [
    "t1 debug [a] one", "t2 Info [a] two", "t3 warn [b] three", "t4 ERROR [b] four", "t5 critical [a] five",
    "not a log line",
]


@pytest.mark.parametrize("minimum, expected", [
    ("DEBUG", ["t1", "t2", "t3", "t4", "t5"]),
    ("info", ["t2", "t3", "t4", "t5"]),
    ("Warning", ["t3", "t4", "t5"]),
    ("error", ["t4", "t5"]),
    ("CRITICAL", ["t5"]),
])
def test_min_level_any_case(minimum, expected):
    assert [line.split()[0] for line in filter_lines(LOG, minimum)] == expected


def test_order_of_severity():
    assert at_least("ERROR", "WARNING") and at_least("critical", "info") and at_least("INFO", "info")
    assert not at_least("INFO", "WARNING") and not at_least("warning", "error") and not at_least("DEBUG", "INFO")
