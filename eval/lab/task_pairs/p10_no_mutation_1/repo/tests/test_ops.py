from lists.ops import without


def test_without():
    items = [1, 2, 1]
    assert without(items, 1) == [2] and items == [1, 2, 1]
