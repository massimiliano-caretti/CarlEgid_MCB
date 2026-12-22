import itertools
import random

from nightly.waves import waves


def _colourable(jobs, edges, k):
    colour = {}

    def place(index):
        if index == len(jobs):
            return True
        job = jobs[index]
        for c in range(k):
            if all(colour.get(other) != c for other in edges[job]):
                colour[job] = c
                if place(index + 1):
                    return True
                del colour[job]
        return False
    return place(0)


def _minimum(jobs, conflicts):
    edges = {job: set() for job in jobs}
    for a, b in conflicts:
        edges[a].add(b)
        edges[b].add(a)
    return next(k for k in range(0 if not jobs else 1, len(jobs) + 1) if _colourable(sorted(jobs), edges, k))


def _check(jobs, conflicts):
    found = waves(list(jobs), list(conflicts))
    assert sorted(job for wave in found for job in wave) == sorted(jobs)
    pairs = {frozenset(pair) for pair in conflicts}
    for wave in found:
        assert wave == sorted(wave) and wave
        assert not any(frozenset(pair) in pairs for pair in itertools.combinations(wave, 2)), wave
    assert [wave[0] for wave in found] == sorted(wave[0] for wave in found)
    assert len(found) == _minimum(jobs, conflicts), (jobs, conflicts, found)


def test_a_crown_of_conflicts():
    jobs = [f"j{i}{side}" for i in range(1, 6) for side in "ab"]
    conflicts = [(f"j{i}a", f"j{j}b") for i in range(1, 6) for j in range(1, 6) if i != j]
    _check(jobs, conflicts)                              # two waves, though a greedy pass in name order needs five


def test_random_nights():
    for seed in range(60):
        rng = random.Random(seed)
        jobs = [f"job{i:02d}" for i in range(rng.randrange(1, 13))]
        conflicts = [pair for pair in itertools.combinations(jobs, 2) if rng.random() < rng.choice((0.2, 0.4, 0.6))]
        _check(jobs, conflicts)


def test_no_conflicts_is_one_wave():
    assert waves(["c", "a", "b"], []) == [["a", "b", "c"]]
