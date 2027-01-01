import heapq
import re
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest

from migrate.plan import CycleError, plan

ROOT = Path(__file__).resolve().parents[1]


def _reference(migrations):
    waiting = {name: len(set(deps)) for name, deps in migrations.items()}
    users = {name: [] for name in migrations}
    for name, deps in migrations.items():
        for dep in set(deps):
            users[dep].append(name)
    ready = [name for name, count in waiting.items() if count == 0]
    heapq.heapify(ready)
    order = []
    while ready:
        name = heapq.heappop(ready)
        order.append(name)
        for user in users[name]:
            waiting[user] -= 1
            if waiting[user] == 0:
                heapq.heappush(ready, user)
    return order


def test_the_failed_deploy():
    found = plan({"add_index_orders": ["create_orders"], "create_orders": [], "backfill_orders": ["add_index_orders"]})
    assert found == ["create_orders", "add_index_orders", "backfill_orders"]


def test_ready_ones_alphabetically():
    migrations = {"d": ["a"], "c": ["a"], "b": [], "a": [], "e": ["b", "d"]}
    assert plan(migrations) == _reference(migrations) == ["a", "b", "c", "d", "e"]


def test_random_projects():
    for seed in range(60):
        rng = random.Random(seed)
        names = [f"m{rng.randrange(10**6):06d}_{i}" for i in range(rng.randrange(1, 40))]
        ranked = rng.sample(names, len(names))                # dependencies only on earlier ones: no cycle
        migrations = {name: rng.sample(ranked[:index], min(index, rng.randrange(0, 4)))
                      for index, name in enumerate(ranked)}
        assert plan(migrations) == _reference(migrations), seed


def test_a_cycle_is_named():
    migrations = {"create_users": [], "add_roles": ["create_users", "seed_admin"], "link_roles": ["add_roles"],
                  "seed_admin": ["link_roles"], "audit_log": ["seed_admin"]}
    with pytest.raises(CycleError) as raised:
        plan(migrations)
    message = str(raised.value)
    assert all(re.search(rf"\b{name}\b", message) for name in ("add_roles", "link_roles", "seed_admin")), message


def test_a_cycle_of_one():
    with pytest.raises(CycleError):
        plan({"a": ["a"]})


def test_an_unknown_dependency():
    with pytest.raises(KeyError) as raised:
        plan({"a": ["ghost"]})
    assert "ghost" in str(raised.value)


def test_twenty_thousand_in_a_chain():
    script = r"""
import json, time
from migrate.plan import plan
names = [f"m{i:05d}" for i in range(20000)]
migrations = {names[i]: ([names[i + 1]] if i + 1 < len(names) else []) for i in range(len(names))}
started = time.perf_counter()
order = plan(migrations)
print(json.dumps({"seconds": time.perf_counter() - started, "first": order[0], "last": order[-1], "n": len(order)}))
"""
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-1500:]
    found = json.loads(done.stdout.strip().splitlines()[-1])
    assert found == {**found, "first": "m19999", "last": "m00000", "n": 20000} and found["seconds"] < 5.0
