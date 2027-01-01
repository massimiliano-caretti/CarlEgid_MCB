"""
Helper run in the agent's Python environment (not in the engine): the computations of the Mathematics agent.
SymPy, mpmath, NumPy, SciPy, NetworkX and Matplotlib live in the agent environment, so the engine runs this script in
the task sandbox (network off, nothing of the user's readable except the files named in the request) with one JSON
request and reads one JSON answer back. The mathematics is in pylib/carlegid_math (also importable by run_python and
by other agents' helpers).

Request: {"operation", "args", "outputs" (folder for created files), "digits", "seed"}
         operation "catalogue" lists the operations (args.area: one area with the arguments of each operation)
         operation "simulate" runs the reasoning layer's models (args.runs: carlegid_math/simulation.py, RSN-3)
Answer (last stdout line): "CARLEGID_MATHLAB_RESULT {json}" = {"ok", "result", "status", "checks", "latex", "steps",
         "assumptions", "notes", "files", "space", "method", "error", "missing"}

Usage:
    python mathlab_engine.py '<json request>'
"""

from __future__ import annotations

import json
import os
import sys

MARKER = "CARLEGID_MATHLAB_RESULT "
PYLIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pylib")
if PYLIB not in sys.path:
    sys.path.insert(0, PYLIB)


def reply(payload: dict) -> None:
    print(MARKER + json.dumps(payload, ensure_ascii=False, default=str))


def main(raw: str) -> dict:
    try:
        request = json.loads(raw)
    except ValueError as exc:
        return {"ok": False, "error": f"bad request: {exc}"}
    try:
        import carlegid_math as gm

        operation = str(request.get("operation") or "")
        args = request.get("args") if isinstance(request.get("args"), dict) else {}
        if operation == "catalogue":
            areas = gm.catalogue()
            area = str(args.get("area") or "")
            if area:
                if area not in areas:
                    return {"ok": False, "error": f"unknown area {area!r}: one of {', '.join(gm.AREAS)}"}
                names = [line.split(":")[0] for line in areas[area]]
                return {"ok": True, "result": {name: {"does": line.split(":", 1)[1].strip(),
                                                      "arguments": gm.arguments(name)}
                                               for name, line in zip(names, areas[area])}, "notes": [gm.DIGITS_NOTE]}
            return {"ok": True, "result": areas, "notes": [gm.DIGITS_NOTE]}
        context = gm.Context(digits=max(5, min(int(request.get("digits") or 15), 50)),
                             outputs=str(request.get("outputs") or ""), seed=int(request.get("seed") or 0))
        if operation == "simulate":                # RSN-3: not an operation of the catalogue (no schema grows)
            from carlegid_math.simulation import run_models
            return {"ok": True, "result": run_models(args.get("runs"), context), "status": "computed"}
        answer = gm.run(operation, args, context)
        return {"ok": True, **answer}
    except ModuleNotFoundError as exc:
        return {"ok": False, "missing": (exc.name or str(exc)).split(".")[0], "error": str(exc)}
    except Exception as exc:                    # MathLabError and every library error: reported, never raised
        name = type(exc).__name__
        known = name in ("MathLabError",)
        return {"ok": False, "error": str(exc) if known else f"{name}: {exc}"}


if __name__ == "__main__":
    reply(main(sys.argv[1] if len(sys.argv) > 1 else "{}"))
