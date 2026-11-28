from booking.slots import free_between, merge, overlaps


def test_overlaps():
    assert overlaps((0, 10), (5, 15)) and overlaps((5, 15), (0, 10))
    assert not overlaps((0, 10), (10, 20)) and not overlaps((10, 20), (0, 10))
    assert overlaps((0, 30), (10, 20))
    assert not overlaps((0, 5), (20, 30)) and not overlaps((20, 30), (0, 5))


def test_merge():
    assert merge([]) == []
    assert merge([(30, 40), (0, 10)]) == [(0, 10), (30, 40)]
    assert merge([(0, 10), (10, 20)]) == [(0, 20)]
    assert merge([(0, 60), (10, 20)]) == [(0, 60)]
    assert merge([(5, 8), (0, 6)]) == [(0, 8)]


def test_free_between():
    assert free_between([], 480, 1080) == [(480, 1080)]
    assert free_between([(540, 600), (600, 660)], 480, 1080) == [(480, 540), (660, 1080)]
    assert free_between([(400, 500)], 480, 1080) == [(500, 1080)]
    assert free_between([(1000, 1200)], 480, 1080) == [(480, 1000)]
    assert free_between([(100, 200), (1200, 1300)], 480, 1080) == [(480, 1080)]
    assert free_between([(480, 1080)], 480, 1080) == []
