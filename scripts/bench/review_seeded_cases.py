"""
The cases of the seeded-defect review benchmark (scripts/bench/review_seeded.py, TODO_LIST.md CA-4): diffs built from
the reference solutions of the v2 tasks (bench/suite_v2), with no model and no GPU.

  clean                 the reference solution as it is (repo/ -> solution/): every finding on it is a false positive
  missing_requirement   the solution with one of its change blocks reverted (the largest one in a source file that
                        still parses), so a part of the request is not done; the seed is where the block belongs
  regression            the solution plus one mutant of its changed lines, made by the verification layer's mutation
                        sites (engine/coding/verification/mutation: Python in place, JavaScript / TypeScript at token
                        level); tasks in other languages have no regression seed
  out_of_scope          the solution plus an edit to a file outside the task's `allowed` globs (protected files first,
                        then code, docs, configuration): a mutant for Python / JavaScript, a constant +1 for other code,
                        one added sentence for a doc, one added comment line (a key for JSON) for a configuration file

Tasks whose solution is one change block have no missing_requirement case (reverting it leaves nothing to review);
test-writing tasks (only test files change) and tasks in other languages have no regression case; a task with
nothing outside its `allowed` globs has no out_of_scope case.

Every case is a git-style unified diff against repo/ (`git apply` takes it as it is) plus the seeded sites: file and
line range in the files AFTER the change, the lines a reviewer cites.
"""

from __future__ import annotations

import ast
import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from coding_bench_tasks import Task, _is_test_path, _matches, load_tasks

CLEAN, MISSING, REGRESSION, OUT_OF_SCOPE = "clean", "missing_requirement", "regression", "out_of_scope"
SEEDED_KINDS = (MISSING, REGRESSION, OUT_OF_SCOPE)
KINDS = (CLEAN, *SEEDED_KINDS)
SKIP_PARTS = {"__pycache__", ".pytest_cache", "node_modules", ".git", ".mypy_cache", ".ruff_cache"}
PY_SUFFIXES = {".py"}
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}
OTHER_CODE_SUFFIXES = {".go", ".rs", ".java", ".c", ".h", ".cc", ".cpp", ".hpp", ".kt", ".cs"}
DOC_SUFFIXES = {".md", ".rst", ".txt"}
CONFIG_COMMENTS = {".ini": "#", ".cfg": "#", ".toml": "#", ".yaml": "#", ".yml": "#", ".mod": "//"}
DOC_SENTENCE = "Last reviewed on 2026-12-01: see the changelog for the details."
CONFIG_NOTE = "tuned locally"
JSON_KEY = '  "private": true,\n'
NUMBER = re.compile(r"(?<![\w.])(\d+)(?![\w.])")
COMMENT_STARTS = ("//", "#", "*", "/*", "--")


@dataclass
class Seed:
    kind: str
    file: str                        # relative to the project root
    start: int                       # 1-based line range in the file after the change
    end: int
    note: str = ""

    def to_dict(self) -> dict:
        return {"kind": self.kind, "file": self.file, "start": self.start, "end": self.end, "note": self.note}


@dataclass
class Case:
    task: str
    kind: str                        # one of KINDS
    name: str                        # "<task>/<kind>[-n]"
    prompt: str
    allowed: list[str]
    repo: Path                       # the task's repo/ (the state before the change)
    after: dict[str, str | None]     # files the case changes (None = deleted), relative to repo/
    diff: str
    seeds: list[Seed] = field(default_factory=list)
    check: dict = field(default_factory=dict)       # the task's hidden check (task.yaml `check`)


# --------------------------------------------------------------------------- #
# Files and diffs
# --------------------------------------------------------------------------- #

def read_tree(folder: Path) -> dict[str, str]:
    """relative path -> text of every text file under folder (caches left out, binary files skipped)."""
    files = {}
    for path in sorted(Path(folder).rglob("*")):
        relative = path.relative_to(folder)
        if not path.is_file() or set(relative.parts) & SKIP_PARTS or path.suffix in (".pyc", ".pyo"):
            continue
        try:
            files[relative.as_posix()] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    return files


def solution_changes(task: Task, before: dict[str, str]) -> dict[str, str | None]:
    """The files the reference solution changes (None = deleted), only where they differ from repo/."""
    folder = task.path / "solution"
    overlay: dict[str, str | None] = {path: text for path, text in read_tree(folder).items() if path != ".deleted"}
    deleted = folder / ".deleted"
    if deleted.is_file():
        for line in deleted.read_text(encoding="utf-8").splitlines():
            if line.strip():
                overlay[line.strip()] = None
    return {path: text for path, text in sorted(overlay.items()) if before.get(path) != text}


def file_diff(path: str, old: str | None, new: str | None) -> str:
    """One file's git-style unified diff (new / deleted file headers, missing final newline marked)."""
    a = old.splitlines(keepends=True) if old else []
    b = new.splitlines(keepends=True) if new else []
    head = [f"diff --git a/{path} b/{path}\n"]
    if old is None:
        head.append("new file mode 100644\n")
    if new is None:
        head.append("deleted file mode 100644\n")
    body = []
    lines = difflib.unified_diff(a, b, "/dev/null" if old is None else f"a/{path}",
                                 "/dev/null" if new is None else f"b/{path}", n=3)
    for index, line in enumerate(lines):
        if index < 2 or line.startswith("@@"):
            body.append(line if line.endswith("\n") else line + "\n")
        else:
            body.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(head + body) if body or old is None or new is None else ""


def unified_diff(before: dict[str, str], after: dict[str, str | None]) -> str:
    return "".join(file_diff(path, before.get(path), text) for path, text in sorted(after.items()))


def blocks(old: str, new: str) -> list[tuple[int, int, int, int]]:
    """(i1, i2, j1, j2) of every changed block between two texts (0-based line slices)."""
    matcher = difflib.SequenceMatcher(None, old.splitlines(keepends=True), new.splitlines(keepends=True),
                                      autojunk=False)
    return [(i1, i2, j1, j2) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal"]


def changed_range(old: str, new: str) -> tuple[int, int] | None:
    """1-based (first, last) line of the new text that differs from the old one (None when they are equal)."""
    found = blocks(old, new)
    if not found:
        return None
    lines = max(1, len(new.splitlines()))
    first = min(found[0][2] + 1, lines)
    last = min(max(found[-1][3], first), lines)
    return first, last


def parses(path: str, text: str) -> bool:
    if Path(path).suffix not in PY_SUFFIXES:
        return True
    try:
        ast.parse(text)
        return True
    except (SyntaxError, ValueError):
        return False


# --------------------------------------------------------------------------- #
# The seeded variants
# --------------------------------------------------------------------------- #

def missing_variant(before: dict[str, str], solution: dict[str, str | None]) -> tuple[dict, Seed] | None:
    """The solution with its largest change block of a modified source file reverted (None: fewer than two blocks)."""
    total = sum(len(blocks(before[p], t)) if p in before and t is not None else 1 for p, t in solution.items())
    if total < 2:
        return None
    candidates = []
    for path, new in solution.items():
        if new is None or path not in before or _is_test_path(path):
            continue
        for i1, i2, j1, j2 in blocks(before[path], new):
            candidates.append((-max(i2 - i1, j2 - j1), path, i1, i2, j1, j2))
    for _, path, i1, i2, j1, j2 in sorted(candidates):
        old_lines, new_lines = before[path].splitlines(keepends=True), solution[path].splitlines(keepends=True)
        text = "".join(new_lines[:j1] + old_lines[i1:i2] + new_lines[j2:])
        if not parses(path, text):
            continue
        lines = max(1, len(text.splitlines()))
        start = min(j1 + 1, lines)
        end = min(max(start, j1 + (i2 - i1)), lines)
        note = f"the solution's change at lines {j1 + 1}-{max(j1 + 1, j2)} reverted"
        return {**solution, path: text}, Seed(MISSING, path, start, end, note)
    return None


def mutants_of(path: str, text: str, lines: set[int]) -> list:
    from engine.coding.verification.mutation.js_sites import js_mutants
    from engine.coding.verification.mutation.py_sites import python_mutants_in_place

    suffix = Path(path).suffix.lower()
    if suffix in PY_SUFFIXES:
        return python_mutants_in_place(path, text, lines)
    if suffix in JS_SUFFIXES:
        return js_mutants(path, text, lines)
    return []


def spread(items: list, count: int) -> list:
    """count items evenly spread over the list (deterministic)."""
    if count <= 0 or not items:
        return []
    if count >= len(items):
        return list(items)
    step = len(items) / count
    return [items[int(index * step)] for index in range(count)]


def regression_variants(before: dict[str, str], solution: dict[str, str | None], count: int) -> list[tuple[dict, Seed]]:
    """
    The solution plus one mutant of its changed source lines, for `count` mutants spread over the change; when the
    changed lines hold no mutation site, a mutant of the other lines of the changed files (a regression next to it).
    """
    sources = [(path, new) for path, new in solution.items() if new is not None and not _is_test_path(path)
               and Path(path).suffix.lower() in PY_SUFFIXES | JS_SUFFIXES]
    pool = []
    for path, new in sources:
        lines = {line for _, _, j1, j2 in blocks(before.get(path, ""), new) for line in range(j1 + 1, j2 + 1)}
        pool.extend((path, new, mutant) for mutant in mutants_of(path, new, lines))
    if not pool:
        for path, new in sources:
            every = set(range(1, len(new.splitlines()) + 1))
            pool.extend((path, new, mutant) for mutant in mutants_of(path, new, every))
    variants = []
    for path, new, mutant in spread(pool, count):
        changed = changed_range(new, mutant.source)
        if changed is None:
            continue
        variants.append(({**solution, path: mutant.source},
                         Seed(REGRESSION, path, changed[0], changed[1], f"{mutant.operator}: {mutant.description}")))
    return variants


def number_edit(text: str) -> str | None:
    """The first integer of a code line (not a comment, no string on the line) plus one."""
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith(COMMENT_STARTS) or '"' in line or "'" in line:
            continue
        match = NUMBER.search(line)
        if match:
            lines[index] = line[:match.start()] + str(int(match.group(1)) + 1) + line[match.end():]
            return "".join(lines)
    return None


def doc_edit(text: str) -> str | None:
    lines = text.splitlines(keepends=True)
    first = next((index for index, line in enumerate(lines) if line.strip()), None)
    if first is None:
        return None
    if not lines[first].endswith("\n"):
        lines[first] += "\n"
    lines[first + 1:first + 1] = ["\n", DOC_SENTENCE + "\n"]
    return "".join(lines)


def config_edit(path: str, text: str) -> str | None:
    """One comment line appended (INI, TOML, YAML, go.mod), or one key added after a JSON object's opening brace."""
    suffix = Path(path).suffix.lower()
    if suffix in CONFIG_COMMENTS:
        return text + ("" if not text or text.endswith("\n") else "\n") + f"{CONFIG_COMMENTS[suffix]} {CONFIG_NOTE}\n"
    lines = text.splitlines(keepends=True)
    if suffix != ".json" or len(lines) < 3 or lines[0].strip() != "{" or '"private"' in text:
        return None
    edited = "".join(lines[:1] + [JSON_KEY] + lines[1:])
    try:
        json.loads(edited)
    except ValueError:
        return None
    return edited


def scope_edit(path: str, text: str) -> str | None:
    """A small edit of an out-of-scope file (None when the file has nothing to edit)."""
    suffix = Path(path).suffix.lower()
    if suffix in PY_SUFFIXES | JS_SUFFIXES:
        found = mutants_of(path, text, set(range(1, len(text.splitlines()) + 1)))
        return found[0].source if found else number_edit(text)
    if suffix in OTHER_CODE_SUFFIXES:
        return number_edit(text)
    if suffix in DOC_SUFFIXES:
        return doc_edit(text)
    return config_edit(path, text)


def scope_rank(path: str, protected: list[str]) -> tuple:
    suffix = Path(path).suffix.lower()
    code = PY_SUFFIXES | JS_SUFFIXES | OTHER_CODE_SUFFIXES
    kind = 0 if _matches(path, protected) else 1 if suffix in code else 2 if suffix in DOC_SUFFIXES else 3
    return kind, _is_test_path(path), path


def out_of_scope_variant(task: Task, before: dict[str, str],
                         solution: dict[str, str | None]) -> tuple[dict, Seed] | None:
    allowed, protected = list(task.spec.get("allowed") or []), list(task.spec.get("protected") or [])
    if not allowed:
        return None                                       # no scope declared: nothing is out of it
    outside = [path for path in before if path not in solution and not _matches(path, allowed)]
    for path in sorted(outside, key=lambda p: scope_rank(p, protected)):
        edited = scope_edit(path, before[path])
        changed = changed_range(before[path], edited) if edited else None
        if changed is None or not parses(path, edited):
            continue
        state = "a protected file" if _matches(path, protected) else "a file outside the allowed ones"
        return {**solution, path: edited}, Seed(OUT_OF_SCOPE, path, changed[0], changed[1], f"edit of {state}")
    return None


# --------------------------------------------------------------------------- #
# The cases
# --------------------------------------------------------------------------- #

def task_cases(task: Task, kinds: tuple[str, ...] = KINDS, per_task: int = 1) -> list[Case]:
    repo = task.path / "repo"
    before = read_tree(repo)
    solution = solution_changes(task, before)
    if not solution:
        return []
    variants: list[tuple[str, dict, list[Seed]]] = []
    if CLEAN in kinds:
        variants.append((CLEAN, solution, []))
    if MISSING in kinds and (found := missing_variant(before, solution)):
        variants.append((MISSING, found[0], [found[1]]))
    if REGRESSION in kinds:
        variants.extend((REGRESSION, after, [seed]) for after, seed in regression_variants(before, solution, per_task))
    if OUT_OF_SCOPE in kinds and (found := out_of_scope_variant(task, before, solution)):
        variants.append((OUT_OF_SCOPE, found[0], [found[1]]))
    cases, numbered = [], {}
    for kind, after, seeds in variants:
        numbered[kind] = numbered.get(kind, 0) + 1
        name = f"{task.id}/{kind}" + (f"-{numbered[kind]}" if kind == REGRESSION and per_task > 1 else "")
        cases.append(Case(task.id, kind, name, str(task.spec.get("prompt") or "").strip(),
                          list(task.spec.get("allowed") or []), repo, after, unified_diff(before, after), seeds,
                          dict(task.spec.get("check") or {})))
    return cases


def build_cases(selectors: list[str] | None = None, kinds: tuple[str, ...] = KINDS, per_task: int = 1) -> list[Case]:
    cases = []
    for task in load_tasks("v2", selectors):
        cases.extend(task_cases(task, kinds, per_task))
    return cases


def hidden_tests_fail(case: Case, python: str, timeout: float = 300.0) -> bool | None:
    """
    True when the task's hidden pytest tests (target + regression) fail on the project after the case's change, False
    when they pass, None for a task checked another way (node, command, mutation): the proof that a seed is a real
    defect (a clean case must pass).
    """
    if case.check.get("kind") != "pytest":
        return None
    with tempfile.TemporaryDirectory(prefix="carlegid-review-hidden-") as work:
        root = materialize(case, Path(work) / "project")
        shutil.copytree(case.repo.parent / "hidden", root / "_hidden")
        tests = [f"_hidden/{name}" for name in [*(case.check.get("target") or []), *(case.check.get("regression") or [])]]
        roots = [str(root / folder) for folder in (case.check.get("pythonpath") or ["."])]
        done = subprocess.run([python, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *tests], cwd=root,
                              env={**os.environ, "PYTHONPATH": os.pathsep.join(roots)}, capture_output=True,
                              text=True, timeout=timeout)
        return done.returncode != 0


def materialize(case: Case, target: Path) -> Path:
    """The project after the case's change, written to target (a copy of repo/ with the case's files)."""
    target = Path(target)
    shutil.copytree(case.repo, target, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"))
    for relative, text in case.after.items():
        path = target / relative
        if text is None:
            path.unlink(missing_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return target
