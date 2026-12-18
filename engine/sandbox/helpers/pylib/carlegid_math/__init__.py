"""
carlegid_math: the computing core of CarlEgid's "Mathematics" agent — a mathematical laboratory where PROGRAMS compute
and every important result is checked a second, independent way (symbolic + numeric, two numeric methods, two
libraries). Runs in the agent's Python environment (SymPy, mpmath, NumPy, SciPy, NetworkX, Matplotlib; optional
libraries used when installed); also importable by run_python scripts and by other agents' helpers:

    import carlegid_math as gm
    answer = gm.run("integral", {"expression": "exp(-x^2)", "variable": "x", "lower": "-oo", "upper": "oo"})
    answer["result"], answer["status"], answer["checks"]

Areas (one module each): analysis, algebra, linalg, geometry, noneuclid (hyperbolic / spherical / elliptic models and
Riemannian geometry), ode, stats, discrete, numtheory, graphs, logic, numerics, optimize, transforms, applied
(control, vibrations, beams), finance, games, experimental, steps (step-by-step equivalence checks), exercises,
plots, formats. OPERATIONS maps every operation to (area, function, summary).

An operation returns core.Result.to_dict(): {"result", "status" (verified | DISAGREEMENT | unverified), "checks",
"latex", "steps", "assumptions", "notes", "files", "space", "method"}.
"""

from __future__ import annotations

import importlib
import re
from dataclasses import dataclass, replace
from typing import Any, Callable

from carlegid_math.core import MathLabError, Result

AREAS = ("analysis", "algebra", "linalg", "geometry", "noneuclid", "ode", "stats", "discrete", "numtheory", "graphs",
         "logic", "numerics", "optimize", "transforms", "applied", "finance", "games", "experimental", "steps",
         "exercises", "plots", "formats")

OPERATIONS: dict[str, tuple[str, Callable, str]] = {}
MIN_DIGITS, MAX_DIGITS = 5, 50                # args.digits of one call (mathlab_engine clamps the setting the same)
DIGITS_NOTE = ("every operation also takes args.digits (5-50): the significant digits of its decimals and checks for "
               "that call, instead of the mathematics.digits setting")


@dataclass
class Context:
    digits: int = 15                          # significant digits of decimal values and of numeric checks
    outputs: str = ""                         # folder for created files (figures, notebooks, exports)
    seed: int = 0                             # random generators (Monte Carlo, exercises): reproducible runs


def operation(area: str, summary: str):
    """Registers an operation of an area (the function name is the operation name)."""
    def register(function: Callable) -> Callable:
        OPERATIONS[function.__name__.rstrip("_")] = (area, function, summary)
        return function
    return register


_loaded = False


def load() -> None:
    global _loaded
    if not _loaded:
        for area in AREAS:
            importlib.import_module(f"carlegid_math.{area}")
        _loaded = True


def catalogue() -> dict[str, list[str]]:
    """{area: ["operation: summary", ...]}."""
    load()
    areas: dict[str, list[str]] = {}
    for name, (area, _function, summary) in sorted(OPERATIONS.items()):
        areas.setdefault(area, []).append(f"{name}: {summary}")
    return areas


class _ReadArguments(dict):
    """The arguments of one operation, remembering which ones the operation read (get / [] / in). Copying or
    iterating them counts as reading all of them (the operation passed them on)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.read: set = set()

    def get(self, key, default=None):
        self.read.add(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self.read.add(key)
        return super().__getitem__(key)

    def __contains__(self, key):
        self.read.add(key)
        return super().__contains__(key)

    def pop(self, key, *default):
        self.read.add(key)
        return super().pop(key, *default)

    def setdefault(self, key, default=None):
        self.read.add(key)
        return super().setdefault(key, default)

    def _all(self):
        self.read.update(super().keys())

    def __iter__(self):
        self._all()
        return super().__iter__()

    def keys(self):
        self._all()
        return super().keys()

    def items(self):
        self._all()
        return super().items()

    def values(self):
        self._all()
        return super().values()

    def copy(self):
        self._all()
        return dict(super().items())


def run(name: str, args: dict | None = None, context: Context | None = None) -> dict:
    """
    Runs one operation; MathLabError for an unknown operation, arguments that cannot be computed, or arguments the
    operation does not use (a misspelt or unsupported one, e.g. ode_solve "ics" for "initial", would otherwise be
    dropped silently and the result still marked verified).
    """
    load()
    entry = OPERATIONS.get(str(name or "").strip())
    if entry is None:
        raise MathLabError(f"unknown operation '{name}'")
    _area, function, _summary = entry
    accepted = (function.__doc__ or "").strip()
    args = dict(args or {})
    context = context or Context()
    if "digits" in args and not re.search(r"(?<![\w'])digits(?![\w'])", accepted):
        context = replace(context, digits=call_digits(args.pop("digits")))      # a per-call precision
    tracked = _ReadArguments(args)
    result = function(tracked, context)
    if not isinstance(result, Result):
        raise MathLabError(f"operation {name} returned no result")
    # an argument the docstring names but this branch did not need (a method's own option) is not an error
    unused = sorted(str(key) for key in dict.keys(tracked) if key not in tracked.read
                    and not re.search(rf"(?<![\w']){re.escape(str(key))}(?![\w'])", accepted))
    if unused:
        raise MathLabError(f"operation {name} does not use the argument(s) {', '.join(unused)}: nothing is "
                           f"reported for a request it did not read. Its arguments: {accepted}")
    return result.to_dict()


def call_digits(value: Any) -> int:
    """args.digits of one call (any operation without its own digits argument): significant digits 5..50 of its
    decimals and of its numeric checks, instead of the mathematics.digits setting."""
    try:
        digits = int(value)
    except (TypeError, ValueError):
        raise MathLabError(f"digits must be a whole number from {MIN_DIGITS} to {MAX_DIGITS}, not {value!r}") from None
    if not MIN_DIGITS <= digits <= MAX_DIGITS:
        raise MathLabError(f"digits must be from {MIN_DIGITS} to {MAX_DIGITS} (asked {digits})")
    return digits


def arguments(name: str) -> str:
    """The accepted arguments of an operation (its docstring)."""
    load()
    entry = OPERATIONS.get(name)
    return (entry[1].__doc__ or "").strip() if entry else ""


__all__ = ["AREAS", "DIGITS_NOTE", "OPERATIONS", "Context", "MathLabError", "Result", "arguments", "call_digits",
           "catalogue", "load", "operation", "run"]


def __getattr__(item: str) -> Any:              # gm.analysis etc. load lazily
    if item in AREAS:
        return importlib.import_module(f"carlegid_math.{item}")
    raise AttributeError(item)
