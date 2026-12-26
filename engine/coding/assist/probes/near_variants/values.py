"""
Argument values of the near variants: from the source text of a test or of the request to a Python value, and from
the value to the JSON spec the probe script rebuilds (probes/inputs.py) and to the text shown in the note.

    evaluate(node, names)     the value of an expression made of literals, known names, `"x" * 30`, `a + b`, and the
                              constructors of CONSTRUCTORS (dates, Decimal...); Unsupported for anything else. Nothing
                              of the project is imported or run here
    to_spec(value)            the JSON spec ({"k": "new", ...}: rebuilt by variant_script.py)
    show(value)               "date(2024, 1, 31)", as a test would write it
"""

from __future__ import annotations

import ast
import datetime
import decimal
import fractions
import math
from typing import Any

MAX_TEXT = 2000                         # a longer text, list or product of the test is not an example to vary
MAX_ITEMS = 60
SHOWN_CHARS = 90

CONSTRUCTORS = {"date": datetime.date, "datetime": datetime.datetime, "time": datetime.time,
                "timedelta": datetime.timedelta, "Decimal": decimal.Decimal, "Fraction": fractions.Fraction}
_CONTAINERS = {"list": list, "tuple": tuple, "set": set, "frozenset": frozenset}


class Unsupported(ValueError):
    """The expression is not a plain value (a fixture, an object of the project, a call...)."""


def evaluate(node: ast.AST, names: dict[str, Any] | None = None) -> Any:
    try:
        value = _evaluate(node, names or {}, 0)
    except Unsupported:
        raise
    except Exception as exc:                              # date(2024, 2, 31), Decimal("x"), an unhashable key...
        raise Unsupported(str(exc)) from exc
    return value


def _evaluate(node: ast.AST, names: dict[str, Any], depth: int) -> Any:
    if depth > 8:
        raise Unsupported("nested too deep")
    if isinstance(node, ast.Constant) and node.value is not Ellipsis and not isinstance(node.value, complex):
        return _bounded(node.value)
    if isinstance(node, ast.Name) and node.id in names:
        return names[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _evaluate(node.operand, names, depth + 1)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        items = [_evaluate(item, names, depth + 1) for item in node.elts]
        return _bounded({ast.List: list, ast.Tuple: tuple, ast.Set: set}[type(node)](items))
    if isinstance(node, ast.Dict) and all(key is not None for key in node.keys):
        return _bounded({_evaluate(k, names, depth + 1): _evaluate(v, names, depth + 1)
                         for k, v in zip(node.keys, node.values)})
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Add)):
        left, right = _evaluate(node.left, names, depth + 1), _evaluate(node.right, names, depth + 1)
        if isinstance(node.op, ast.Add):
            return _bounded(left + right)
        size = next((n for n in (left, right) if isinstance(n, int)), 0)
        other = right if isinstance(left, int) else left
        if hasattr(other, "__len__") and len(other) * max(0, size) > MAX_TEXT:
            raise Unsupported("too long")
        return _bounded(left * right)
    if isinstance(node, ast.Call):
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        args = [_evaluate(arg, names, depth + 1) for arg in node.args]
        kwargs = {k.arg: _evaluate(k.value, names, depth + 1) for k in node.keywords if k.arg}
        if name in CONSTRUCTORS and len(kwargs) == len(node.keywords):
            return CONSTRUCTORS[name](*args, **kwargs)
        if name in _CONTAINERS and not kwargs and isinstance(node.func, ast.Name):
            return _bounded(_CONTAINERS[name](*args))
    raise Unsupported(type(node).__name__)


def _bounded(value: Any) -> Any:
    if isinstance(value, (str, bytes)) and len(value) > MAX_TEXT:
        raise Unsupported("too long")
    if isinstance(value, (list, tuple, set, frozenset, dict)) and len(value) > MAX_ITEMS:
        raise Unsupported("too many items")
    return value


def to_spec(value: Any) -> dict:
    """The JSON spec of a value (Unsupported when there is none)."""
    if value is None or isinstance(value, (bool, int, str)):
        return {"k": "v", "v": value}
    if isinstance(value, float):
        return {"k": "v", "v": value} if math.isfinite(value) else {"k": "f", "v": repr(value)}
    if isinstance(value, bytes):
        return {"k": "b", "hex": value.hex()}
    if isinstance(value, dict):
        return {"k": "dict", "items": [[to_spec(k), to_spec(v)] for k, v in value.items()]}
    for name, kind in _CONTAINERS.items():
        if type(value) is kind:
            items = sorted(value, key=repr) if kind in (set, frozenset) else value
            return {"k": name, "items": [to_spec(item) for item in items]}
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            raise Unsupported("time zone")
        return _new("datetime", "datetime", *value.timetuple()[:6], value.microsecond)
    if isinstance(value, datetime.date):
        return _new("datetime", "date", value.year, value.month, value.day)
    if isinstance(value, datetime.time) and value.tzinfo is None:
        return _new("datetime", "time", value.hour, value.minute, value.second, value.microsecond)
    if isinstance(value, datetime.timedelta):
        return _new("datetime", "timedelta", value.days, value.seconds, value.microseconds)
    if isinstance(value, decimal.Decimal):
        return _new("decimal", "Decimal", str(value))
    if isinstance(value, fractions.Fraction):
        return _new("fractions", "Fraction", str(value))
    raise Unsupported(type(value).__name__)


def _new(module: str, name: str, *args: Any) -> dict:
    return {"k": "new", "module": module, "name": name, "args": list(args)}


def show(value: Any) -> str:
    """The value as a test writes it, shortened."""
    text = repr(value).replace("datetime.date", "date").replace("datetime.time", "time")
    return text if len(text) <= SHOWN_CHARS else text[:SHOWN_CHARS - 1] + "…"


__all__ = ["Unsupported", "evaluate", "show", "to_spec"]
