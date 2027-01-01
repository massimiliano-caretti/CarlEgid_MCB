"""The problems of a file: the built-in checks, only those on the changed lines, the new ones."""

from __future__ import annotations

import ast
import json
import re
import tomllib
from collections import Counter
from pathlib import Path

import yaml

from engine.coding.verification.static_parsers import (  # noqa: F401  (re-exported: import them from here)
    CARGO_SHORT, ERROR, GCC_STYLE, GO_COMPILE_ERROR, LINE_COLUMN, MYPY_LINE, RUFF_ERROR_CODES, TSC_LINE, WARNING, Problem,
    _relative_to, parse_bash_n, parse_cargo_check, parse_eslint, parse_go_vet, parse_gofmt, parse_mypy, parse_node_check,
    parse_pyflakes, parse_ruff, parse_shellcheck, parse_tsc)

from engine.coding.verification.static_checks.common import JSON_WITH_COMMENTS, SKIPPED_DIRS


def _skipped_path(relative: str) -> bool:
    return bool(set(Path(relative).parts[:-1]) & SKIPPED_DIRS)


# --------------------------------------------------------------------------- #
# Built-in syntax checks (in process: no tool needed)
# --------------------------------------------------------------------------- #

def builtin_problems(relative: str, text: str) -> tuple[str, list[Problem]] | None:
    """(tool name, problems) for the file types checked with a built-in parser; None for the others."""
    suffix = Path(relative).suffix.lower()
    name = Path(relative).name
    try:
        if suffix in (".py", ".pyw"):
            try:
                ast.parse(text, filename=relative)
            except SyntaxError as exc:
                return "python", [Problem("python", relative, exc.lineno or 0, "syntax", f"SyntaxError: {exc.msg}", ERROR)]
            return "python", []
        if suffix == ".json" and not JSON_WITH_COMMENTS.search(name) and ".vscode" not in Path(relative).parts:
            try:
                json.loads(text)
            except ValueError as exc:
                return "json", [Problem("json", relative, getattr(exc, "lineno", 0), "syntax", f"invalid JSON: {exc.msg}"
                                        if hasattr(exc, "msg") else f"invalid JSON: {exc}", ERROR)]
            return "json", []
        if suffix in (".yaml", ".yml"):
            try:
                for _ in yaml.parse(text, Loader=yaml.SafeLoader):     # syntax only: custom tags are fine
                    pass
            except yaml.YAMLError as exc:
                mark = getattr(exc, "problem_mark", None)
                problem = getattr(exc, "problem", None) or str(exc).splitlines()[0]
                return "yaml", [Problem("yaml", relative, (mark.line + 1) if mark else 0, "syntax",
                                        f"invalid YAML: {problem}", ERROR)]
            return "yaml", []
        if suffix == ".toml":
            try:
                tomllib.loads(text)
            except tomllib.TOMLDecodeError as exc:
                match = re.search(r"line (\d+)", str(exc))
                return "toml", [Problem("toml", relative, int(match.group(1)) if match else 0, "syntax",
                                        f"invalid TOML: {exc}", ERROR)]
            return "toml", []
    except RecursionError:
        return None
    return None


def _lines(text: str) -> list[str]:
    """Lines as line numbers count them: split on "\n" only (str.splitlines also splits on \x0c, \x1c-\x1e, \x85,
    \u2028..., shifting every later number) (review 2026-10-29)."""
    lines = [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]
    return lines[:-1] if lines and lines[-1] == "" else lines


def changed_lines(original: str | None, current: str) -> set[int] | None:
    """1-based lines of `current` that differ from `original` (None: a new file, every line is new)."""
    if original is None:
        return None
    import difflib

    lines: set[int] = set()
    matcher = difflib.SequenceMatcher(None, _lines(original), _lines(current), autojunk=False)
    for tag, _, _, first, last in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            lines.update(range(first + 1, last + 1))
        elif tag == "delete":
            lines.add(first + 1 if first else 1)                   # the line now where the deleted ones were
    return lines


def on_changed_lines(problems: list[Problem], originals: dict[str, str | None], root: Path) -> list[Problem]:
    """Problems of the changed files that sit on changed lines: used when the original version could not be checked
    (its old problems must not be reported as new)."""
    spans: dict[str, set[int] | None] = {}
    kept = []
    for problem in problems:
        if problem.file not in originals:
            continue
        if problem.file not in spans:
            try:
                current = (root / problem.file).read_text(encoding="utf-8", errors="replace")
            except OSError:
                current = ""
            spans[problem.file] = changed_lines(originals[problem.file], current)
        lines = spans[problem.file]
        if lines is None or problem.line in lines:
            kept.append(problem)
    return kept


def diff_problems(current: list[Problem], original: list[Problem]) -> tuple[list[Problem], int]:
    """(problems that are new, how many were already there): multiset difference on the position-free key."""
    left = Counter(p.key() for p in original)
    new, old = [], 0
    for problem in current:
        if left[problem.key()] > 0:
            left[problem.key()] -= 1
            old += 1
        else:
            new.append(problem)
    return new, old


def symbol_problems(root: Path, relative: str, text: str) -> list[Problem]:
    """Unknown symbols / arity mismatches of one Python file (see symbol_check.py)."""
    from engine.coding.verification.symbol_check import symbol_problems as check
    return check(root, relative, text)
