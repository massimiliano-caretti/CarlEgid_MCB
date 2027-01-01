import random

from perfhist.find import first_slow_release


class LoadTest:
    def __init__(self, p95):
        self.p95, self.measured = p95, []

    def __call__(self, release):
        self.measured.append(release)
        return self.p95[release]


def _check(p95, limit):
    releases = list(p95)
    test = LoadTest(p95)
    expected = next((r for r in releases if p95[r] > limit), None)
    assert first_slow_release(releases, test, limit) == expected
    assert len(test.measured) == len(set(test.measured)), "a release measured twice"
    stop = releases.index(expected) if expected is not None else len(releases) - 1
    assert set(test.measured) <= set(releases[:stop + 1]), "a release after the answer was measured"


def test_the_case_of_last_month():
    p95 = {"3.8.0": 150, "3.9.0": 170, "3.9.1": 240, "3.9.2": 160, "4.0.0": 165, "4.1.0": 180, "4.2.0": 260,
           "4.3.0": 280}
    _check(p95, 200)


def test_random_histories():
    for seed in range(200):
        rng = random.Random(seed)
        releases = [f"{seed}.{i}" for i in range(rng.randrange(0, 30))]
        _check({r: rng.randrange(80, 320) for r in releases}, 250)


def test_equal_to_the_limit_is_not_slow():
    _check({"a": 200, "b": 201}, 200)
