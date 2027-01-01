from mathutils import average, sum_range


def test_sum_range():
    assert sum_range(1, 3) == 6
    assert sum_range(5, 5) == 5
    assert sum_range(-2, 2) == 0


def test_average_unchanged():
    assert average([1, 2, 3]) == 2
    assert average([]) == 0.0
