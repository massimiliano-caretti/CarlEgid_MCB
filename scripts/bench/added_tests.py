"""
Tests the agent ADDED to a protected test folder are not a protected violation (2026-11-14). CarlEgid's coding method
asks it to reproduce a bug with a test in the project's tests folder (engine/agents/prompts/coding_method.py, rule 4);
the micro suite protects tests/** byte-identical, so a fix that passed every hidden check and only added a regression
test was graded FAILED and FALSE DONE (night of 13 November: 5 of the 7 protected violations, all pure additions).

A protected file counts as tests added only when nothing could weaken or bypass the checks:
  - it is a test file by name (test_*.py, *_test.py, *.test.js / .spec.js / .test.ts / .spec.ts); never conftest.py,
    a config file, an __init__.py or any other helper;
  - an existing file keeps every original line, in order (lines only inserted, none removed or changed);
  - the added lines skip nothing (skip / xfail / importorskip / collect_ignore / it.skip / .only / pytest_ hooks);
  - its added top-level lines are only imports, definitions, decorators, comments, blank lines and, in Python, string
    literals (a module docstring: 2026-11-27, the lean-9b m01 row and dual-9b-v2 m04 rows were graded failed for one);
    no module-level assignment or call that could patch the code under test for the hidden tests.
Anything else stays a protected violation, exactly as before.

  split_additions(paths, original_of, current_of)   (violations, tests_added)
  (scripts/bench/coding_bench_grading.py grade_task uses it; the row records tests_added)
"""

from __future__ import annotations

import ast
import difflib
import fnmatch
import re
from typing import Callable

TEST_NAMES = ("test_*.py", "*_test.py", "*.test.js", "*.spec.js", "*.test.ts", "*.spec.ts", "*.test.mjs")
SKIPS = re.compile(r"mark\.skip|\bskip(?:If|Unless|Test)?\(|xfail|importorskip|collect_ignore|\.skip\(|\.only\(|\bxit\(|\bxdescribe\(|\bdef pytest_")
TOP_LEVEL_OK = re.compile(r"^(?:$|#|//|@|def |async def |class |import |from |describe\(|test\(|it\(|\}|\)|const \w+ = require\(|import\{)")


def is_test_name(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(name, pattern) for pattern in TEST_NAMES)


def added_numbers(original: str | None, current: str) -> list[int] | None:
    """The 1-based numbers of the lines current adds to original, or None when an original line was removed or changed."""
    new = current.splitlines()
    if original is None:
        return list(range(1, len(new) + 1))
    numbers: list[int] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=original.splitlines(), b=new, autojunk=False).get_opcodes():
        if tag in ("delete", "replace"):
            return None
        if tag == "insert":
            numbers += range(j1 + 1, j2 + 1)
    return numbers


def added_lines(original: str | None, current: str) -> list[str] | None:
    """The lines current adds to original, or None when an original line was removed or changed."""
    numbers = added_numbers(original, current)
    if numbers is None:
        return None
    lines = current.splitlines()
    return [lines[number - 1] for number in numbers]


HARMLESS_PYTHON = (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _python_top_level_ok(current: str, numbers: list[int]) -> bool | None:
    """Every top-level statement touching an added line is an import, a definition or a string literal (a docstring);
    None when the file does not parse (the line rule then decides)."""
    try:
        tree = ast.parse(current)
    except SyntaxError:
        return None
    wanted = set(numbers)
    for node in tree.body:
        first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        if not wanted.intersection(range(first, (node.end_lineno or node.lineno) + 1)):
            continue
        literal = isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
        if not (literal or isinstance(node, HARMLESS_PYTHON)):
            return False
    return True


def only_tests_added(path: str, original: str | None, current: str | None) -> bool:
    if current is None or not is_test_name(path):
        return False
    numbers = added_numbers(original, current)
    if numbers is None:
        return False
    lines = current.splitlines()
    added = [lines[number - 1] for number in numbers]
    if any(SKIPS.search(line) for line in added):
        return False
    if path.endswith(".py"):
        verdict = _python_top_level_ok(current, numbers)
        if verdict is not None:
            return verdict
    return all(TOP_LEVEL_OK.match(line) for line in added if line and not line[0].isspace())


def split_additions(paths: list[str], original_of: Callable[[str], str | None],
                    current_of: Callable[[str], str | None]) -> tuple[list[str], list[str]]:
    violations, added = [], []
    for path in paths:
        (added if only_tests_added(path, original_of(path), current_of(path)) else violations).append(path)
    return violations, added


__all__ = ["is_test_name", "added_lines", "added_numbers", "only_tests_added", "split_additions"]
