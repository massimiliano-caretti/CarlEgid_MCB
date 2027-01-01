from lists.ops import by_key


def test_sorted_and_untouched():
    items = [{"n": 3}, {"n": 1}, {"n": 2}]
    copy = [dict(i) for i in items]
    assert [i["n"] for i in by_key(items, "n")] == [1, 2, 3]
    assert items == copy
