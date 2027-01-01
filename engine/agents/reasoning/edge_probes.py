"""
Edge cases as probes (RSN-7, switch reasoning.edge_probes, OFF).

The coding turn's runtime probes (engine/coding/assist/probes: the changed functions run in the sandbox on generated
edge-case inputs, their crashes reported by edge_cases.py, the same path the reviewer's edge-case checks rely on)
generate their inputs from each parameter's type alone. With this switch on and the problem's structure known (RSN-1,
contract.structure), the same probes also run the cases the STRUCTURE implies, each labelled with its kind:

  minimal         the smallest number the problem names (its quantities, the numbers of its bound / capacity /
                  budget / deadline constraints)
  maximal         the largest one (a list that long, when it is not huge)
  symmetric       a palindrome, two same-typed arguments swapped
  degenerate      all elements equal to zero, a one-letter repeated string
  unconstrained   the problem's own constraint lifted: just past the largest bound, duplicates under all_different,
                  descending input under an order constraint, a negative value under nonnegative_costs

The cases join the runner's own list (ProbeOptions.extra_cases), run in the same script under the same per-call
timeout and budget, and their exceptions are judged by the same rules (a deliberate raise is not a finding). No model
call; nothing changes when the switch is off or the turn has no structure.

ON THE MATH SIDE (with reasoning.simulation too): RSN-3's executable model is probed the same way, each numeric
argument at its degenerate (0), minimal and maximal value (the problem's own numbers; ten times the model's value when
none is larger), in the same sandboxed run as the model (model_bounds: carlegid_math/simulation.py bounds), and the
points where the answer changes REGIME (computed, its growth case, refused and why) are found by bisection and
reported (regime_line) beside the model's result.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any, Callable

from engine.coding.assist.probes import inputs
from engine.coding.assist.probes.inputs import Case, Signature, Value

MAX_CASES = 8                                    # per function, beyond the runner's own cases
MAX_NUMBERS = 6
LARGEST = 10 ** 6                                # numbers beyond it are left to the runner's own "large" values
LONGEST_LIST = 10_000                            # a "maximal" list longer than this is not built
BOUND_KINDS = ("bound", "capacity", "budget", "deadline")
ORDER_PROPERTIES = ("order_dependent",)
_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")


def enabled(settings: Any) -> bool:
    return getattr(getattr(settings, "reasoning", None), "edge_probes", False) is True


def numbers(structure: Any) -> list[float]:
    """The problem's own numbers: its quantities and those written in its bound-like constraints."""
    found = [float(value) for value in (getattr(structure, "quantities", None) or {}).values()]
    for constraint in getattr(structure, "constraints", None) or []:
        if constraint.get("kind") in BOUND_KINDS:
            found += [float(text) for text in _NUMBER.findall(constraint.get("text") or "")]
    return sorted({value for value in found if abs(value) <= LARGEST})[:MAX_NUMBERS]


def _scalar(kind: str, value: float) -> Value:
    value = int(value) if kind == "int" else float(value)
    return Value(inputs.lit(value), repr(value))


def _list(kind: str, element: str, values: list[float]) -> Value:
    return inputs._collection(kind, [_scalar(element, value) for value in values])


def _ordered(structure: Any) -> bool:
    return ("order" in structure.constraint_kinds() or "precedes" in structure.relation_kinds()
            or any(name in structure.properties for name in ORDER_PROPERTIES))


def values_for(shape: dict | None, structure: Any) -> list[tuple[str, Value]]:
    """(kind, value) of one parameter from the structure (empty when its type gives no structural case)."""
    kind = (shape or {}).get("t")
    known = numbers(structure)
    found: list[tuple[str, Value]] = []
    if kind in ("int", "float"):
        if known:
            found += [("minimal", _scalar(kind, known[0])), ("maximal", _scalar(kind, known[-1])),
                      ("unconstrained", _scalar(kind, known[-1] + 1))]
        if "nonnegative_costs" in structure.properties:
            found.append(("unconstrained", _scalar(kind, -1)))
    elif kind in ("list", "tuple") and (shape.get("of") or {}).get("t") in ("int", "float"):
        element = shape["of"]["t"]
        found += [("symmetric", _list(kind, element, [1, 2, 3, 2, 1])), ("degenerate", _list(kind, element, [0, 0, 0]))]
        if "all_different" in structure.constraint_kinds():
            found.append(("unconstrained", _list(kind, element, [2, 1, 2])))
        if _ordered(structure):
            found.append(("unconstrained", _list(kind, element, [5, 4, 3, 2, 1])))
        if "nonnegative_costs" in structure.properties:
            found.append(("unconstrained", _list(kind, element, [3, -1, 2])))
        if known and 1 < known[-1] <= LONGEST_LIST:
            size = int(known[-1])
            found.append(("maximal", Value(inputs.sized({"t": kind, "of": shape["of"]}, size),
                                           f"{kind}({size} random {element})", True)))
    elif kind == "str":
        found += [("symmetric", Value(inputs.lit("abcba"), "'abcba'")),
                  ("degenerate", Value(inputs.lit("aaaa"), "'aaaa'"))]
    return found


def structure_cases(structure: Any) -> Callable[[Signature, str], list[Case]]:
    """The runner's extra_cases for this structure: one parameter at a time takes a structural value (the others
    keep the runner's normal values), then two same-typed parameters swapped; at most MAX_CASES, labelled."""

    def cases(signature: Signature, function: str) -> list[Case]:
        if signature.skip_reason:
            return []
        params = signature.generated
        base = {p.name: inputs.normal_items(p.shape, 3)[i % 3] for i, p in enumerate(params)}
        found: list[Case] = []
        for param in params:
            for kind, value in values_for(param.shape, structure):
                case = inputs._case(function, signature, {**base, param.name: value}, param.name)
                found.append(replace(case, label=f"{case.label}  # structure: {kind}"))
        pairs = [(a, b) for i, a in enumerate(params) for b in params[i + 1:] if a.shape == b.shape]
        if pairs:
            first, second = pairs[0]
            swapped = {**base, first.name: base[second.name], second.name: base[first.name]}
            case = inputs._case(function, signature, swapped, first.name)
            found.append(replace(case, label=f"{case.label}  # structure: symmetric (swapped)"))
        seen: set[str] = set()
        return [case for case in found if not (case.label in seen or seen.add(case.label))][:MAX_CASES]

    return cases


def options_for(loop: Any) -> dict:
    """probe_changes' keyword arguments for this turn: {} (the runner's own cases only) unless the switch is on and
    the turn's contract carries a structure; then the settings' options with the structural cases added."""
    services = getattr(loop, "_services", None)
    settings = getattr(services, "settings", None)
    structure = getattr(getattr(loop, "intent", None), "structure", None)
    if not enabled(settings) or structure is None:
        return {}
    from engine.coding.assist.probes.runner import ProbeOptions

    agent = getattr(settings, "agent", None)
    options = ProbeOptions.from_settings(agent) if agent is not None else ProbeOptions()
    return {"options": replace(options, extra_cases=structure_cases(structure))}


# --------------------------------------------------------------------------- #
# The math side: RSN-3's model at its boundary values
# --------------------------------------------------------------------------- #

def model_bounds(args: dict, structure: Any, integers: tuple[str, ...] = ()) -> dict:
    """{argument: {"values", "integer"}} of the model's numeric arguments: degenerate, minimal and maximal."""
    known = [n for n in numbers(structure) if n > 0]
    found = {}
    for argument, value in args.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        integer = argument in integers
        top = max([*known, float(value)])
        top = top if top > value else float(value) * 10 or 1.0
        values = sorted({0.0, min([*known, float(value)]), top})
        found[argument] = {"values": [int(v) for v in values] if integer else values, "integer": integer}
    return found


def regime_line(bounds: dict, limit: int = 2) -> str:
    """The regime changes in words, those away from the degenerate 0 first, at most `limit` (the hint's room is
    short): "" when none."""
    changes = [(change["below"] <= 0, argument, change) for argument, found in bounds.items()
               for change in found.get("changes") or []]
    return "; ".join(f"{argument} {change['at']:g}: {change['from']} -> {change['to']}"
                     for _degenerate, argument, change in sorted(changes, key=lambda c: c[0])[:limit])
