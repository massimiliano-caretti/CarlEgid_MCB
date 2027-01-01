import pytest

from logscan.levels import normalise
from logscan.scan import count_by_level, filter_lines


def test_unknown_level_is_an_error():
    with pytest.raises(ValueError):
        normalise("verbose")
    with pytest.raises(ValueError):
        filter_lines(["t1 INFO [a] x"], "loud")


def test_counts_and_components():
    log = ["t1 info [a] x", "t2 INFO [b] y", "t3 warn [a] z", "junk"]
    assert count_by_level(log) == {"INFO": 2, "WARNING": 1}
    assert filter_lines(log, "DEBUG", component="a") == ["t1 info [a] x", "t3 warn [a] z"]
    assert filter_lines([], "ERROR") == []
