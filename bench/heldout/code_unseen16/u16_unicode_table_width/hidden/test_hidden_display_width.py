import unicodedata

import pytest

from tabula import display_width, render, truncate


def width(text):
    total = 0
    for ch in text:
        if unicodedata.combining(ch):
            continue
        total += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return total


CREME = "Cre\u0300me bru\u0302le\u0301e"          # decomposed accents
CITY = "東京都"


@pytest.mark.parametrize("text, expected", [("abc", 3), (CITY, 6), ("ＡＢ", 4), (CREME, 12), ("e\u0301", 1),
                                            ("x東y", 4), ("", 0)])
def test_display_width(text, expected):
    assert display_width(text) == expected


def test_columns_line_up():
    table = render([[CITY, "Tokyo", 13960000], [CREME, "dolce", 7], ["Zürich", "城", 421000]],
                   ["nome", "城市", "n"], align=["left", "center", "right"])
    lines = table.split("\n")
    assert len({width(line) for line in lines}) == 1, table
    for line in lines[1:2] + lines[3:-1]:
        starts = [width(line[: index]) for index, ch in enumerate(line) if ch == "|"]
        assert starts == [0, 15, 23, 34], (line, starts)


@pytest.mark.parametrize("text, limit, expected", [
    ("東京都庁舎", 6, "東京…"),
    ("ab東京", 4, "ab…"),
    (CREME, 6, "Cre\u0300me…"),
    ("xy\u0301z", 2, "x…"),
    (CITY, 6, CITY),
    ("e\u0301e\u0301e\u0301", 3, "e\u0301e\u0301e\u0301"),
])
def test_truncate_by_display_width(text, limit, expected):
    assert truncate(text, limit) == expected
    assert width(truncate(text, limit)) <= limit


def test_truncated_table_aligned():
    table = render([["東京都庁舎ビル", "ok"], ["Bru\u0302le\u0301e", "ok"]], ["name", "s"], max_width=7)
    lines = table.split("\n")
    assert len({width(line) for line in lines}) == 1, table
    assert "| 東京都… | ok |" in lines
