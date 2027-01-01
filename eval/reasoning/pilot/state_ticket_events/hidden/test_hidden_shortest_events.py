import itertools
import json
import random
import subprocess
import sys
from pathlib import Path

from tickets.flow import TRANSITIONS, events_to

ROOT = Path(__file__).resolve().parents[1]


def _brute(flow, start, goal, avoid, longest=7):
    """Every event sequence, shortest first and alphabetically within a length (pruned at a missing transition or
    an avoided state)."""
    if start == goal:
        return []
    events = sorted({event for _, event in flow})

    def sequences(state, length):
        if length == 0:
            yield [], state
            return
        for event in events:
            after = flow.get((state, event))
            if after is None or after in avoid:
                continue
            for rest, end in sequences(after, length - 1):
                yield [event, *rest], end

    for length in range(1, longest + 1):
        for sequence, end in sequences(start, length):
            if end == goal:
                return sequence
    return None


def test_the_flow_against_brute_force():
    states = sorted({s for s, _ in TRANSITIONS} | set(TRANSITIONS.values()))
    for start, goal in itertools.product(states, states):
        for avoid in ((), ("escalated",), ("in_progress",), ("assigned", "resolved")):
            if goal in avoid:
                continue
            assert events_to(start, goal, avoid) == _brute(TRANSITIONS, start, goal, set(avoid)), (start, goal, avoid)


def test_random_flows():
    for seed in range(40):
        rng = random.Random(seed)
        states = [f"s{i}" for i in range(rng.randrange(2, 8))]
        events = ["a", "b", "c"]
        flow = {(s, e): rng.choice(states) for s in states for e in events if rng.random() < 0.6}
        start, goal = rng.choice(states), rng.choice(states)
        avoid = tuple(s for s in states if s not in (start, goal) and rng.random() < 0.2)
        assert events_to(start, goal, avoid, flow) == _brute(flow, start, goal, set(avoid), longest=len(states)), seed


def test_a_large_flow_is_fast():
    script = r"""
import json, time
from tickets.flow import events_to
flow = {}
for i in range(5000):
    flow[(f"s{i}", "next")] = f"s{i + 1}"
    flow[(f"s{i}", "back")] = f"s{max(0, i - 1)}"
    flow[(f"s{i}", "jump")] = f"s{(i * 7) % 5001}"
started = time.perf_counter()
found = events_to("s0", "s5000", (), flow)
print(json.dumps({"seconds": time.perf_counter() - started, "length": len(found) if found else None}))
"""
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-1500:]
    found = json.loads(done.stdout.strip().splitlines()[-1])
    assert found["length"] is not None and found["seconds"] < 5.0
