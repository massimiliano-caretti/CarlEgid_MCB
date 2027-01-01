"""
Do the parts of a project's combined change fit together? Two tasks can change different files and still break one
contract: one renames a function or removes a parameter, the other goes on calling it as it was. No text conflicts, and
the project's tests see it only where they run that line.

  candidates(root, paths)        on the base: the Python files of the change and the files that import them
  problems(root, files, paths)   in the tree as it is: imports, calls and arguments that do not match what the project's
                                 modules define (verification/symbol_check.py, which judges only what is certain from
                                 the text) and imports of a module of the change that is no longer there
  new_problems(before, after)    what the change brings: a problem of the base is not its fault

checks.verify runs it on the scratch tree. A new problem takes "verified" away and is named; it never says "failed",
because nothing was run: an import inside try / except may be meant. Python only: the other languages have their
project's own type check and tests.
"""

from __future__ import annotations

import ast
from pathlib import Path

MAX_FILES = 300
MAX_SHOWN = 6
Problem = tuple[str, int, str]                          # file, line, what does not match


def candidates(root: Path, paths: list[str]) -> list[str]:
    from engine.coding.verification import impact

    changed = {path for path in paths if path.endswith(".py")}
    if not changed:
        return []
    _, importers, _ = impact._graphs(root, sorted(changed), True, False)
    users = set().union(*(importers.get(path, set()) for path in changed)) - changed
    return [*sorted(changed), *sorted(users)][:MAX_FILES]


def _dotted(path: str) -> set[str]:
    """The names a module of the project is imported by (root/ and root/src/ layouts, as symbol_check reads them)."""
    parts = list(Path(path).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return {".".join(names) for names in (parts, parts[1:] if parts[:1] == ["src"] else []) if names}


def _imports(tree: ast.Module, relative: str) -> list[tuple[int, str]]:
    from engine.coding.verification.symbol_check import _absolute_module

    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(node.lineno, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and (module := _absolute_module(node, relative)) is not None:
            found += [(node.lineno, name) for name in
                      ([module] if module else []) + [f"{module}.{alias.name}".strip(".") for alias in node.names]]
    return found


def problems(root: Path, files: list[str], paths: list[str]) -> list[Problem]:
    from engine.coding.verification.symbol_check import ProjectModules, symbol_problems

    modules, found = ProjectModules(root), []
    gone = {name: path for path in paths if path.endswith(".py") and not (root / path).exists()
            for name in _dotted(path) if modules.module_path(name) is None}
    for relative in files:
        try:
            text = (root / relative).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found += [(relative, item.line, item.message) for item in symbol_problems(root, relative, text, modules)]
        if not gone:
            continue
        try:
            imported = _imports(ast.parse(text), relative)
        except (SyntaxError, ValueError, RecursionError):
            continue
        lines = {(line, gone[name]) for line, name in imported if name in gone}
        found += [(relative, line, f"imports {path}, which the combined change removes") for line, path in sorted(lines)]
    return found


def new_problems(before: list[Problem], after: list[Problem]) -> list[str]:
    known = {(file, message) for file, _, message in before}
    return [f"{file}:{line} {message}" for file, line, message in after if (file, message) not in known]


def why(broken: list[str]) -> str:
    more = f" (+{len(broken) - MAX_SHOWN})" if len(broken) > MAX_SHOWN else ""
    return "the parts do not fit together: " + "; ".join(broken[:MAX_SHOWN]) + more
