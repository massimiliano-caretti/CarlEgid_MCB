from ranges.core import page_count


def test_pages():
    assert page_count(3, 5) == 3
    assert page_count(7, 7) == 1
    assert page_count(5, 3) == 0
