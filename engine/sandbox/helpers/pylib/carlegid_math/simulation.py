"""
The runs of the reasoning layer's executable models (RSN-3, engine/agents/reasoning/simulation.py): a model built
from a problem's structure is a call of a method's solver with the problem's numbers; a counterfactual is the same
call with one parameter changed. Not a math_lab operation (no model-facing schema grows): mathlab_engine.py's
"simulate" request runs these in the task sandbox and the engine reads the answers back.

    run_models([{"call": "methods.queue_mmc", "args": {...}}, {"call": "lab.coloring", "args": {...}}], context)

A call is "methods.<function>" (carlegid_math/methods.py, its public functions) or "lab.<operation>" (a laboratory
operation, gm.run); anything else is refused. At most MAX_RUNS runs; each answer is {"ok", "result", "status",
"error"}, never an exception.

A run with "bounds" ({argument: {"values", "integer"}}: RSN-7 on the model, engine/agents/reasoning/edge_probes.py)
probes the
same call at those boundary values, one argument at a time, and where two neighbouring values give a
different REGIME (computed, a growth case, or refused and why) bisects to where the answer changes (on the integers
for an integer argument); at most MAX_PROBE_CALLS calls. Its answer's result: {argument: {"probes": [{"value", "regime"}], "changes": [{"from", "to", "at", "below"}]}}.
"""

from __future__ import annotations

import inspect
from typing import Any

MAX_RUNS = 4
MAX_PROBE_CALLS = 200
BISECTIONS = 40


def _call(call: str, args: dict, context: Any) -> dict:
    import carlegid_math as gm
    from carlegid_math import methods

    kind, _, name = call.partition(".")
    function = methods.__dict__.get(name) if kind == "methods" and not name.startswith("_") else None
    if inspect.isfunction(function) and function.__module__ == methods.__name__:      # its own solvers only
        return function(**args)
    if kind == "lab":
        return gm.run(name, args, context)
    raise ValueError(f"not a model call: {call!r} (methods.<function> or lab.<operation>)")


def regime(call: str, args: dict, context: Any) -> str:
    """The kind of answer the model gives: "computed" (with its growth case when it has one) or "refused: <why>"."""
    try:
        result = _call(call, args, context).get("result")
    except Exception as exc:
        why = str(exc).split(":")[0]
        return "refused: " + (why if len(why) <= 60 else why[:60].rsplit(" ", 1)[0] + "...")
    return f"computed, case {result['case']}" if isinstance(result, dict) and "case" in result else "computed"


def bounds(call: str, args: dict, values: dict, context: Any = None) -> dict:
    """Each argument at its boundary values (the others held) and the points where the regime changes."""
    budget = [MAX_PROBE_CALLS]
    found = {}
    for argument, spec in values.items():
        integer = bool(spec.get("integer"))
        cast = int if integer else float
        seen: dict[float, str] = {}

        def at(value: float) -> str:
            if value not in seen:
                budget[0] -= 1
                seen[value] = regime(call, {**args, argument: value}, context) if budget[0] >= 0 else "not probed"
            return seen[value]

        probes = [(v, at(v)) for v in sorted({cast(p) for p in spec.get("values") or []} | {cast(args[argument])})]
        segments = [(lo, low, hi, high) for (lo, low), (hi, high) in zip(probes, probes[1:]) if low != high]
        changes = []
        while segments:                              # a third regime met inside a segment becomes a segment of its own
            lo, low, end, high = segments.pop(0)
            if "not probed" in (low, high):
                continue
            hi = end
            for _ in range(BISECTIONS):
                if (integer and hi - lo <= 1) or (not integer and hi - lo <= 1e-9 * max(1.0, abs(hi))):
                    break
                middle = (lo + hi) // 2 if integer else (lo + hi) / 2
                lo, hi = (middle, hi) if at(middle) == low else (lo, middle)
            changes.append({"from": low, "to": at(hi), "at": float(f"{hi:.6g}"), "below": float(f"{lo:.6g}")})
            if at(hi) != high and hi < end:
                segments.append((hi, at(hi), end, high))
        found[argument] = {"probes": [{"value": v, "regime": r} for v, r in probes],
                           "changes": sorted(changes, key=lambda c: c["at"])}
    return found


def run_models(runs: Any, context: Any = None) -> list[dict]:
    answers = []
    for run in (runs if isinstance(runs, list) else [])[:MAX_RUNS]:
        try:
            if isinstance(run.get("bounds"), dict):
                answers.append({"ok": True, "result": bounds(str(run.get("call") or ""), dict(run.get("args") or {}),
                                                             run["bounds"], context), "status": "probed", "error": ""})
                continue
            answer = _call(str(run.get("call") or ""), dict(run.get("args") or {}), context)
            answers.append({"ok": True, "result": answer.get("result"), "status": answer.get("status") or "unverified",
                            "error": ""})
        except Exception as exc:                     # a model that cannot run is reported, never raised
            answers.append({"ok": False, "result": None, "status": "", "error": f"{type(exc).__name__}: {exc}"[:300]})
    return answers
