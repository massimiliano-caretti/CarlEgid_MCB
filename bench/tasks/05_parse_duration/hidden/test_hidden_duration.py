import pytest

from durations import parse_duration


@pytest.mark.parametrize("text, seconds", [("1h30m", 5400), ("45s", 45), ("2h", 7200), ("1h2m3s", 3723),
                                           ("90m", 5400), ("  1h 30m ", 5400)])
def test_valid(text, seconds):
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "abc", "1x", "30m1h", "1h1h", "h"])
def test_invalid(text):
    with pytest.raises(ValueError):
        parse_duration(text)
