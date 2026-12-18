"""
The in-process checks of a "check" hook (spec.py), run on a file a tool just wrote. Pure: text in, problems out.

Only what the write changed is judged, so a rule learned today does not flood the model with an old file's debts: a
Python function is checked when it is new or its definition changed (its AST differs from every function of the text
before), a forbidden text only on lines that were not there before. Without the text before (a refactor, a patch)
the whole file is judged.

  py_type_hints   every parameter (but self / cls) and the return (but __init__'s) annotated
  py_docstrings   every function with a docstring
  text_absent     a text the user never wants written ("print()" means a call: "print (" counts too)
"""

from __future__ import annotations

import ast
import re
from collections import Counter

from engine.memory.rule_hooks.spec import PY_DOCSTRINGS, PY_TYPE_HINTS, TEXT_ABSENT

MAX_LISTED = 8
MAX_CHARS = 400_000                     # a bigger file is not parsed (the check says nothing)


# --------------------------------------------------------------------------- #
# Python functions
# --------------------------------------------------------------------------- #

def _functions(source: str) -> list[ast.FunctionDef | ast.AsyncFunctionDef] | None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None                                     # not valid Python: another check says so
    return [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _changed(after: str, before: str | None) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    """The functions of `after` that are new or whose definition changed."""
    functions = _functions(after) or []
    old = _functions(before) if before else None
    if not old:
        return functions
    known = Counter(ast.dump(node) for node in old)
    return [node for node in functions if not known[ast.dump(node)]]


def _missing_hints(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    arguments = node.args
    names = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs,
             *([arguments.vararg] if arguments.vararg else []), *([arguments.kwarg] if arguments.kwarg else [])]
    if any(arg.annotation is None and arg.arg not in ("self", "cls") for arg in names):
        return True
    return node.returns is None and node.name != "__init__"


def _listed(nodes: list) -> str:
    shown = [f"{node.name} (line {node.lineno})" for node in nodes[:MAX_LISTED]]
    more = len(nodes) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


# --------------------------------------------------------------------------- #
# A text never written
# --------------------------------------------------------------------------- #

def text_pattern(text: str) -> re.Pattern:
    """The forbidden text as a pattern: whole words at its word edges; "name()" any call of name."""
    text = text.strip()
    if text.endswith("()") and re.fullmatch(r"[A-Za-z_][\w.]*\(\)", text):
        return re.compile(r"(?<![\w.])" + re.escape(text[:-2]) + r"\s*\(")
    start = r"(?<!\w)" if text[:1].isalnum() or text[:1] == "_" else ""
    end = r"(?!\w)" if text[-1:].isalnum() or text[-1:] == "_" else ""
    return re.compile(start + re.escape(text) + end)


def _added_lines(after: str, before: str | None) -> list[tuple[int, str]]:
    lines = after.splitlines()
    if not before:
        return list(enumerate(lines, start=1))
    old = Counter(before.splitlines())
    added = []
    for number, line in enumerate(lines, start=1):
        if old[line]:
            old[line] -= 1
        else:
            added.append((number, line))
    return added


# --------------------------------------------------------------------------- #
# One file
# --------------------------------------------------------------------------- #

def problems(checks: tuple[str, ...], after: str, before: str | None = None, text: str = "",
             python: bool = True) -> list[str]:
    """What the written text breaks ([] = it follows the rule). python: the file is Python (its checks apply)."""
    if len(after) > MAX_CHARS:
        return []
    found: list[str] = []
    changed = _changed(after, before) if python and ({PY_TYPE_HINTS, PY_DOCSTRINGS} & set(checks)) else []
    if PY_TYPE_HINTS in checks:
        missing = [node for node in changed if _missing_hints(node)]
        if missing:
            found.append(f"functions without complete type hints: {_listed(missing)}")
    if PY_DOCSTRINGS in checks:
        missing = [node for node in changed if ast.get_docstring(node) is None]
        if missing:
            found.append(f"functions without a docstring: {_listed(missing)}")
    if TEXT_ABSENT in checks and text.strip():
        pattern = text_pattern(text)
        lines = [number for number, line in _added_lines(after, before) if pattern.search(line)]
        if lines:
            shown = ", ".join(str(number) for number in lines[:MAX_LISTED])
            found.append(f"\"{text.strip()}\" written on line{'s' if len(lines) > 1 else ''} {shown}")
    return found
