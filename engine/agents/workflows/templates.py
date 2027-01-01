"""
The ${...} references of a workflow's texts: which ones a text uses and how a value is written into it.

  ${inputs.<name>}                 an input of the run
  ${steps.<id>.output}             the output of a step (text, or the JSON value of a step with a schema)
  ${steps.<id>.output.<key>...}    a field of a JSON output (a list index is a number: .0)
  ${item} ${index}                 the element of a pipeline and its position (only inside a pipeline's step)
  ${iteration} ${previous}         the round of a loop (1-based) and the previous round's output (only inside a loop)
A value that is not a string is written as compact JSON; every inserted value is cut at MAX_INSERT_CHARS.
"""

from __future__ import annotations

import json
import re
from typing import Any

REFERENCE = re.compile(r"\$\{\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*\}")
LOCAL_NAMES = {"item": "pipeline", "index": "pipeline", "iteration": "loop", "previous": "loop"}
MAX_INSERT_CHARS = 6000


# --------------------------------------------------------------------------- #
# Reading the references
# --------------------------------------------------------------------------- #

def references(text: str) -> list[str]:
    """The dotted paths a text refers to, in order ("steps.list.output.files", "inputs.area", "item")."""
    return [match.group(1) for match in REFERENCE.finditer(str(text or ""))]


def step_of(path: str) -> str:
    """The step id a reference names ("" when it is not a step reference)."""
    parts = path.split(".")
    return parts[1] if len(parts) >= 2 and parts[0] == "steps" else ""


def problem_of(path: str, inputs: set[str], local: str = "") -> str:
    """Why a reference cannot be used here ("" = it can). local: "pipeline" / "loop" when inside one."""
    parts = path.split(".")
    if parts[0] == "inputs":
        if len(parts) != 2 or parts[1] not in inputs:
            return f"${{{path}}}: no such input (declared: {', '.join(sorted(inputs)) or 'none'})"
        return ""
    if parts[0] == "steps":
        if len(parts) < 3 or parts[2] != "output":
            return f"${{{path}}}: a step reference is ${{steps.<id>.output}} or ${{steps.<id>.output.<key>}}"
        return ""
    if path in LOCAL_NAMES:
        return "" if LOCAL_NAMES[path] == local else f"${{{path}}}: only inside a {LOCAL_NAMES[path]} step"
    return f"${{{path}}}: unknown reference (inputs, steps, item, index, iteration, previous)"


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

def lookup(path: str, scope: dict[str, Any]) -> Any:
    """The value of a reference in scope {"inputs": {...}, "steps": {id: output}, "item": ...}; KeyError if missing."""
    parts = path.split(".")
    if parts[0] == "steps":
        value: Any = scope["steps"][parts[1]]
        parts = parts[3:]
    else:
        value = scope[parts[0]]
        parts = parts[1:]
    for part in parts:
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            raise KeyError(path)
    return value


def as_text(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text if len(text) <= MAX_INSERT_CHARS else text[:MAX_INSERT_CHARS].rstrip() + " [... cut]"


def render(text: str, scope: dict[str, Any]) -> str:
    """The text with every reference replaced; a reference without a value stays visible as <missing ...>."""
    def replace(match: re.Match) -> str:
        try:
            return as_text(lookup(match.group(1), scope))
        except (KeyError, IndexError, TypeError):
            return f"<missing {match.group(1)}>"
    return REFERENCE.sub(replace, str(text or ""))


def resolve(text: str, scope: dict[str, Any]) -> Any:
    """A text that is exactly one reference gives its value (a list for a pipeline's `over`), else the rendered text."""
    match = REFERENCE.fullmatch(str(text or "").strip())
    return lookup(match.group(1), scope) if match else render(text, scope)
