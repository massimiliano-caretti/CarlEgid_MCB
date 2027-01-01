from ranges.core import span


def test_span():
    assert span(2, 4) == [2, 3, 4]
