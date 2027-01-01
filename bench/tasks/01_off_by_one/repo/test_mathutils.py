from mathutils import sum_range


def test_sum_range_inclusive():
    assert sum_range(1, 3) == 6
