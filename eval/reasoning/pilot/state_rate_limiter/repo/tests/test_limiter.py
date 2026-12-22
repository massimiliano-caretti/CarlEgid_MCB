from ratelimit.limiter import Limiter


def test_the_limit_within_one_window():
    limiter = Limiter(3, 10)
    assert [limiter.allow(t) for t in (0, 1, 2, 3)] == [True, True, True, False]


def test_a_new_window_much_later():
    limiter = Limiter(1, 10)
    assert limiter.allow(0) and not limiter.allow(5) and limiter.allow(100)
