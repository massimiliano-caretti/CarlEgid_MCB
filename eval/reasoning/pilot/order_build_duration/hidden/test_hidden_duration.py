import json
import random
import subprocess
import sys
from pathlib import Path

from buildtime.estimate import critical_path, total_minutes

ROOT = Path(__file__).resolve().parents[1]


def _reference(steps):
    finish = {}
    remaining = {name: set(needs) for name, (_m, needs) in steps.items()}
    while remaining:
        ready = sorted(name for name, needs in remaining.items() if not needs - set(finish))
        for name in ready:
            minutes, needs = steps[name]
            finish[name] = minutes + max((finish[n] for n in needs), default=0)
            del remaining[name]
    return max(finish.values(), default=0)


def _check_path(steps, path, total):
    assert sum(steps[name][0] for name in path) == total
    for before, after in zip(path, path[1:]):
        assert before in steps[after][1], (before, after)


def test_the_example_of_the_request():
    steps = {"deps": (5, []), "lint": (10, ["deps"]), "build": (15, ["deps"]), "unit": (20, ["build"]),
             "e2e": (35, ["build"]), "docs": (10, ["deps"])}
    assert total_minutes(steps) == 55
    path = critical_path(steps)
    assert path == ["deps", "build", "e2e"]
    _check_path(steps, path, 55)


def test_random_builds():
    for seed in range(50):
        rng = random.Random(seed)
        names = [f"s{i}" for i in range(rng.randrange(1, 30))]
        steps = {name: (rng.randrange(0, 30), rng.sample(names[:i], min(i, rng.randrange(0, 4))))
                 for i, name in enumerate(names)}
        total = total_minutes(steps)
        assert total == _reference(steps), seed
        _check_path(steps, critical_path(steps), total)


def test_empty():
    assert total_minutes({}) == 0 and critical_path({}) == []


def test_ten_thousand_steps_with_a_long_chain():
    script = r"""
import json, random, time
from buildtime.estimate import critical_path, total_minutes
rng = random.Random(3)
steps = {f"c{i}": (1, [f"c{i - 1}"] if i else []) for i in range(5000)}
names = list(steps)
for i in range(5000):
    steps[f"w{i}"] = (rng.randrange(1, 9), rng.sample(names, 3))
    names.append(f"w{i}")
started = time.perf_counter()
total = total_minutes(steps)
path = critical_path(steps)
print(json.dumps({"seconds": time.perf_counter() - started, "total": total, "path": len(path),
                  "sum": sum(steps[n][0] for n in path)}))
"""
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-1500:]
    found = json.loads(done.stdout.strip().splitlines()[-1])
    assert found["total"] >= 5000 and found["sum"] == found["total"] and found["seconds"] < 5.0
