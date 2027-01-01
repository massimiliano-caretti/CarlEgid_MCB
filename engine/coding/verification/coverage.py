"""
Changed-lines coverage (optional): which lines changed in the turn no test executed.

Used only when a coverage tool is ALREADY available (nothing is installed, absence = silently skipped):
  Python   coverage.py (also what pytest-cov uses)         -> coverage json
  node     c8 in node_modules/.bin                          -> istanbul coverage-final.json
  jest     built-in --coverage                              -> istanbul json
  vitest   @vitest/coverage-v8 or -istanbul installed       -> istanbul json
  go       built-in -coverprofile                           -> profile blocks
"""

from __future__ import annotations

import ast
import difflib
import json
import re
from pathlib import Path

from engine.coding.verification.frameworks import Framework, python_can_import


def coverage_tool(framework: Framework) -> str:
    """Name of the usable coverage tool for the framework, "" when none is installed."""
    root = framework.root
    if framework.name == "pytest" and python_can_import(framework.python, "coverage"):
        return "coverage.py"
    if framework.name == "node" and (root / "node_modules" / ".bin" / "c8").exists():
        return "c8"
    if framework.name == "jest":
        return "jest"
    if framework.name == "vitest" and any((root / "node_modules" / "@vitest" / name).is_dir()
                                          for name in ("coverage-v8", "coverage-istanbul")):
        return "vitest"
    if framework.name == "go":
        return "go"
    return ""


def _lines(text: str) -> list[str]:
    """Lines as line numbers count them: split on "\n" only (str.splitlines also splits on \x0c, \x1c-\x1e, \x85,
    \u2028..., shifting every later number) (review 2026-10-29)."""
    lines = [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]
    return lines[:-1] if lines and lines[-1] == "" else lines


def changed_lines(original: str | None, current: str) -> list[int]:
    """Line numbers (1-based, in the current file) added or modified compared with the original."""
    after = _lines(current)
    if original is None:
        return list(range(1, len(after) + 1))
    matcher = difflib.SequenceMatcher(None, _lines(original), after, autojunk=False)
    lines: list[int] = []
    for tag, _, _, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            lines += range(j1 + 1, j2 + 1)
    return lines


def _relative(name: str, cwd: Path) -> str:
    path = Path(name)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(cwd.resolve()).as_posix()
        except ValueError:
            return path.as_posix()
    return path.as_posix()


def executed_and_missing(tool: str, report: Path, cwd: Path, go_module: str = "") -> dict[str, tuple[set[int], set[int]]]:
    """file -> (executed lines, executable lines never executed)."""
    result: dict[str, tuple[set[int], set[int]]] = {}
    try:
        text = report.read_text(encoding="utf-8")
    except OSError:
        return result
    if tool == "coverage.py":
        try:
            files = json.loads(text).get("files", {})
        except (ValueError, AttributeError):
            return result
        for name, data in (files.items() if isinstance(files, dict) else ()):
            result[_relative(name, cwd)] = (set(data.get("executed_lines", [])), set(data.get("missing_lines", [])))
        return result
    if tool == "go":
        for line in text.splitlines()[1:]:
            match = re.match(r"^(.+?):(\d+)\.\d+,(\d+)\.\d+ \d+ (\d+)$", line.strip())
            if not match:
                continue
            name, start, end, count = match.group(1), int(match.group(2)), int(match.group(3)), int(match.group(4))
            if go_module and name.startswith(go_module + "/"):
                name = name[len(go_module) + 1:]
            executed, missing = result.setdefault(name, (set(), set()))
            (executed if count else missing).update(range(start, end + 1))
        for executed, missing in result.values():
            missing -= executed
        return result
    try:                                                    # istanbul (c8, nyc, jest, vitest)
        data = json.loads(text)
    except ValueError:
        return result
    for name, entry in (data.items() if isinstance(data, dict) else ()):
        if not isinstance(entry, dict):
            continue
        executed, missing = set(), set()
        for key, location in (entry.get("statementMap") or {}).items():
            try:
                lines = set(range(int(location["start"]["line"]), int(location["end"]["line"]) + 1))
            except (KeyError, TypeError, ValueError):
                continue                                    # a malformed entry: that statement is not judged
            (executed if (entry.get("s") or {}).get(key) else missing).update(lines)
        result[_relative(entry.get("path") or name, cwd)] = (executed, missing - executed)
    return result


def _python_statement_lines(path: Path) -> set[int]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError, ValueError):
        return set()
    return {node.lineno for node in ast.walk(tree) if isinstance(node, ast.stmt)
            and not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))}     # docstrings


def uncovered_changed_lines(tool: str, report: Path, cwd: Path, changed: dict[str, list[int]],
                            go_module: str = "") -> dict[str, list[int]]:
    """Changed executable lines that no test executed, per file (files absent from the report are skipped)."""
    coverage = executed_and_missing(tool, report, cwd, go_module)
    uncovered: dict[str, list[int]] = {}
    for relative, lines in changed.items():
        entry = coverage.get(relative)
        if entry is None:
            if tool != "coverage.py" or not relative.endswith(".py"):
                continue
            missing = _python_statement_lines(cwd / relative)     # never imported by any test: nothing ran
        else:
            missing = entry[1]
        numbers = sorted(set(lines) & missing)
        if numbers:
            uncovered[relative] = numbers
    return uncovered
