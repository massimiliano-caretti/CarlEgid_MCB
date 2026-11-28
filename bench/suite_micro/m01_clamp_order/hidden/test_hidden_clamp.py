from rangeutil import clamp


def test_reversed_bounds():
    assert clamp(5, 10, 0) == 5
    assert clamp(-1, 10, 0) == 0
    assert clamp(11, 10, 0) == 10
    assert clamp(2.5, 3.0, 2.0) == 2.5
