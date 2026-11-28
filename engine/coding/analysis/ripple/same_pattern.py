"""
Same-pattern sweep (agent.same_pattern_sweep): an expression the turn's diff removed that is still present elsewhere
in the project gets ONE note at the end of the turn, deterministic and bounded.

Real case, run 65e7dc87: the fix replaced `round(float(...))` in line_vat and kept it in the adjacent line_net, so the
same rounding bug stayed one function above. The expressions are the distinctive ones a fix replaces: nested calls
(`round(float(`) and calls with a literal argument (`strftime("%d/%m/%Y"`). Not a turn that restructures code
(over MAX_REMOVED_LINES removed lines). The count must fall: an expression that only moved is no fix. Tests, docs and
comments are not looked at, nor files in another language. The walk stops at MAX_SWEEP_S.
"""

from __future__ import annotations

import difflib
import re
import time
from itertools import chain
from pathlib import Path
from typing import Iterable, Iterator

from engine.coding.analysis.ripple.model import CODE_SUFFIXES, FileChange, Repo, _suffix, is_doc_path, is_test_path

MAX_REMOVED_LINES = 40
MAX_PATTERNS = 12
MAX_LOCATIONS = 3
MAX_SWEEP_S = 0.08
LINE_CHARS = 100
# Overlapping matches (lookahead): `Decimal(str(round(float(` gives every nested pair
NESTED_CALL = re.compile(r"(?<![\w.])(?=([A-Za-z_][\w.]*\(\s*[A-Za-z_][\w.]*\())")
LITERAL_CALL = re.compile(r"(?<![\w])[A-Za-z_][\w.]*\(\s*[rbf]?(?:\"[^\"\n]{3,40}\"|'[^'\n]{3,40}')")
COMMON = frozenset({"print", "len", "str", "int", "list", "dict", "set", "tuple", "sorted", "range", "enumerate",
                    "repr", "isinstance", "super", "open", "assert", "return", "if", "while", "for", "not", "and",
                    "or", "msg",
                    "console.log", "logger.info", "logger.debug", "logger.warning", "logger.error", "logging.info",
                    "logging.debug", "logging.warning", "logging.error"})
NOTE = ("[Same pattern] Your change removed {patterns}, but the same expression is still here:\n{where}\n"
        "If this has the same bug, fix it too; if not, ignore this note and finish. No need to explain.")


def _shape(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _distinctive(pattern: str) -> bool:
    return pattern.split("(", 1)[0] not in COMMON


def _removed_lines(change: FileChange) -> list[str]:
    before, after = (change.before or "").splitlines(), (change.after or "").splitlines()
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
    return [line for tag, i1, i2, _, _ in matcher.get_opcodes() if tag != "equal" for line in before[i1:i2]]


def removed_expressions(changes: Iterable[FileChange]) -> list[tuple[str, str]]:
    """(expression, file) the diff removed, the fewer the better: [] for a restructuring turn."""
    code = [c for c in changes if c.before is not None and _suffix(c.path) in CODE_SUFFIXES
            and not is_test_path(c.path) and not is_doc_path(c.path)]
    removed = [(c, _removed_lines(c)) for c in code]
    if sum(len(lines) for _, lines in removed) > MAX_REMOVED_LINES:
        return []
    found: dict[str, str] = {}
    for change, lines in removed:
        for line in lines:
            if line.lstrip().startswith(("#", "//", "*")):
                continue
            nested = [m.group(1) for m in NESTED_CALL.finditer(line)]
            for pattern in nested + [m.group(0) for m in LITERAL_CALL.finditer(line)]:
                if _distinctive(pattern):
                    found.setdefault(pattern, change.path)
    return [(pattern, rel) for pattern, rel in list(found.items())[:MAX_PATTERNS]
            if _fell(pattern, changes)]


def _fell(pattern: str, changes: Iterable[FileChange]) -> bool:
    shape = _shape(pattern)
    before = sum(_shape(c.before or "").count(shape) for c in changes)
    after = sum(_shape(c.after or "").count(shape) for c in changes)
    return after < before


def _candidates(repo: Repo, suffixes: set[str]) -> Iterator[str]:
    """The changed files first (the adjacent function), then the project, lazily: the walk obeys the deadline."""
    seen = set()
    for rel in chain(repo.changes, repo._walk(repo.root)):
        if rel not in seen and _suffix(rel) in suffixes and not is_test_path(rel) and not is_doc_path(rel):
            seen.add(rel)
            yield rel


def sweep(root: Path, changes: list[FileChange]) -> str:
    """The note of the turn, "" when nothing was left behind."""
    expressions = removed_expressions(changes)
    if not expressions:
        return ""
    deadline = time.monotonic() + MAX_SWEEP_S
    repo = Repo(Path(root), [c for c in changes if c.before != c.after])
    shapes = {_shape(pattern): pattern for pattern, _ in expressions}
    named: dict[str, None] = {}
    hits: list[str] = []
    for rel in _candidates(repo, {_suffix(source) for _, source in expressions}):
        if time.monotonic() > deadline or len(hits) >= MAX_LOCATIONS:
            break
        text = repo.text(rel)
        if not text or not any(shape.rsplit("(", 2)[-2] in text for shape in shapes):     # cheap, on the inner call
            continue
        for number, line in enumerate(text.splitlines(), 1):
            flat = _shape(line)
            found = [pattern for shape, pattern in shapes.items() if shape in flat]
            if found and not line.lstrip().startswith(("#", "//")) and len(hits) < MAX_LOCATIONS:
                named.update(dict.fromkeys(found))
                hits.append(f"- {rel}:{number}: {line.strip()[:LINE_CHARS]}")
    if not hits:
        return ""
    return NOTE.format(patterns=", ".join(f"`{pattern}`" for pattern in list(named)[:MAX_LOCATIONS]),
                       where="\n".join(hits))
