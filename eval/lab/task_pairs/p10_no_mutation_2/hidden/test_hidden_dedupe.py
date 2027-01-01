from lists.ops import dedupe


def test_dedupe_and_untouched():
    items = [3, 1, 3, 2, 1]
    assert dedupe(items) == [3, 1, 2]
    assert items == [3, 1, 3, 2, 1]
    assert dedupe(items) is not items
