import random
import tracemalloc

from ratelimit.limiter import Limiter


def _reference(limit, window, times):
    allowed, out = [], []
    for t in times:
        ok = sum(1 for a in allowed if t - window < a <= t) < limit
        out.append(ok)
        if ok:
            allowed.append(t)
    return out


def test_the_window_change_of_the_report():
    limiter = Limiter(10, 60)
    times = [59.9] * 10 + [60.1] * 10 + [119.95, 120.0]
    assert [limiter.allow(t) for t in times] == _reference(10, 60, times)


def test_random_traffic_against_the_definition():
    for seed in range(150):
        rng = random.Random(seed)
        limit, window = rng.randrange(1, 6), rng.choice((1.0, 2.5, 10.0))
        t, times = 0.0, []
        for _ in range(rng.randrange(1, 80)):
            t += rng.choice((0.0, 0.1, 0.5, 1.0, 2.5, rng.random() * 3))
            times.append(round(t, 3))
        limiter = Limiter(limit, window)
        assert [limiter.allow(x) for x in times] == _reference(limit, window, times), seed


def test_memory_stays_bounded():
    limiter = Limiter(5, 1.0)
    for i in range(1_000):
        limiter.allow(i * 0.25)
    tracemalloc.start()
    before = tracemalloc.take_snapshot()
    for i in range(1_000, 101_000):
        limiter.allow(i * 0.25)
    after = tracemalloc.take_snapshot()
    tracemalloc.stop()
    grown = sum(stat.size_diff for stat in after.compare_to(before, "filename"))
    assert grown < 256 * 1024, grown
