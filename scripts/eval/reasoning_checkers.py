"""
The programmatic checkers of the reasoning benchmark (RSN-BENCH): no model judges an answer. An answer is the JSON
after the LAST "ANSWER:" of the reply; each problem's "check" names a checker kind and the data it re-verifies the
answer against. A checker re-checks validity itself (a partition is proper, a path uses existing edges, a plan reaches
the goal, an assignment keeps every constraint) and compares the claimed optimum with the proven one, so a correct
answer in another form passes and a near miss fails.

  value       {"key", "expected", "tolerance"}               a number (exact unless a tolerance is given)
  list        {"key", "expected"}                            an exact list
  set         {"key", "expected"}                            the same members in any order
  partition   {"items", "conflicts", "optimum", "capacity"?, "together"?}   {"count", "groups"}
  path        {"edges", "source", "target", "optimum", "metric" sum | bottleneck}   {"cost", "path"}
  plan        {"machine" number | jugs, "ops"? / "capacities"?, "start", "target", "optimum"}   {"plan"}
  knapsack    {"labels", "weights", "values", "capacity", "optimum"}   {"value", "items"}
  assignment  {"items", "slots", "resources", "constraints"}   {"slots": {item: n}, "resources": {item: r}}
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reasoning_algos as algos  # noqa: E402

ANSWER = re.compile(r"ANSWER\s*:\s*", re.IGNORECASE)


def extract_answer(text: str):
    """The JSON value after the last "ANSWER:" of a reply (None when there is none or it does not parse)."""
    matches = list(ANSWER.finditer(text or ""))
    if not matches:
        return None
    rest = text[matches[-1].end():].strip()
    rest = rest.strip("`").removeprefix("json").strip()
    try:
        value, _end = json.JSONDecoder().raw_decode(rest)
    except ValueError:
        return None
    return value


def _field(answer, key: str):
    if isinstance(answer, dict):
        return answer.get(key)
    return answer


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def check_value(spec: dict, answer) -> bool:
    got = _number(_field(answer, spec["key"]))
    if got is None or (isinstance(got, float) and not math.isfinite(got)):
        return False
    tolerance = float(spec.get("tolerance") or 0)
    return abs(got - spec["expected"]) <= tolerance if tolerance else got == spec["expected"]


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True)


def check_list(spec: dict, answer) -> bool:
    got = _field(answer, spec["key"])
    return isinstance(got, list) and [_canonical(v) for v in got] == [_canonical(v) for v in spec["expected"]]


def check_set(spec: dict, answer) -> bool:
    got = _field(answer, spec["key"])
    return isinstance(got, list) and len(got) == len(set(map(_canonical, got))) and \
        sorted(map(_canonical, got)) == sorted(map(_canonical, spec["expected"]))


def check_partition(spec: dict, answer) -> bool:
    if not isinstance(answer, dict):
        return False
    groups = answer.get("groups")
    if not algos.partition_ok(groups, spec["items"], [tuple(p) for p in spec["conflicts"]], spec.get("capacity"),
                              spec.get("together")):
        return False
    return answer.get("count") == len(groups) == spec["optimum"]


def check_path(spec: dict, answer) -> bool:
    if not isinstance(answer, dict):
        return False
    path = answer.get("path")
    if not isinstance(path, list) or not path or path[0] != spec["source"] or path[-1] != spec["target"]:
        return False
    cost = algos.path_cost(spec["edges"], [str(p) for p in path], spec.get("metric", "sum"))
    return cost is not None and cost == spec["optimum"] and _number(answer.get("cost")) == spec["optimum"]


def _machine(spec: dict):
    if spec["machine"] == "jugs":
        a, b = spec["capacities"]
        return algos.jug_moves(a, b), tuple(spec["start"]), lambda state: spec["target"] in state
    ops = {name: (kind, amount) for name, kind, amount in spec["ops"]}
    return algos.number_moves(ops), spec["start"], lambda state: state == spec["target"]


def check_plan(spec: dict, answer) -> bool:
    plan = _field(answer, "plan")
    if not isinstance(plan, list) or not all(isinstance(step, str) for step in plan):
        return False
    moves, start, reached = _machine(spec)
    end = algos.run_plan(start, plan, moves)
    return end is not None and reached(end) and len(plan) == spec["optimum"]


def check_knapsack(spec: dict, answer) -> bool:
    if not isinstance(answer, dict) or not isinstance(answer.get("items"), list):
        return False
    labels = spec["labels"]
    chosen = [str(x) for x in answer["items"]]
    if len(set(chosen)) != len(chosen) or any(x not in labels for x in chosen):
        return False
    index = [labels.index(x) for x in chosen]
    weight = sum(spec["weights"][i] for i in index)
    value = sum(spec["values"][i] for i in index)
    return weight <= spec["capacity"] and value == spec["optimum"] and _number(answer.get("value")) == spec["optimum"]


def holds(constraint: list, slots: dict, resources: dict) -> bool:
    """One constraint of an assignment problem (the generator states them in words; the same tuple checks them)."""
    kind, *args = constraint
    if kind == "slot_is":
        return slots[args[0]] == args[1]
    if kind == "slot_not":
        return slots[args[0]] != args[1]
    if kind == "before":
        return slots[args[0]] < slots[args[1]]
    if kind == "adjacent":
        return abs(slots[args[0]] - slots[args[1]]) == 1
    if kind == "not_adjacent":
        return abs(slots[args[0]] - slots[args[1]]) != 1
    if kind == "uses":
        return resources[args[0]] == args[1]
    if kind == "not_uses":
        return resources[args[0]] != args[1]
    by_resource = {v: k for k, v in resources.items()}
    if kind == "resource_at":                       # the thing in slot n uses resource r
        return resources[{v: k for k, v in slots.items()}[args[0]]] == args[1]
    if kind == "resource_before":                   # the holder of r1 comes before the holder of r2
        return slots[by_resource[args[0]]] < slots[by_resource[args[1]]]
    if kind == "resource_next_to":                  # thing x sits next to the holder of r
        return abs(slots[args[0]] - slots[by_resource[args[1]]]) == 1
    raise ValueError(f"unknown constraint {kind}")


def check_assignment(spec: dict, answer) -> bool:
    if not isinstance(answer, dict):
        return False
    slots, resources = answer.get("slots"), answer.get("resources")
    items = spec["items"]
    if not isinstance(slots, dict) or not isinstance(resources, dict):
        return False
    if sorted(slots) != sorted(items) or sorted(resources) != sorted(items):
        return False
    values = list(slots.values())
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in values) or \
            sorted(values) != list(range(1, spec["slots"] + 1)):
        return False
    if sorted(map(str, resources.values())) != sorted(spec["resources"]):
        return False
    return all(holds(c, slots, resources) for c in spec["constraints"])


CHECKERS = {"value": check_value, "list": check_list, "set": check_set, "partition": check_partition,
            "path": check_path, "plan": check_plan, "knapsack": check_knapsack, "assignment": check_assignment}


def grade(problem: dict, reply: str) -> bool:
    """True when the reply's ANSWER passes the problem's checker (never raises: a malformed answer is a fail)."""
    answer = extract_answer(reply)
    if answer is None:
        return False
    spec = problem["check"]
    try:
        return bool(CHECKERS[spec["kind"]](spec, answer))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        return False


def reply_of(answer) -> str:
    """A reply carrying this answer (how the offline harness grades the reference and the wrong answers)."""
    return "Worked it out.\nANSWER: " + json.dumps(answer)
