"""
An edit that only observes the code is not a fix.

Small models add a print in the middle of a function and, to print a value, give it a name first:
    return round(price * quantity, 2)   ->   raw = price * quantity
                                             print(f"DEBUG raw={raw}")
                                             return round(raw, 2)
Only the print is a debug line, so the debugging protocol took the edit for the fix ("Fix applied. Run the reproduction
again"), and the next red run read "your hypothesis was probably wrong": 33 times in the recorded bench runs, 32 of them
in runs that failed. Here the two texts are compared as code: without comments, docstrings, the debug lines the edit
added, the imports only those lines needed, and the new names used once by the statement that follows.

  observes_only(before, after, lenient)      -> bool   Python only; False when it cannot be told (it counts as a fix)
  edit_observes_only(name, arguments, result) -> bool   the same for a finished edit call
"""

from __future__ import annotations

import ast
import textwrap
from collections import Counter

from engine.agents.modes.debug_mode.detection import is_debug_line

MAX_CHARS = 400_000
SIMPLE = (ast.Return, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr, ast.Raise, ast.Assert)


def observes_only(before: str, after: str, lenient: bool = True) -> bool:
    """The edit changes nothing the program computes: comments, debug lines and what they need (also their removal)."""
    if len(before) + len(after) > MAX_CHARS or not before.strip() or before == after:
        return False
    try:
        old, new = (ast.parse(textwrap.dedent(text)) for text in (before, after))
        known_old, known_new = _names(old), _names(new)
        printed = _without_debug(new, _statements(old), lenient)
        removed = _without_debug(old, _statements(new), False)           # a removal: only what is marked as debug code
        _inline(new, known_old, printed)
        _inline(old, known_new, removed)
        _drop_unused_imports(new, printed)
        _drop_unused_imports(old, removed)
        return ast.dump(old) == ast.dump(new)
    except (SyntaxError, ValueError, RecursionError):
        return False


def edit_observes_only(name: str, arguments: dict, result) -> bool:
    """The whole file before and after when the tool gives them, else the texts of edit_file / multi_edit."""
    texts = getattr(result, "edit_texts", None)
    if isinstance(texts, (tuple, list)) and len(texts) >= 3:
        return observes_only(str(texts[1] or ""), str(texts[2] or ""))
    edits = [arguments] if name == "edit_file" else arguments.get("edits") if name == "multi_edit" else None
    if not isinstance(edits, list) or not edits:
        return False
    return all(isinstance(edit, dict) and observes_only(str(edit.get("old_text") or ""), str(edit.get("new_text") or ""))
               for edit in edits)


def _blocks(tree: ast.AST):
    """Every list of statements of the tree."""
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(node, field, None)
            if isinstance(block, list):
                yield block


def _statements(tree: ast.AST) -> Counter:
    return Counter(ast.dump(statement) for block in _blocks(tree) for statement in block)


def _without_debug(tree: ast.AST, other: Counter, lenient: bool) -> set[str]:
    """Removes docstrings and the debug statements the other text does not have; the names those statements used."""
    used: set[str] = set()
    left = Counter(other)
    for block in list(_blocks(tree)):
        kept = []
        for statement in block:
            key = ast.dump(statement)
            if left[key] > 0:
                left[key] -= 1
            elif isinstance(statement, ast.Expr) and is_debug_line(ast.unparse(statement), lenient=lenient):
                used |= _names(statement)
                continue
            if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant) \
                    and isinstance(statement.value.value, str):
                continue
            kept.append(statement)
        block[:] = kept
    return used


def _names(node: ast.AST) -> set[str]:
    return {item.id for item in ast.walk(node) if isinstance(item, ast.Name)}


def _inline(tree: ast.AST, known: set[str], printed: set[str]) -> None:
    """Puts a new name's value back where the next statement uses it (once); drops one only a debug line used."""
    counts = Counter(node.id for node in ast.walk(tree) if isinstance(node, ast.Name))
    for block in list(_blocks(tree)):
        for index in range(len(block) - 1, -1, -1):
            statement = block[index]
            if not (isinstance(statement, ast.Assign) and len(statement.targets) == 1
                    and isinstance(statement.targets[0], ast.Name)):
                continue
            name = statement.targets[0].id
            if name in known:
                continue
            following = block[index + 1] if index + 1 < len(block) else None
            if counts[name] == 1 and name in printed:
                counts.subtract(node.id for node in ast.walk(statement) if isinstance(node, ast.Name))
                del block[index]
            elif counts[name] == 2 and isinstance(following, SIMPLE) and name in _names(following):
                block[index + 1] = _Replace(name, statement.value).visit(following)
                del block[index]


class _Replace(ast.NodeTransformer):
    def __init__(self, name: str, value: ast.expr):
        self.name, self.value = name, value

    def visit_Name(self, node: ast.Name) -> ast.AST:
        return self.value if node.id == self.name and isinstance(node.ctx, ast.Load) else node


def _drop_unused_imports(tree: ast.AST, debug_names: set[str]) -> None:
    """The imports only the removed debug lines used (`import sys` for a print to stderr)."""
    names = debug_names - _names(tree)
    for block in list(_blocks(tree)):
        block[:] = [item for item in block if not (isinstance(item, (ast.Import, ast.ImportFrom)) and all(
            (alias.asname or alias.name).split(".")[0] in names for alias in item.names))]


__all__ = ["edit_observes_only", "observes_only"]
