"""
The runs of the reasoning layer's executable models (RSN-3, engine/agents/reasoning/simulation.py): a model built
from a problem's structure is a call of a method's solver with the problem's numbers; a counterfactual is the same
call with one parameter changed. Not a math_lab operation (no model-facing schema grows): mathlab_engine.py's
"simulate" request runs these in the task sandbox and the engine reads the answers back.

    run_models([{"call": "methods.queue_mmc", "args": {...}}, {"call": "lab.coloring", "args": {...}}], context)

A call is "methods.<function>" (carlegid_math/methods.py, its public functions) or "lab.<operation>" (a laboratory
operation, gm.run); anything else is refused. At most MAX_RUNS runs; each answer is {"ok", "result", "status",
"error"}, never an exception.
"""

from __future__ import annotations

import inspect
from typing import Any

MAX_RUNS = 4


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


def run_models(runs: Any, context: Any = None) -> list[dict]:
    answers = []
    for run in (runs if isinstance(runs, list) else [])[:MAX_RUNS]:
        try:
            answer = _call(str(run.get("call") or ""), dict(run.get("args") or {}), context)
            answers.append({"ok": True, "result": answer.get("result"), "status": answer.get("status") or "unverified",
                            "error": ""})
        except Exception as exc:                     # a model that cannot run is reported, never raised
            answers.append({"ok": False, "result": None, "status": "", "error": f"{type(exc).__name__}: {exc}"[:300]})
    return answers
