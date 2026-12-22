from ratelimit.limiter import Limiter


def test_basic_behaviour_kept():
    limiter = Limiter(2, 10)
    assert [limiter.allow(t) for t in (0, 0, 0, 10, 10, 10)] == [True, True, False, True, True, False]
