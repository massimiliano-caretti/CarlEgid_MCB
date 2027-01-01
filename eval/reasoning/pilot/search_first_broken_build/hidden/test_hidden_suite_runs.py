import math

from ci.culprit import first_broken


class Suite:
    def __init__(self, builds, first_bad):
        self.bad = set(builds[first_bad:]) if first_bad is not None else set()
        self.runs = 0

    def __call__(self, build):
        self.runs += 1
        return build in self.bad


def _limit(n):
    return math.ceil(math.log2(n + 1)) + 1


def test_every_position_in_small_releases():
    for n in range(0, 40):
        builds = [f"r1.{i}" for i in range(n)]
        for first_bad in [*range(n), None]:
            suite = Suite(builds, first_bad)
            expected = builds[first_bad] if first_bad is not None else None
            assert first_broken(builds, suite) == expected, (n, first_bad)
            assert suite.runs <= _limit(n), (n, first_bad, suite.runs)


def test_five_thousand_builds():
    builds = [f"r7.{i}" for i in range(5_000)]
    for first_bad in (0, 1, 2_499, 4_998, 4_999, None):
        suite = Suite(builds, first_bad)
        assert first_broken(builds, suite) == (builds[first_bad] if first_bad is not None else None)
        assert suite.runs <= _limit(5_000)
