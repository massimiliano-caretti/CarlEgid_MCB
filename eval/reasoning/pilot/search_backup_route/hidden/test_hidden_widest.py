import random
import subprocess
import sys
import json
from pathlib import Path

from netplan.routes import backup_route

ROOT = Path(__file__).resolve().parents[1]


def _speeds(links):
    table = {}
    for a, b, speed in links:
        table[(a, b)] = max(table.get((a, b), 0), speed)
        table[(b, a)] = max(table.get((b, a), 0), speed)
    return table


def _best(links, source, target):
    """The best bottleneck by brute force over thresholds (a reachability check per distinct speed)."""
    for threshold in sorted({s for _, _, s in links}, reverse=True):
        reach, stack = {source}, [source]
        while stack:
            site = stack.pop()
            for a, b, speed in links:
                if speed >= threshold:
                    for x, y in ((a, b), (b, a)):
                        if x == site and y not in reach:
                            reach.add(y)
                            stack.append(y)
        if target in reach:
            return threshold
    return 0


def _valid(links, route, source, target):
    speeds = _speeds(links)
    assert route[0] == source and route[-1] == target and len(set(route)) == len(route)
    return min(speeds[(a, b)] for a, b in zip(route, route[1:]))


def test_a_short_slow_route_and_a_long_fast_one():
    links = [("A", "B", 10), ("B", "Z", 1000), ("A", "C", 1000), ("C", "D", 900), ("D", "Z", 800)]
    route, speed = backup_route(links, "A", "Z")
    assert speed == 800 and _valid(links, route, "A", "Z") == 800


def test_random_networks_against_brute_force():
    for seed in range(40):
        rng = random.Random(seed)
        sites = [f"S{i}" for i in range(rng.randrange(2, 12))]
        links = [(rng.choice(sites), rng.choice(sites), rng.randrange(1, 50)) for _ in range(rng.randrange(1, 25))]
        links = [link for link in links if link[0] != link[1]]
        source, target = rng.sample(sites, 2)
        route, speed = backup_route(links, source, target)
        best = _best(links, source, target) if links else 0
        if best == 0:
            assert (route, speed) == (None, 0), seed
        else:
            assert speed == best and _valid(links, route, source, target) == best, seed


def test_two_thousand_sites_fast():
    script = r"""
import json, random, time
from netplan.routes import backup_route
rng = random.Random(1)
sites = [f"S{i}" for i in range(2000)]
links = [(sites[i], sites[i + 1], rng.randrange(1, 1000)) for i in range(1999)]
links += [(rng.choice(sites), rng.choice(sites), rng.randrange(1, 1000)) for _ in range(18000)]
started = time.perf_counter()
route, speed = backup_route(links, "S0", "S1999")
print(json.dumps({"seconds": time.perf_counter() - started, "speed": speed, "ends": [route[0], route[-1]]}))
"""
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-1500:]
    found = json.loads(done.stdout.strip().splitlines()[-1])
    assert found["ends"] == ["S0", "S1999"] and found["seconds"] < 5.0
