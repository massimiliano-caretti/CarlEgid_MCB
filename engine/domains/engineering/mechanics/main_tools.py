"""
The Mechanics agent's main-loop tool (mechanics.md `main_tools`, I217 M2 g): mech_fit, and the result helpers every
compute tool shares (_call, _clean, _flags, _result: engine/domains/engineering/mechanics/tools.py and the other
engineering agents import them from here). Kept apart so that creating the main-loop tool at startup, or a tool of
another agent that formats its results the same way, imports this module only, not the compute catalogue, the
charts and the drawings of the Mechanics agent; the ISO 286 tables are imported when a fit is computed.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import math
from pathlib import Path
from typing import Any, Callable

import numpy as np

from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

MAX_RESULT_CHARS = 24_000
RESULT_NOTE = ("Report these computed values as they are (never add numbers of your own); round only at the end, "
               "give the units, the assumptions and the safety factors, and say whether the check agrees. For real "
               "structures and machines, say that a calculation does not replace the design and signature of a "
               "qualified engineer.")
ERRORS: tuple[type[Exception], ...] = (ValueError, KeyError, IndexError, TypeError, ZeroDivisionError,
                                       OverflowError, np.linalg.LinAlgError)


def _call(function: Callable, args: dict) -> Any:
    signature = inspect.signature(function)
    try:
        signature.bind(**args)
    except TypeError as exc:
        accepted = ", ".join(name for name in signature.parameters)
        raise ValueError(f"arguments do not fit ({exc}); accepted: {accepted}") from None
    return function(**args)


def _clean(value: Any) -> Any:
    """Internal arrays (keys starting with "_") dropped, floats to 6 significant figures, numpy to plain types."""
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items() if not str(k).startswith("_")}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, np.ndarray):
        return _clean(value.tolist())
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        if not math.isfinite(number):
            return "infinite" if number > 0 else ("-infinite" if number < 0 else "not a number")
        return float(f"{number:.6g}")
    return value


def _flags(data: Any, found: list[str] | None = None) -> list[str]:
    """Checks that disagree and warnings, anywhere in the result."""
    found = [] if found is None else found
    if isinstance(data, dict):
        check = data.get("check")
        if isinstance(check, dict) and check.get("agrees") is False:
            found.append(f"CHECK DISAGREES ({check.get('method', 'independent check')}): do not trust this value "
                         "without explaining the difference")
        for key in ("warning", "warnings", "buckling_warning", "undercut_warning"):
            value = data.get(key)
            if value:
                found += value if isinstance(value, list) else [str(value)]
        for value in data.values():
            if isinstance(value, (dict, list)):
                _flags(value, found)
    elif isinstance(data, list):
        for value in data:
            _flags(value, found)
    return found


def _result(title: str, data: Any, inputs: list[str], files: list[Path] | None = None) -> ToolResult:
    clean = _clean(data)
    text = f"{title} — computed by CarlEgid."
    if inputs:
        text += "\nInputs understood (SI): " + "; ".join(inputs)
    text += "\nResult: " + truncate(json.dumps(clean, ensure_ascii=False, separators=(", ", ": ")), MAX_RESULT_CHARS)
    flags = list(dict.fromkeys(_flags(clean)))
    if flags:
        text += "\nATTENTION: " + " | ".join(flags)
    if files:
        text += "\nCreated:\n" + "\n".join(f"- {f}" for f in files)
    return ToolResult(f"{text}\n{RESULT_NOTE}", files=list(files or []))


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

class MechFitTool(DomainTool):
    name = "mech_fit"
    group = "science"
    read_only = True
    description = ("ISO 286 fit computed by CarlEgid's code from the standard's tables: limits of hole and shaft, "
                   "maximum / minimum clearance or interference, kind of fit. fit 'H7/g6', nominal size up to 500 "
                   "mm. Quick answer without delegating; tolerance stack-ups: the mechanics agent.")
    input_schema = {"type": "object", "properties": {
        "fit": {"type": "string", "description": "e.g. H7/g6, H7/p6, F8/h7"},
        "size": {"type": ["number", "string"], "description": "Nominal size: a number in mm or a string with its "
                                                            "unit ('25 mm')"}}, "required": ["fit", "size"]}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            data, inputs = await asyncio.to_thread(_fit, str(arguments.get("fit") or ""), arguments.get("size"))
        except ERRORS as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result("ISO 286 fit", data, inputs)


def _fit(designation: str, size: Any) -> tuple[Any, list[str]]:
    from engine.domains.engineering.mechanics import units
    from engine.domains.engineering.mechanics.fits import fit

    with units.recording() as inputs:
        data = fit(designation, size if isinstance(size, str) else float(size))
    return data, list(inputs)
