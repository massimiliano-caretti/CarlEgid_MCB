from tabula import render, truncate


def test_ascii_table():
    assert render([["Pisa", 3], ["Lucca", 12]], ["city", "n"], align=["left", "right"]) == (
        "+-------+----+\n"
        "|  city | n  |\n"
        "+-------+----+\n"
        "| Pisa  |  3 |\n"
        "| Lucca | 12 |\n"
        "+-------+----+")


def test_truncate_ascii():
    assert truncate("abcdefgh", 5) == "abcd…"
    assert truncate("abc", 5) == "abc"
