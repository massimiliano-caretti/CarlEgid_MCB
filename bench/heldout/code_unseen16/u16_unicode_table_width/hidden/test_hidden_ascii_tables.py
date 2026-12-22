import pytest

from tabula import render, truncate


def test_ascii_unchanged():
    table = render([["alpha", 1, None], ["b", 22, "x"]], ["name", "num", "note"], align=["left", "right", "center"])
    assert table == (
        "+-------+-----+------+\n"
        "|  name | num | note |\n"
        "+-------+-----+------+\n"
        "| alpha |   1 |      |\n"
        "| b     |  22 |  x   |\n"
        "+-------+-----+------+")


def test_ascii_truncation_unchanged():
    assert render([["abcdefghij"]], ["h"], max_width=4) == "+------+\n|  h   |\n+------+\n| abc… |\n+------+"
    assert truncate("abcd", 4) == "abcd"
    assert truncate("abcde", 1) == "…"
    with pytest.raises(ValueError):
        truncate("abc", 0)


def test_bad_rows():
    with pytest.raises(ValueError):
        render([["a"]], ["x", "y"])
