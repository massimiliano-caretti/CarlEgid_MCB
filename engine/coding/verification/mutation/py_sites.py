"""Python mutants: the mutation sites on the changed lines and each mutant's code."""

from __future__ import annotations

import ast
import copy


from engine.coding.verification.mutation.common import BINOP_SWAP, COMPARE_SWAP, Mutant, NO_MUTATE


def _segment(text: str, node: ast.AST, limit: int = 60) -> str:
    try:
        piece = ast.get_source_segment(text, node) or ast.unparse(node)
    except Exception:
        piece = ast.unparse(node)
    piece = " ".join(piece.split())
    return piece if len(piece) <= limit else piece[:limit - 3] + "..."


def _short(code: str, limit: int = 60) -> str:
    code = " ".join(code.split())
    return code if len(code) <= limit else code[:limit - 3] + "..."


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                ids.add(id(first))
                ids.add(id(first.value))
    return ids


def _sites(tree: ast.AST, lines: set[int], text: str) -> list[tuple[int, str, int, str]]:
    """(node ordinal in ast.walk order, operator, line, variant) of every mutation site on the changed lines."""
    skip = _docstring_ids(tree)
    excluded = {number for number, line in enumerate(text.splitlines(), 1) if NO_MUTATE in line}
    in_fstring: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            in_fstring.update(id(child) for child in ast.walk(node) if child is not node)
    parents: dict[int, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node
    sites = []
    for ordinal, node in enumerate(ast.walk(tree)):
        line = getattr(node, "lineno", None)
        if line is None or line not in lines or line in excluded or id(node) in skip or id(node) in in_fstring:
            continue
        if isinstance(node, ast.Compare):
            for index, op in enumerate(node.ops):
                if type(op) in COMPARE_SWAP:
                    sites.append((ordinal, "comparison", line, str(index)))
        elif isinstance(node, ast.BoolOp):
            sites.append((ordinal, "boolean", line, ""))
        elif isinstance(node, ast.BinOp) and type(node.op) in BINOP_SWAP:
            if not (isinstance(node.left, ast.Constant) and isinstance(node.left.value, str)):
                sites.append((ordinal, "arithmetic", line, ""))
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            sites.append((ordinal, "constant", line, "bool"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, int):
            parent = parents.get(id(node))
            if not isinstance(parent, (ast.Slice,)) and not (isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.USub)):
                sites.append((ordinal, "constant", line, "int"))
        elif isinstance(node, ast.Return) and node.value is not None and not (
                isinstance(node.value, ast.Constant) and node.value.value is None):
            sites.append((ordinal, "return", line, ""))
        elif isinstance(node, ast.If):
            sites.append((ordinal, "condition", line, ""))
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            sites.append((ordinal, "condition", line, "drop-not"))
        elif isinstance(node, (ast.Expr, ast.Assign, ast.AugAssign, ast.AnnAssign)) and not (
                isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
            parent = parents.get(id(node))
            body = next((getattr(parent, name) for name in ("body", "orelse", "finalbody")
                         if node in (getattr(parent, name, None) or [])), None) if parent is not None else None
            if body is not None and len(body) > 1 and not isinstance(parent, ast.Module):
                sites.append((ordinal, "statement", line, ""))
    return sites


def _empty_like(value: ast.AST) -> ast.AST:
    if isinstance(value, ast.Constant):
        if isinstance(value.value, bool):
            return ast.Constant(not value.value)
        if isinstance(value.value, (int, float)):
            return ast.Constant(0 if value.value != 0 else 1)
        if isinstance(value.value, str):
            return ast.Constant("" if value.value else "x")
    if isinstance(value, ast.List):
        return ast.List(elts=[], ctx=ast.Load()) if value.elts else ast.Constant(None)
    if isinstance(value, ast.Dict):
        return ast.Dict(keys=[], values=[]) if value.keys else ast.Constant(None)
    if isinstance(value, ast.Tuple):
        return ast.Tuple(elts=[], ctx=ast.Load()) if value.elts else ast.Constant(None)
    return ast.Constant(None)


def _apply(tree: ast.AST, ordinal: int, operator: str, variant: str, text: str) -> str | None:
    """Mutates the node in place; returns the description (None when the site does not apply)."""
    target = next((node for index, node in enumerate(ast.walk(tree)) if index == ordinal), None)
    if target is None:
        return None
    before = _segment(text, target)
    if operator == "comparison":
        index = int(variant)
        target.ops[index] = COMPARE_SWAP[type(target.ops[index])]()
    elif operator == "boolean":
        target.op = ast.Or() if isinstance(target.op, ast.And) else ast.And()
    elif operator == "arithmetic":
        target.op = BINOP_SWAP[type(target.op)]()
    elif operator == "constant" and variant == "bool":
        target.value = not target.value
    elif operator == "constant":
        target.value = target.value + 1
    elif operator == "return":
        target.value = _empty_like(target.value)
    elif operator == "condition" and variant == "drop-not":
        replacement = target.operand
        for parent in ast.walk(tree):
            for name, value in ast.iter_fields(parent):
                if value is target:
                    setattr(parent, name, replacement)
                    return f"`{before}` -> `{_short(ast.unparse(replacement))}`"
                if isinstance(value, list) and any(item is target for item in value):
                    setattr(parent, name, [replacement if item is target else item for item in value])
                    return f"`{before}` -> `{_short(ast.unparse(replacement))}`"
        return None
    elif operator == "condition":
        target.test = ast.UnaryOp(op=ast.Not(), operand=target.test)
        return f"if condition negated: `{_short(ast.unparse(target.test.operand))}` -> `not ({_short(ast.unparse(target.test.operand), 50)})`"
    elif operator == "statement":
        for parent in ast.walk(tree):
            for name in ("body", "orelse", "finalbody"):
                body = getattr(parent, name, None)
                if isinstance(body, list) and any(item is target for item in body):
                    setattr(parent, name, [ast.Pass() if item is target else item for item in body])
                    return f"statement removed: `{before}`"
        return None
    else:
        return None
    if operator == "return":
        return f"`{before}` -> `{_short(ast.unparse(target))}`"
    return f"`{before}` -> `{_segment_unparsed(target)}`"


def _segment_unparsed(node: ast.AST) -> str:
    return _short(ast.unparse(node))


def python_mutants(relative: str, text: str, lines: set[int] | list[int]) -> list[Mutant]:
    """Every mutant of the changed lines of one Python file (each one is the whole mutated file)."""
    lines = set(lines)
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return []
    mutants = []
    for ordinal, operator, line, variant in _sites(tree, lines, text):
        fresh = copy.deepcopy(tree)
        try:
            description = _apply(fresh, ordinal, operator, variant, text)
            if description is None:
                continue
            ast.fix_missing_locations(fresh)
            source = ast.unparse(fresh)
            compile(source, relative, "exec")
        except Exception:
            continue
        mutants.append(Mutant(relative, line, operator, description, source))
    return mutants


def _span_node(original: ast.AST, operator: str, variant: str) -> ast.AST:
    """The node of the original tree whose source text a mutant replaces (the smallest one that holds the change)."""
    if operator == "return":
        return original.value
    if operator == "condition" and variant != "drop-not":
        return original.test
    return original


def _replacement(mutated: ast.AST, operator: str, variant: str) -> str:
    if operator == "statement":
        return "pass"
    if operator == "return":
        return ast.unparse(mutated.value)
    if operator == "condition" and variant == "drop-not":
        return ast.unparse(mutated.operand)
    if operator == "condition":
        return ast.unparse(mutated.test)
    return ast.unparse(mutated)


def python_mutants_in_place(relative: str, text: str, lines: set[int] | list[int]) -> list[Mutant]:
    """
    The mutants of python_mutants as minimal edits of the original text: only the source span of the mutated node is
    replaced, so formatting and comments stay and a diff against the original shows one small hunk (the seeded
    review benchmark, scripts/bench/review_seeded.py). A splice that does not parse to the same program as the
    unparsed mutant (python_mutants' source) is left out. The mutant's `source` is the spliced text.
    """
    lines = set(lines)
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return []
    originals = list(ast.walk(tree))
    data = text.encode("utf-8")                          # ast offsets are UTF-8 byte columns
    starts = [0]
    for raw in data.splitlines(keepends=True):
        starts.append(starts[-1] + len(raw))
    mutants = []
    for ordinal, operator, line, variant in _sites(tree, lines, text):
        fresh = copy.deepcopy(tree)
        mutated = list(ast.walk(fresh))[ordinal]
        try:
            description = _apply(fresh, ordinal, operator, variant, text)
            if description is None:
                continue
            ast.fix_missing_locations(fresh)
            expected = ast.unparse(fresh)
            span = _span_node(originals[ordinal], operator, variant)
            begin = starts[span.lineno - 1] + span.col_offset
            end = starts[span.end_lineno - 1] + span.end_col_offset
            replacement = _replacement(mutated, operator, variant)
        except Exception:
            continue
        for candidate in (replacement, f"({replacement})"):
            spliced = (data[:begin] + candidate.encode("utf-8") + data[end:]).decode("utf-8")
            try:
                same = ast.unparse(ast.parse(spliced)) == expected
            except (SyntaxError, ValueError, RecursionError, UnicodeDecodeError):
                same = False
            if same:
                mutants.append(Mutant(relative, line, operator, description, spliced))
                break
    return mutants
