"""
Generators of the reasoning benchmark (RSN-BENCH), capabilities 6-10: counterfactuals, backward planning, algorithm
invention, combined constraints and misleading analogies (a problem that looks like a known method whose
applicability condition fails, so the tempting method gives the wrong answer: that answer is the "wrong" one the
checker must reject). Same contract as reasoning_gen_a.py.
"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path
from random import Random

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reasoning_algos as algos  # noqa: E402
from reasoning_checkers import holds  # noqa: E402
from reasoning_gen_a import LETTERS, _random_edges, _system, ask, evaluate, rule_text  # noqa: E402
from reasoning_vocab import VOCAB  # noqa: E402


def _value(prompt: str, expected, wrong) -> dict:
    return {"prompt": prompt + ask({"value": 42}), "check": {"kind": "value", "key": "value", "expected": expected},
            "reference": {"value": expected}, "wrong": {"value": wrong}}


# --------------------------------------------------------------------------- #
# 6. Counterfactuals: what would have happened, today's particulars kept
# --------------------------------------------------------------------------- #

def _abduction(rng: Random, domain: str) -> dict:
    names = list(VOCAB[domain]["causal"])
    while True:
        system = _system(rng, names)
        extra = {n: rng.choice([-4, -3, -2, -1, 1, 2, 3, 4]) for n in names[1:]}
        observed: dict = {}
        for name in names:
            intercept, parents = system[name]
            observed[name] = intercept + sum(c * observed[p] for p, c in parents.items()) + extra.get(name, 0)
        x = rng.choice(names[:3])
        new = observed[x] + rng.choice([-3, -2, 2, 4])
        after: dict = {}
        for name in names:
            intercept, parents = system[name]
            after[name] = new if name == x else intercept + sum(c * after[p] for p, c in parents.items()) + \
                extra.get(name, 0)
        naive = evaluate(system, names, {x: new})
        y = names[-1]
        if after[y] != observed[y] and naive[y] != after[y]:
            break
    rules = "; ".join(rule_text(system, n) + (" + (its own unknown fixed amount for today)" if n != names[0] else "")
                      for n in names)
    seen = ", ".join(f"{n} = {observed[n]}" for n in names)
    prompt = (f"In {domain}, these quantities follow fixed mechanisms: {rules}. Today's observed values were: {seen}. "
              f"Had {x} been {new} today, with everything else particular to today unchanged (the same unknown "
              f"amounts), what would {y} have been?")
    return _value(prompt, after[y], naive[y])


def _late_jobs(durations: list[int], deadlines: list[int]) -> int:
    clock, late = 0, 0
    for duration, deadline in zip(durations, deadlines):
        clock += duration
        late += clock > deadline
    return late


def _schedule(rng: Random, domain: str) -> dict:
    job, machine, unit = VOCAB[domain]["jobs"]
    while True:
        durations = [rng.randint(2, 9) for _ in range(6)]
        finish = list(itertools.accumulate(durations))
        deadlines = [f + rng.randint(-4, 5) for f in finish]
        k, cut = rng.randint(0, 3), rng.randint(2, 5)
        cut = min(cut, durations[k] - 1)
        changed = list(durations)
        changed[k] -= cut
        before, after = _late_jobs(durations, deadlines), _late_jobs(changed, deadlines)
        if cut > 0 and before != after:
            break
    listed = "; ".join(f"{job} {i + 1}: {d} {unit}, due at {dl}" for i, (d, dl) in enumerate(zip(durations,
                                                                                                    deadlines)))
    prompt = (f"In {domain}, one {machine} handled six of {job}s one after another, in this order, starting at time "
              f"0 with no pause: {listed}. A {job} is late when it finishes after its due time; {before} were late. "
              f"Had {job} {k + 1} taken {cut} {unit} less, with the same order and due times, how many would have "
              f"been late?")
    return _value(prompt, after, before)


def counterfactual(index: int, rng: Random, domain: str) -> dict:
    return (_abduction, _schedule)[index % 2](rng, domain)


# --------------------------------------------------------------------------- #
# 7. Backward planning: the shortest way to a goal
# --------------------------------------------------------------------------- #

def _plan_problem(prompt: str, spec: dict, plan: list[str]) -> dict:
    return {"prompt": prompt + ask({"plan": ["first move", "second move"]}), "check": {"kind": "plan", **spec},
            "reference": {"plan": plan}, "wrong": {"plan": plan[:-1]}}


def backward_planning(index: int, rng: Random, domain: str) -> dict:
    if index % 2 == 0:
        machine = VOCAB[domain]["jobs"][1]
        while True:
            factor, minus = rng.choice([2, 3]), rng.randint(1, 5)
            ops = [[f"+{a}", "add", a] for a in rng.sample(range(1, 10), 2)]
            ops += [[f"x{factor}", "mul", factor], [f"-{minus}", "sub", minus]]
            start = rng.randint(1, 9)
            moves = algos.number_moves({name: (kind, amount) for name, kind, amount in ops})
            target = start
            for _ in range(rng.randint(5, 8)):
                target = rng.choice(moves(target))[1]
            plan = algos.bfs_plan(start, lambda v, t=target: v == t, moves, 12)
            if plan is not None and len(plan) >= 4:
                break
        buttons = ", ".join(f"'{name}' {'adds' if kind == 'add' else 'subtracts' if kind == 'sub' else 'multiplies by'}"
                            f" {amount}" for name, kind, amount in ops)
        prompt = (f"In {domain}, the counter of a {machine} shows {start}. Each button press changes it: {buttons}. "
                  f"The counter can never go below 0 or above 10000. Give the shortest sequence of presses (button "
                  f"names) that makes it show {target}.")
        return _plan_problem(prompt, {"machine": "number", "ops": ops, "start": start, "target": target,
                                      "optimum": len(plan)}, plan)
    container, content, unit = VOCAB[domain]["jugs"]
    while True:
        a, b = rng.choice([(3, 5), (4, 7), (5, 8), (3, 7), (5, 9), (4, 9), (7, 11), (6, 11), (5, 7)])
        target = rng.randint(1, b - 1)
        plan = algos.bfs_plan((0, 0), lambda s, t=target: t in s, algos.jug_moves(a, b), 20)
        if plan is not None and len(plan) >= 4 and target not in (a, b):
            break
    prompt = (f"In {domain}, two {container}s hold exactly {a} and {b} {unit} of {content} when full (A and B); they "
              f"have no marks. Allowed moves: 'fill A', 'fill B', 'empty A', 'empty B', 'pour A into B', 'pour B "
              f"into A' (pouring stops when the first is empty or the second is full). Both start empty. Give the "
              f"shortest list of moves after which one of them holds exactly {target} {unit}.")
    return _plan_problem(prompt, {"machine": "jugs", "capacities": [a, b], "start": [0, 0], "target": target,
                                  "optimum": len(plan)}, plan)


# --------------------------------------------------------------------------- #
# 8. Algorithm invention: too big to do by hand, easy with the right algorithm
# --------------------------------------------------------------------------- #

def algorithm_invention(index: int, rng: Random, domain: str) -> dict:
    sub = index % 4
    if sub == 0:
        traveller, unit, _speed = VOCAB[domain]["trip"]
        total, steps = rng.randint(30, 60), sorted(rng.sample(range(1, 8), 3))
        value = algos.count_ways(total, steps)
        return _value(f"In {domain}, {traveller} must cover exactly {total} {unit} in hops of {steps[0]}, {steps[1]} "
                      f"or {steps[2]} {unit}, in any order. How many different ordered sequences of hops are there?",
                      value, value + 1)
    if sub == 1:
        quantity = VOCAB[domain]["causal"][1]
        values = [rng.randint(1, 99) for _ in range(40)]
        value = algos.lis_length(values)
        return _value(f"In {domain}, 40 successive readings of {quantity} were: {', '.join(map(str, values))}. What "
                      f"is the length of the longest strictly increasing sequence of readings taken in their "
                      f"original order (not necessarily next to each other)?", value, value + 1)
    if sub == 2:
        quantity, k = VOCAB[domain]["causal"][4], rng.randint(3, 9)
        values = [rng.randint(-20, 50) for _ in range(30)]
        value = algos.divisible_subarrays(values, k)
        return _value(f"In {domain}, the daily changes of {quantity} over 30 days were: {', '.join(map(str, values))}."
                      f" How many runs of one or more consecutive days have a total change divisible by {k}?",
                      value, value + 1)
    things = VOCAB[domain]["pack"][0]
    while True:
        coins = sorted(rng.sample(range(2, 30), 3) + [1])
        amount = rng.randint(40, 200)
        best, greedy = algos.min_coins(amount, coins), algos.greedy_coins(amount, coins)
        if best is not None and greedy is not None and best < greedy:
            break
    return _value(f"In {domain}, {things} come only in packs of {', '.join(map(str, coins))}. What is the smallest "
                  f"number of packs that together hold exactly {amount} {things}?", best, greedy)


# --------------------------------------------------------------------------- #
# 9. Combined constraints: one assignment that keeps every rule
# --------------------------------------------------------------------------- #

def _sentence(c: list, slot: str, resource: str) -> str:
    kind, a, b = c
    return {"slot_is": f"{a} is in {slot} {b}", "slot_not": f"{a} is not in {slot} {b}",
            "before": f"{a} is in an earlier {slot} than {b}", "adjacent": f"{a} and {b} are in neighbouring {slot}s",
            "not_adjacent": f"{a} and {b} are not in neighbouring {slot}s", "uses": f"{a} has the {b} {resource}",
            "not_uses": f"{a} does not have the {b} {resource}",
            "resource_at": f"the one in {slot} {a} has the {b} {resource}",
            "resource_before": f"the one with the {a} {resource} is in an earlier {slot} than the one with the {b} "
                               f"{resource}",
            "resource_next_to": f"{a} is in a {slot} next to the one with the {b} {resource}"}[kind]


def combined_constraints(index: int, rng: Random, domain: str) -> dict:
    things, slot, resource, colours = VOCAB[domain]["slots"]
    items, colours = ["V", "W", "X", "Y", "Z"], list(colours)
    candidates = [(dict(zip(items, s)), dict(zip(items, r)))
                  for s in itertools.permutations(range(1, 6)) for r in itertools.permutations(colours)]
    truth = candidates[rng.randrange(len(candidates))]
    slots, resources = truth
    by_slot = {v: k for k, v in slots.items()}

    def proposal() -> list:
        kind = rng.choice(["slot_is", "slot_not", "before", "adjacent", "not_adjacent", "uses", "not_uses",
                           "resource_at", "resource_before", "resource_next_to"])
        x, y = rng.sample(items, 2)
        r1, r2 = rng.sample(colours, 2)
        n = rng.randint(1, 5)
        return {"slot_is": ["slot_is", x, slots[x]], "slot_not": ["slot_not", x, n], "before": ["before", x, y],
                "adjacent": ["adjacent", x, y], "not_adjacent": ["not_adjacent", x, y], "uses": ["uses", x, r1],
                "not_uses": ["not_uses", x, r1], "resource_at": ["resource_at", n, resources[by_slot[n]]],
                "resource_before": ["resource_before", r1, r2], "resource_next_to": ["resource_next_to", x, r1]}[kind]

    def mask(c: list) -> int:
        bits = 0
        for i, (s, r) in enumerate(candidates):
            if holds(c, s, r):
                bits |= 1 << i
        return bits

    chosen: list[tuple[list, int]] = []
    alive = (1 << len(candidates)) - 1
    while bin(alive).count("1") > 1:
        c = proposal()
        if not holds(c, slots, resources) or any(c == old for old, _m in chosen):
            continue
        bits = mask(c)
        if alive & bits != alive:
            chosen.append((c, bits))
            alive &= bits
    for c, _bits in list(chosen):                     # drop the rules the others already imply
        rest = [m for old, m in chosen if old is not c]
        combined = (1 << len(candidates)) - 1
        for m in rest:
            combined &= m
        if bin(combined).count("1") == 1:
            chosen = [(old, m) for old, m in chosen if old is not c]
    constraints = [c for c, _m in chosen]
    rules = "; ".join(_sentence(c, slot, resource) for c in constraints)
    a, b = rng.sample(items, 2)
    wrong_slots = dict(slots)
    wrong_slots[a], wrong_slots[b] = slots[b], slots[a]
    prompt = (f"In {domain}, five {things} V, W, X, Y and Z each take a different {slot} from 1 to 5 and a different "
              f"{resource} among {', '.join(colours)}. The rules: {rules}. Find the {slot} and the {resource} of each "
              f"one." + ask({"slots": {"V": 1, "W": 2}, "resources": {"V": colours[0], "W": colours[1]}}))
    return {"prompt": prompt, "check": {"kind": "assignment", "items": items, "slots": 5, "resources": colours,
                                        "constraints": constraints},
            "reference": {"slots": slots, "resources": resources},
            "wrong": {"slots": wrong_slots, "resources": resources}}


# --------------------------------------------------------------------------- #
# 10. Misleading analogies: it looks like a known method, one condition fails
# --------------------------------------------------------------------------- #

def _speed(rng: Random, domain: str) -> dict:
    traveller, unit, speed = VOCAB[domain]["trip"]
    while True:
        v1, v2 = rng.randint(10, 90), rng.randint(10, 120)
        if v1 != v2 and (2 * v1 * v2) % (v1 + v2) == 0:
            break
    distance = rng.randint(20, 300)
    return _value(f"In {domain}, {traveller} goes {distance} {unit} out at a steady {v1} {speed} and comes back the "
                  f"same {distance} {unit} at a steady {v2} {speed}. What is its average speed, in {speed}, over the "
                  f"whole round trip?", 2 * v1 * v2 // (v1 + v2), (v1 + v2) / 2)


def _bottleneck(rng: Random, domain: str) -> dict:
    places, link, links, _unit = VOCAB[domain]["network"]
    nodes = list(LETTERS[:7])
    while True:
        edges = _random_edges(rng, nodes, rng.randint(4, 6), 1, 20)
        best, path = algos.best_bottleneck(edges, "A", "G")
        _cost, short = algos.shortest(edges, "A", "G")
        tempting = algos.path_cost(edges, short, "bottleneck")
        if best is not None and tempting is not None and tempting < best:
            break
    listed = ", ".join(f"{a}-{b} {w}" for a, b, w in edges)
    prompt = (f"In {domain}, the {places} A to G are joined by two-way {links}; each {link} carries at most a given "
              f"load (in tonnes): {listed}. One load travels from A to G in a single trip along one route, so the "
              f"route's weakest {link} limits it. Which route carries the heaviest load, and how heavy can it be?"
              + ask({"cost": 9, "path": ["A", "C", "G"]}))
    return {"prompt": prompt, "check": {"kind": "path", "edges": edges, "source": "A", "target": "G", "optimum": best,
                                        "metric": "bottleneck"},
            "reference": {"cost": best, "path": path}, "wrong": {"cost": tempting, "path": short}}


def _binary_search(table: list[int], limit: int) -> int:
    lo, hi = 1, len(table)
    while lo < hi:
        mid = (lo + hi) // 2
        if table[mid - 1] <= limit:
            hi = mid
        else:
            lo = mid + 1
    return lo


def _threshold(rng: Random, domain: str) -> dict:
    machine, quantity = VOCAB[domain]["jobs"][1], VOCAB[domain]["causal"][3]
    while True:
        n = rng.randint(12, 16)
        table = sorted((rng.randint(5, 60) for _ in range(n)), reverse=True)
        for _ in range(3):
            i = rng.randrange(n)
            table[i] = rng.randint(5, 60)
        limit = rng.randint(10, 40)
        passing = [s for s in range(1, n + 1) if table[s - 1] <= limit]
        if passing and _binary_search(table, limit) != passing[0]:
            break
    listed = ", ".join(f"{s}: {v}" for s, v in enumerate(table, start=1))
    return _value(f"In {domain}, a {machine} has settings 1 to {n}. Higher settings usually give a lower {quantity}. "
                  f"Measured {quantity} per setting: {listed}. A setting passes when its {quantity} is at most "
                  f"{limit}. What is the smallest setting that passes?", passing[0], _binary_search(table, limit))


def _capacity(rng: Random, domain: str) -> dict:
    thing, things, group, groups, clash = VOCAB[domain]["conflict"]
    while True:
        n, capacity = rng.randint(6, 8), rng.choice([2, 3])
        items = list(LETTERS[:n])
        conflicts = [(a, b) for a, b in itertools.combinations(items, 2) if rng.random() < 0.3]
        free, plain = algos.min_partition(items, conflicts)
        optimum, found = algos.min_partition(items, conflicts, capacity=capacity)
        if conflicts and optimum > free and max(len(g) for g in plain) > capacity:
            break
    prompt = (f"In {domain}, {n} {things} named {', '.join(items)} must each go into a {group}. Two {things} that "
              f"{clash} cannot share a {group}: {', '.join(f'{a}-{b}' for a, b in conflicts)}. Each {group} holds at "
              f"most {capacity} {things}. What is the smallest number of {groups} that holds every {thing}, and "
              f"which {things} go together?" + ask({"count": 2, "groups": [["A", "C"], ["B"]]}))
    return {"prompt": prompt, "check": {"kind": "partition", "items": items, "conflicts": [list(c) for c in conflicts],
                                        "optimum": optimum, "capacity": capacity},
            "reference": {"count": optimum, "groups": found}, "wrong": {"count": free, "groups": plain}}


def misleading_analogies(index: int, rng: Random, domain: str) -> dict:
    return (_speed, _bottleneck, _threshold, _capacity)[index % 4](rng, domain)
