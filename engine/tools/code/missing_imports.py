"""
A scratch script of run_python that uses a standard module it never imports, or imports further down ("NameError: name
're' is not defined. Did you forget to import 're'?"): the import is added at its top before the run, and the result
says so.

Development traces of 2026-12-19..25, the 213 scripts stored whole: 6 failed for this one slip (re, math, random,
unicodedata), 3 of them with the import below the first use; each cost a run and a whole step of the model to send one
line. The 6 are completed, none of the other 207 is changed.

Nothing is guessed. A module is added only when
  - it is one of MODULES: plain computation and text. The ones that reach files, processes or the network are left out,
    so a script never gains a power the permission step did not read in it;
  - its name is only ever read as `name.attribute`, and the module has every one of those attributes
    (`datetime.now()` means the class, not the module: left alone);
  - the script binds that name nowhere, in any scope (but for a plain top-level `import name` below its first use), and
    has no `import *`, exec, eval, globals or NameError in it.
A file of the project run by path is never changed: there a missing import is a defect to see.
"""

from __future__ import annotations

import ast
import importlib
import warnings

MODULES = frozenset({
    "base64", "bisect", "calendar", "cmath", "collections", "copy", "datetime", "decimal", "difflib", "fractions",
    "functools", "hashlib", "heapq", "html", "itertools", "json", "math", "operator", "pprint", "random", "re",
    "statistics", "string", "textwrap", "time", "typing", "unicodedata", "uuid",
})
UNSURE = frozenset({"exec", "eval", "globals", "locals", "vars", "NameError", "__import__"})   # names bound out of sight
MAX_CHARS = 200_000


def missing(code: str) -> list[str]:
    """The modules of MODULES the script uses and never imports, or imports too late, sorted ([] on any doubt)."""
    if len(code) > MAX_CHARS:
        return []
    tree = _parsed(code)
    if tree is None:
        return []                                             # the run shows the error
    bound: set[str] = set()
    read: dict[str, int] = {}                                 # name -> times read
    attributes: dict[str, list[str]] = {}                     # name -> the attributes read on it
    first: dict[str, int] = {}                                # name -> the line of its first use
    late = {alias.name: node.lineno for node in reversed(tree.body) if isinstance(node, ast.Import)
            for alias in node.names if alias.asname is None}  # plain top-level imports: the first of each
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id in UNSURE:
                return []
            if isinstance(node.ctx, ast.Load):
                read[node.id] = read.get(node.id, 0) + 1
            else:
                bound.add(node.id)
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            attributes.setdefault(node.value.id, []).append(node.attr)
            first[node.value.id] = min(node.lineno, first.get(node.value.id, node.lineno))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    return []
                if not (alias.asname is None and late.get(alias.name) == node.lineno):
                    bound.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
        elif isinstance(node, ast.MatchMapping):
            bound.add(node.rest or "")
        elif not isinstance(node, ast.alias):                 # def, class, except ... as, case ... as
            name = getattr(node, "name", None)
            if isinstance(name, str):
                bound.add(name)
    return sorted(name for name, found in attributes.items()
                  if name in MODULES and name not in bound and first[name] < late.get(name, first[name] + 1)
                  and len(found) == read.get(name) and _has(name, found))


def _parsed(code: str) -> ast.Module | None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")                       # an invalid escape in the script is not for our log
        try:
            return ast.parse(code)
        except (SyntaxError, ValueError, RecursionError):
            return None


def _has(module: str, names: list[str]) -> bool:
    loaded = importlib.import_module(module)
    return all(hasattr(loaded, name) for name in names)


def add(code: str) -> tuple[str, str]:
    """(the script with its missing imports, the line that tells the model); (code, "") when there is nothing to add."""
    names = missing(code)
    if not names:
        return code, ""
    line = f"import {', '.join(names)}"
    tree, after = _parsed(code), 0                     # after the docstring and the __future__ imports
    for index, node in enumerate(tree.body if tree else []):
        docstring = index == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        if not docstring and not (isinstance(node, ast.ImportFrom) and node.module == "__future__"):
            break
        after = node.end_lineno or 0
    lines = code.splitlines(keepends=True)
    if after and not lines[after - 1].endswith("\n"):
        return code, ""
    changed = "".join([*lines[:after], line + "\n", *lines[after:]])
    if _parsed(changed) is None:                              # "x = 1; ..." on the docstring's line, a form feed
        return code, ""
    return changed, f"[Added at the top of the script, which used it before importing it: {line}]"


__all__ = ["MODULES", "add", "missing"]
