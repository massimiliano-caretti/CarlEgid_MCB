"""
What stands out in the results of the variants. Never "the right answer is Y": each line says what the code did, and is
kept only when a relation that really ran sets the variant apart from the example:

  letters       letters.judge: the example's letter is handled since this turn, most others of its kind are not
  same fault    before this turn the example failed with an error, now it does not; the variant still fails with it
                (or: the example gave None before, now a value; the variant still gives None)
  new fault     before this turn the variant gave a result, now an operation of the code fails on it or never ends
  no return     the example gives a value, the variant falls off the end of the function (None with no return written)

Left out, each because correct code does it: an error the code raises on purpose; an unknown key or an index past the
end (KeyError, IndexError on another number or a shorter list); the same fault on an empty value or a zero;
an input a test already uses, as an example or inside pytest.raises; a result that changes from run to run.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from typing import Any

from engine.coding.assist.probes.differential import describe, same
from engine.coding.assist.probes.near_variants import neighbours

LETTERS, SAME_FAULT, NEW_FAULT, NO_RETURN = "letters", "same_fault", "new_fault", "no_return"
ORDER = (LETTERS, SAME_FAULT, NEW_FAULT, NO_RETURN)
DELIBERATE = {"raise", "assert", "call"}
_ALWAYS = {"TypeError", "AttributeError", "ZeroDivisionError", "UnboundLocalError", "NameError", "RecursionError",
           "UnicodeEncodeError", "UnicodeDecodeError"}
# The errors that may be called "the same fault", per kind of variant. Not listed: an empty value, a zero, a negative
# number: the first item of nothing, a division by zero... fail by nature, whatever the example did before
_SAME = {neighbours.DATE: _ALWAYS | {"ValueError", "OverflowError", "IndexError", "KeyError"},
         neighbours.MORE: _ALWAYS | {"IndexError", "KeyError", "ValueError", "StopIteration"},
         neighbours.ORDER: _ALWAYS | {"IndexError", "KeyError", "ValueError", "StopIteration"},
         neighbours.DIGITS: _ALWAYS | {"ValueError"}, neighbours.NUMBER: _ALWAYS, neighbours.FLIP: _ALWAYS,
         neighbours.FEWER: _ALWAYS - {"ZeroDivisionError"}}
_FAULTS = _ALWAYS | {"IndexError", "KeyError", "StopIteration", "ValueError", "OverflowError"}
_VARIABLE = re.compile(r"'[^']*'|\"[^\"]*\"|\d+")


@dataclass
class Observation:
    kind: str
    function: str                        # "slugkit/slug.py:slugify"
    text: str


def shown(outcome: dict, verb: str = "gives") -> str:
    """"gives 'cafe'" / "raises IndexError at `return items[0]`" (verb: "gave" for the version before the turn)."""
    if outcome.get("s") != "exc":
        return f"{verb} {describe(outcome)}"
    where = f" at `{outcome['code'][:70]}`" if outcome.get("code") else ""
    return ("raised " if verb == "gave" else "raises ") + str(outcome.get("e")) + where


def stable(entry: dict | None) -> bool:
    """The variant ran, and twice the same way when it ran twice."""
    if not entry or not entry.get("new") or entry["new"].get("s") == "skip":
        return False
    return "new2" not in entry or same(entry["new"], entry["new2"])


def _fault(outcome: dict | None) -> bool:
    return bool(outcome) and outcome.get("s") == "exc" and outcome.get("origin") not in DELIBERATE


def _message(outcome: dict) -> str:
    return _VARIABLE.sub("_", outcome.get("m") or "")


def _is_none(outcome: dict | None) -> bool:
    return bool(outcome) and outcome.get("s") == "ret" and outcome.get("t") == "NoneType"


def _value(outcome: dict | None) -> bool:
    return bool(outcome) and outcome.get("s") == "ret" and not _is_none(outcome)


def compare(kind: str, example: dict, variant: dict, *, falls_off: bool) -> str:
    """The relation of one variant with its example ("" = nothing to say). falls_off: falls_off_the_end(function)."""
    if not _value(example.get("new")):
        return ""
    before, now, was = example.get("old"), variant["new"], variant.get("old")
    if _fault(now):
        name = now.get("e", "")
        if _fault(before) and before["e"] == name and _message(before) == _message(now) \
                and name in _SAME.get(kind, set()):
            return SAME_FAULT
        return NEW_FAULT if was and was.get("s") == "ret" and name in _FAULTS else ""
    if now.get("s") == "timeout":
        return NEW_FAULT if was and was.get("s") == "ret" else ""
    if _is_none(now) and falls_off:
        if before is None or (was and not _is_none(was)):
            return NO_RETURN
        return SAME_FAULT if _is_none(before) else ""
    return ""


# --------------------------------------------------------------------------- #
# A function that can end with no return
# --------------------------------------------------------------------------- #

def _own_nodes(function: ast.AST) -> list[ast.AST]:
    found, waiting = [], list(getattr(function, "body", []))
    while waiting:
        node = waiting.pop()
        found.append(node)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            waiting += list(ast.iter_child_nodes(node))
    return found


def _ends(body: list[ast.stmt]) -> bool:
    """The block never runs past its end (return, raise, both branches of an if, `while True` with no break)."""
    last = body[-1] if body else None
    if isinstance(last, (ast.Return, ast.Raise)):
        return True
    if isinstance(last, ast.If):
        return _ends(last.body) and _ends(last.orelse)
    if isinstance(last, (ast.With, ast.AsyncWith)):
        return _ends(last.body)
    if isinstance(last, ast.Try):
        return _ends(last.finalbody) or ((_ends(last.orelse) if last.orelse else _ends(last.body))
                                         and all(_ends(handler.body) for handler in last.handlers))
    if isinstance(last, ast.While):
        return isinstance(last.test, ast.Constant) and bool(last.test.value) \
            and not any(isinstance(node, ast.Break) for node in ast.walk(last))
    if isinstance(last, ast.Match):
        catch_all = any(isinstance(case.pattern, ast.MatchAs) and case.pattern.pattern is None and case.guard is None
                        for case in last.cases)
        return catch_all and all(_ends(case.body) for case in last.cases)
    return False


def falls_off_the_end(function: Any) -> bool:
    """It returns values, never writes None, promises none in its annotation, and can still end with no return."""
    nodes = _own_nodes(function)
    returns = [node for node in nodes if isinstance(node, ast.Return)]
    if not returns or any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in nodes) or _ends(function.body):
        return False
    if any(r.value is None or any(isinstance(n, ast.Constant) and n.value is None for n in ast.walk(r.value))
           for r in returns):
        return False
    return function.returns is None or not re.search(r"None|Optional|Any\b", ast.unparse(function.returns))


__all__ = ["LETTERS", "NEW_FAULT", "NO_RETURN", "ORDER", "Observation", "SAME_FAULT", "compare", "falls_off_the_end",
           "shown", "stable"]
