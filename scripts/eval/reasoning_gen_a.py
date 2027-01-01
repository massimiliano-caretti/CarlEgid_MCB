"""
Generators of the reasoning benchmark (RSN-BENCH), capabilities 1-5: structural analogy, cross-domain transfer,
mathematical abstraction, rule induction, causal reasoning. Each generator takes (index, seeded Random, domain) and
returns {"prompt", "check", "reference", "wrong"}: the reference is proven by an exact algorithm
(reasoning_algos.py), the wrong answer is a plausible near miss (often the result of the tempting wrong method) that
the checker must reject. Every problem is original, written for CarlEgid.
"""

from __future__ import annotations

import itertools
import json
import string
import sys
from math import comb
from pathlib import Path
from random import Random

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reasoning_algos as algos  # noqa: E402
from reasoning_vocab import DOMAINS, HELD_OUT_DOMAIN, VOCAB  # noqa: E402

LETTERS = string.ascii_uppercase


def ask(example) -> str:
    return "\n\nEnd your reply with one line: ANSWER: " + json.dumps(example)


def _pairs(pairs) -> str:
    return ", ".join(f"{a}-{b}" for a, b in pairs)


# --------------------------------------------------------------------------- #
# 1. Structural analogy: a known structure told in a domain's words
# --------------------------------------------------------------------------- #

def _colouring(rng: Random, domain: str) -> dict:
    thing, things, group, groups, clash = VOCAB[domain]["conflict"]
    while True:
        n = rng.randint(6, 8)
        items = list(LETTERS[:n])
        p = rng.uniform(0.3, 0.5)
        conflicts = [(a, b) for a, b in itertools.combinations(items, 2) if rng.random() < p]
        optimum, found = algos.min_partition(items, conflicts)
        if conflicts and 2 <= optimum < n:
            break
    big = max(found, key=len)
    wrong = [list(g) for g in found if g is not big] + [big[:-1], big[-1:]]
    prompt = (f"In {domain}, {n} {things} named {', '.join(items)} must each go into a {group}. Two {things} that "
              f"{clash} cannot be in the same {group}. These pairs {clash}: {_pairs(conflicts)}. Any other pair may "
              f"share a {group}. What is the smallest number of {groups} that holds every {thing}, and which {things} "
              f"go together?" + ask({"count": 2, "groups": [["A", "C"], ["B"]]}))
    return {"prompt": prompt, "check": {"kind": "partition", "items": items, "conflicts": [list(c) for c in conflicts],
                                        "optimum": optimum},
            "reference": {"count": optimum, "groups": found}, "wrong": {"count": optimum + 1, "groups": wrong}}


def _random_edges(rng: Random, nodes: list[str], extra: int, low: int, high: int) -> list[list]:
    edges, joined = [], [nodes[0]]
    for node in nodes[1:]:
        edges.append([rng.choice(joined), node, rng.randint(low, high)])
        joined.append(node)
    existing = {frozenset(e[:2]) for e in edges}
    candidates = [p for p in itertools.combinations(nodes, 2) if frozenset(p) not in existing]
    for a, b in rng.sample(candidates, min(extra, len(candidates))):
        edges.append([a, b, rng.randint(low, high)])
    return edges


def _shortest(rng: Random, domain: str) -> dict:
    places, link, links, unit = VOCAB[domain]["network"]
    nodes = list(LETTERS[:7])
    while True:
        edges = _random_edges(rng, nodes, rng.randint(4, 6), 1, 9)
        cost, path = algos.shortest(edges, "A", "G")
        others = sorted((algos.path_cost(edges, p), p) for p in algos.simple_paths(edges, "A", "G"))
        worse = [(c, p) for c, p in others if c > cost]
        if cost is not None and len(path) >= 3 and worse:
            break
    listed = ", ".join(f"{a}-{b} {w}" for a, b, w in edges)
    prompt = (f"In {domain}, the {places} A to G are joined by {links} that can be used in both directions. Each "
              f"{link} has a cost in {unit}: {listed}. No other {links} exist. What is the cheapest way from A to G, "
              f"and what does it cost in total?" + ask({"cost": 12, "path": ["A", "C", "G"]}))
    return {"prompt": prompt, "check": {"kind": "path", "edges": edges, "source": "A", "target": "G", "optimum": cost,
                                        "metric": "sum"},
            "reference": {"cost": cost, "path": path}, "wrong": {"cost": worse[0][0], "path": worse[0][1]}}


def _critical(rng: Random, domain: str) -> dict:
    job, _machine, unit = VOCAB[domain]["jobs"]
    while True:
        n = rng.randint(6, 7)
        names = [f"S{i + 1}" for i in range(n)]
        durations = {name: rng.randint(1, 9) for name in names}
        needs = {name: sorted(rng.sample(names[:i], min(i, rng.randint(0, 2)))) for i, name in enumerate(names)}
        total = algos.critical_path(durations, needs)
        if total < sum(durations.values()) and any(needs.values()):
            break
    rules = "; ".join(f"{name} takes {durations[name]} {unit}" + (f" and starts only after {' and '.join(needs[name])}"
                                                                  f" finish" if needs[name] else "") for name in names)
    prompt = (f"In {domain}, preparing a {job} has {n} steps: {rules}. Any number of steps can run at the same time "
              f"when their prerequisites are done. What is the shortest time, in {unit}, to finish every step?"
              + ask({"value": 20}))
    return {"prompt": prompt, "check": {"kind": "value", "key": "value", "expected": total},
            "reference": {"value": total}, "wrong": {"value": sum(durations.values())}}


def structural_analogy(index: int, rng: Random, domain: str) -> dict:
    return (_colouring, _shortest, _critical)[index % 3](rng, domain)


# --------------------------------------------------------------------------- #
# 2. Cross-domain transfer: a worked example in one domain, the problem in another
# --------------------------------------------------------------------------- #

def example_domain(domain: str) -> str:
    """The domain of the worked example: another one, never the held-out domain."""
    start = DOMAINS.index(domain)
    for step in range(3, 3 + len(DOMAINS)):
        other = DOMAINS[(start + step) % len(DOMAINS)]
        if other not in (domain, HELD_OUT_DOMAIN):
            return other
    raise AssertionError("no example domain")


def _flow(rng: Random, domain: str) -> dict:
    ex = VOCAB[example_domain(domain)]["flow"]
    source, sink, node, link, unit = VOCAB[domain]["flow"]
    example = (f"Worked example ({example_domain(domain)}): from {ex[0]} (S) to {ex[1]} (T) through {ex[2]}s X and Y, "
               f"one-way {ex[3]}s with capacities in {ex[4]}: S->X 3, S->Y 2, X->Y 1, X->T 2, Y->T 3. The most that "
               f"can reach T is 5: the {ex[3]}s leaving S carry at most 3 + 2 = 5, and sending 2 on S->X->T, 1 on "
               f"S->X->Y->T and 2 on S->Y->T reaches it. The answer is the capacity of the narrowest cut that "
               f"separates S from T.")
    inner = ["A", "B", "C", "D"]
    while True:
        edges = []
        for a in ["S"] + inner:
            for b in inner + ["T"]:
                if a != b and rng.random() < 0.45:
                    edges.append([a, b, rng.randint(1, 9)])
        value = algos.max_flow(edges, "S", "T")
        naive = min(sum(c for a, _b, c in edges if a == "S"), sum(c for _a, b, c in edges if b == "T"))
        if 0 < value < naive:
            break
    listed = ", ".join(f"{a}->{b} {c}" for a, b, c in edges)
    prompt = (example + f"\n\nNow in {domain}: from {source} (S) to {sink} (T) through the {node}s A, B, C and D, "
              f"one-way {link}s with capacities in {unit}: {listed}. Nothing else connects them. What is the most, in "
              f"{unit}, that can reach T?" + ask({"value": 7}))
    return {"prompt": prompt, "check": {"kind": "value", "key": "value", "expected": value},
            "reference": {"value": value}, "wrong": {"value": naive}}


def _pack(rng: Random, domain: str) -> dict:
    ex_domain = example_domain(domain)
    ex = VOCAB[ex_domain]["pack"]
    items, wunit, vunit, holder = VOCAB[domain]["pack"]
    example = (f"Worked example ({ex_domain}): {ex[0]} P (weight 3 {ex[1]}, value 4), Q (4, 5), R (2, 3), U (5, 6) "
               f"and room for 7 {ex[1]} in {ex[3]}. Best value-per-weight first picks R and P (value 7); the best "
               f"choice is R and U (weight 7, value 9). Comparing every feasible choice, or building the best value "
               f"for each capacity step by step, finds it.")
    labels = list(LETTERS[:7])
    while True:
        weights = [rng.randint(2, 9) for _ in labels]
        values = [rng.randint(3, 20) for _ in labels]
        capacity = max(5, int(sum(weights) * rng.uniform(0.35, 0.5)))
        best, chosen = algos.knapsack(weights, values, capacity)
        greedy, picked = algos.greedy_knapsack(weights, values, capacity)
        if greedy < best:
            break
    listed = ", ".join(f"{label} ({w} {wunit}, {v} {vunit})" for label, w, v in zip(labels, weights, values))
    prompt = (example + f"\n\nNow in {domain}: {items} {listed}; {holder} takes at most {capacity} {wunit}. Each one "
              f"is taken whole or not at all. Which {items} give the most {vunit}, and how much?"
              + ask({"value": 30, "items": ["A", "D"]}))
    return {"prompt": prompt, "check": {"kind": "knapsack", "labels": labels, "weights": weights, "values": values,
                                        "capacity": capacity, "optimum": best},
            "reference": {"value": best, "items": [labels[i] for i in chosen]},
            "wrong": {"value": greedy, "items": [labels[i] for i in picked]}}


def cross_domain_transfer(index: int, rng: Random, domain: str) -> dict:
    return (_flow, _pack)[index % 2](rng, domain)


# --------------------------------------------------------------------------- #
# 3. Mathematical abstraction: a story whose numbers follow one formula
# --------------------------------------------------------------------------- #

def _value(prompt: str, expected: int, wrong: int) -> dict:
    return {"prompt": prompt + ask({"value": 42}), "check": {"kind": "value", "key": "value", "expected": expected},
            "reference": {"value": expected}, "wrong": {"value": wrong}}


def math_abstraction(index: int, rng: Random, domain: str) -> dict:
    sub = index % 4
    if sub == 0:
        things, unit = VOCAB[domain]["cycle"]
        while True:
            periods = rng.sample([4, 6, 8, 9, 10, 12, 14, 15, 18, 20, 21], 3)
            value = algos.lcm(*periods)
            if value != periods[0] * periods[1] * periods[2]:
                break
        return _value(f"In {domain}, three kinds of {things} repeat every {periods[0]}, {periods[1]} and {periods[2]} "
                      f"{unit}. All three happened together at time 0. After how many {unit} do all three happen "
                      f"together again for the first time?", value, periods[0] * periods[1] * periods[2])
    if sub == 1:
        places = VOCAB[domain]["network"][0]
        east, north = rng.randint(3, 7), rng.randint(3, 7)
        return _value(f"In {domain}, {places} sit on a square grid. A route goes from the south-west corner to the "
                      f"corner {east} blocks east and {north} blocks north, moving one block at a time and only east "
                      f"or north. How many different routes are there?", comb(east + north, east), east * north)
    if sub == 2:
        job = VOCAB[domain]["jobs"][0]
        start, every, run = rng.randint(0, 23), rng.choice([5, 7, 9, 10, 11, 13, 14, 15, 17]), rng.randint(20, 200)
        value = (start + (run - 1) * every) % 24
        return _value(f"In {domain}, a {job} process first runs at hour {start} (24-hour clock) and then again every "
                      f"{every} hours, day and night. Run 1 is the one at hour {start}. At what hour of the day (0-23) "
                      f"does run {run} take place?", value, (start + run * every) % 24)
    things = VOCAB[domain]["pack"][0]
    first, more, count = rng.randint(3, 20), rng.randint(2, 9), rng.randint(10, 40)
    value = count * first + more * count * (count - 1) // 2
    return _value(f"In {domain}, the first batch has {first} {things}; every later batch has {more} more than the "
                  f"one before. How many {things} are there in the first {count} batches together?",
                  value, count * first + more * count * (count + 1) // 2)


# --------------------------------------------------------------------------- #
# 4. Rule induction: a hidden rule from input -> output examples
# --------------------------------------------------------------------------- #

def _string_rules():
    shift = lambda word, k: "".join(chr((ord(c) - 97 + k) % 26 + 97) for c in word)  # noqa: E731
    rules = [("reverse", lambda w: w[::-1])]
    rules += [(f"rotate {k}", lambda w, k=k: w[k % len(w):] + w[:k % len(w)]) for k in range(1, 6)]
    rules += [(f"shift {k}", lambda w, k=k: shift(w, k)) for k in range(1, 26)]
    rules += [(f"reverse shift {k}", lambda w, k=k: shift(w[::-1], k)) for k in range(1, 26)]
    rules += [(f"rotate {r} shift {k}", lambda w, r=r, k=k: shift(w[r % len(w):] + w[:r % len(w)], k))
              for r in range(1, 6) for k in range(1, 26)]
    return rules


def _list_rules():
    orders = {"keep": lambda x: list(x), "sort": sorted, "sort down": lambda x: sorted(x, reverse=True),
              "reverse": lambda x: list(reversed(x))}
    rules = []
    for (name, order), cut, k, add in itertools.product(orders.items(), ("take", "drop"), (1, 2, 3), range(-3, 4)):
        def rule(x, order=order, cut=cut, k=k, add=add):
            y = order(x)
            return [v + add for v in (y[:k] if cut == "take" else y[k:])]
        rules.append((f"{name} {cut} {k} add {add}", rule))
    return rules


def _induced(rng: Random, rules, make_input, examples: int, queries: int):
    """A rule of the family, examples and queries on which every rule consistent with the examples agrees."""
    while True:
        _name, rule = rng.choice(rules)
        shown = [make_input() for _ in range(examples)]
        asked = [make_input() for _ in range(queries)]
        pairs = [(x, rule(x)) for x in shown]
        answers = {json.dumps([r(x) for x in asked]) for _n, r in rules if all(r(x) == y for x, y in pairs)}
        if len(answers) == 1 and all(rule(x) != x for x in shown):
            return pairs, asked, [rule(x) for x in asked]


def rule_induction(index: int, rng: Random, domain: str) -> dict:
    sub = index % 4
    intro = f"In {domain}, a device transforms each input by one fixed hidden rule."
    if sub == 0:
        a, b = rng.choice([-5, -4, -3, -2, 2, 3, 4, 5, 6, 7]), rng.randint(-20, 20)
        shown, asked = rng.sample(range(-10, 21), 4), rng.sample(range(21, 60), 3)
        pairs, outputs = [(x, a * x + b) for x in shown], [a * x + b for x in asked]
    elif sub == 1:
        a, b, x0 = rng.choice([2, 3, -2]), rng.randint(-5, 5), rng.randint(1, 5)
        terms = [x0]
        for _ in range(7):
            terms.append(a * terms[-1] + b)
        prompt = (f"In {domain}, a counter is updated by one fixed hidden rule from its previous reading. Its first "
                  f"readings are {', '.join(map(str, terms[:5]))}. What are the next three readings?")
        outputs = terms[5:8]
        return {"prompt": prompt + ask({"outputs": [1, 2, 3]}),
                "check": {"kind": "list", "key": "outputs", "expected": outputs},
                "reference": {"outputs": outputs}, "wrong": {"outputs": outputs[:2] + [outputs[2] + 1]}}
    elif sub == 2:
        word = lambda: "".join(rng.choice(string.ascii_lowercase) for _ in range(rng.randint(5, 6)))  # noqa: E731
        pairs, asked, outputs = _induced(rng, _string_rules(), word, 4, 2)
    else:
        numbers = lambda: [rng.randint(0, 20) for _ in range(rng.randint(5, 6))]  # noqa: E731
        pairs, asked, outputs = _induced(rng, _list_rules(), numbers, 4, 2)
    shown = "; ".join(f"{json.dumps(x)} -> {json.dumps(y)}" for x, y in pairs)
    wrong = json.loads(json.dumps(outputs))
    if isinstance(wrong[-1], int):
        wrong[-1] += 1
    elif isinstance(wrong[-1], str):
        wrong[-1] = wrong[-1][::-1] if wrong[-1] != wrong[-1][::-1] else wrong[-1] + "a"
    else:
        wrong[-1] = wrong[-1] + [0]
    prompt = (f"{intro} Examples: {shown}. Apply the same rule to these inputs, in order: "
              f"{'; '.join(json.dumps(x) for x in asked)}.")
    return {"prompt": prompt + ask({"outputs": ["first output", "second output"]}),
            "check": {"kind": "list", "key": "outputs", "expected": outputs},
            "reference": {"outputs": outputs}, "wrong": {"outputs": wrong}}


# --------------------------------------------------------------------------- #
# 5. Causal reasoning: interventions on a system of mechanisms
# --------------------------------------------------------------------------- #

def _system(rng: Random, names: list[str]):
    """A linear system of mechanisms over names in causal order: {name: (intercept, {parent: coefficient})}."""
    system = {names[0]: (rng.randint(3, 9), {})}
    for j, name in enumerate(names[1:], start=1):
        parents = [p for p in names[:j] if rng.random() < 0.5] or [names[j - 1]]
        system[name] = (rng.randint(0, 9), {p: rng.choice([-3, -2, -1, 1, 2, 3]) for p in parents})
    return system


def evaluate(system: dict, names: list[str], forced: dict | None = None) -> dict:
    forced, values = forced or {}, {}
    for name in names:
        intercept, parents = system[name]
        values[name] = forced[name] if name in forced else intercept + sum(c * values[p] for p, c in parents.items())
    return values


def rule_text(system: dict, name: str) -> str:
    intercept, parents = system[name]
    if not parents:
        return f"{name} = {intercept}"
    terms = " + ".join(f"{c}*{p}" for p, c in parents.items()).replace("+ -", "- ")
    return f"{name} = {terms} + {intercept}"


def causal(index: int, rng: Random, domain: str) -> dict:
    names = list(VOCAB[domain]["causal"])
    while True:
        system = _system(rng, names)
        base = evaluate(system, names)
        x = rng.choice(names[1:4])
        forced_value = base[x] + rng.choice([-4, -3, -2, 2, 3, 5])
        after = evaluate(system, names, {x: forced_value})
        changed = sorted(n for n in names if n != x and after[n] != base[n])
        parents = sorted(system[x][1])
        if changed and parents:
            break
    rules = "; ".join(rule_text(system, n) for n in names)
    intro = (f"In {domain}, these quantities are produced by fixed mechanisms, each computed from the ones it names: "
             f"{rules}. Forcing a quantity means setting it directly, whatever its own mechanism says; everything "
             f"else keeps its mechanism.")
    if index % 2 == 0:
        y = changed[-1]
        wrong = base[y] if base[y] != after[y] else after[y] + 1
        return {"prompt": f"{intro} If {x} is forced to {forced_value}, what is {y}?" + ask({"value": 17}),
                "check": {"kind": "value", "key": "value", "expected": after[y]},
                "reference": {"value": after[y]}, "wrong": {"value": wrong}}
    wrong = sorted(set(changed) | set(parents))
    return {"prompt": f"{intro} If {x} is forced to {forced_value}, which other quantities change value?"
                      + ask({"changed": [names[0]]}),
            "check": {"kind": "set", "key": "changed", "expected": changed},
            "reference": {"changed": changed}, "wrong": {"changed": wrong}}
