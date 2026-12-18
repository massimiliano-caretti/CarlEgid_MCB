"""
Which functions a requirement speaks of (LAB-3): the top-level Python functions of the files the turn changed.

  changed_functions(root, changes)   [(relative path, original text | None)] -> [Function]: every top-level function of
                                     the changed source files (tests left out), with "changed" (new, or its code differs
                                     from the original) and the original text of its file (the red/green proof)
  plan(requirements, functions)      -> [Planned]: the (requirement, function, partner) to run, and the requirements
                                     that cannot run, each with its reason (never dropped: "not checked")

A requirement applies to
  named   the functions its sentence names (`to_utc`, to_utc(), a bare snake_case / camelCase word) among the changed
          files' functions: blocking when it fails
  sole    else the one public function the turn changed: blocking
  words   else the changed public function whose name shares the most words with the sentence (one clear best):
          reported, NOT blocking (the requirement may speak of another function)
A requirement read from a spec or an issue (not the request) applies only to the functions it names. A round trip needs
the inverse: the other function of the sentence's `outer(inner(x)) == x`, or a pair of cues.INVERSE_PAIRS
(encode / decode, to_x / from_x...) among the changed files' functions.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.verification.properties import cues
from engine.coding.verification.properties.extract import REQUEST, Requirement

MAX_TARGETS_PER_REQUIREMENT = 3
MAX_CHECKS = 16
MAX_FILE_BYTES = 400_000
NAMED, SOLE, WORDS = "named", "sole", "words"
# Reasons a requirement does not run (results.py turns them into translated texts)
NO_FUNCTION, AMBIGUOUS, NO_PARTNER, NOT_PYTHON = "no_function", "ambiguous", "no_partner", "not_python"


@dataclass(frozen=True)
class Function:
    name: str
    relative: str                       # project-relative path of its file
    module: str | None                  # dotted module (None: not importable by name; loaded from the file)
    changed: bool                       # new, or its code differs from the original
    original: str | None = None         # the ORIGINAL text of its file (None: the file is new)
    existed: bool = False               # the function was in the original file
    doc: str = ""

    @property
    def public(self) -> bool:
        return not self.name.startswith("_")

    @property
    def label(self) -> str:
        return f"{self.module or self.relative}.{self.name}" if self.module else f"{self.relative}:{self.name}"


@dataclass
class Planned:
    requirement: Requirement
    function: Function | None = None
    partner: Function | None = None
    how: str = ""                        # named | sole | words
    reason: str = ""                     # set when it does not run
    params: dict = field(default_factory=dict)

    @property
    def blocking(self) -> bool:
        return self.how in (NAMED, SOLE)


def _top_functions(text: str) -> dict[str, ast.AST]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return {}
    return {node.name: node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def changed_functions(root: Path, changes: list[tuple[str, str | None]]) -> list[Function]:
    from engine.coding.verification.impact import is_test_file
    from engine.coding.verification.redgreen import python_probe_module

    found: list[Function] = []
    for relative, original in changes:
        if not relative.endswith(".py") or is_test_file(relative):
            continue
        path = Path(root) / relative
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            current = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        before = _top_functions(original or "")
        for name, node in _top_functions(current).items():
            old = before.get(name)
            found.append(Function(name, relative, python_probe_module(relative),
                                  changed=old is None or ast.dump(old) != ast.dump(node), original=original,
                                  existed=old is not None, doc=(ast.get_docstring(node) or "")[:300]))
    return found


def other_languages(changes: list[tuple[str, str | None]]) -> bool:
    """The turn changed source code, none of it Python (the checks run on Python only)."""
    from engine.coding.verification.redgreen import CODE_SUFFIXES
    from engine.coding.verification.impact import is_test_file

    suffixes = {Path(relative).suffix for relative, _original in changes if not is_test_file(relative)}
    return bool(suffixes & CODE_SUFFIXES) and ".py" not in suffixes


_CAMEL_OR_SNAKE = re.compile(r"_|[a-z][A-Z]")
_CONTENT_WORD = re.compile(r"[a-zA-Zà-ÿ]{3,}")


def _named(requirement: Requirement, functions: list[Function]) -> list[Function]:
    names = set(requirement.names)
    names |= {word for word in requirement.words if _CAMEL_OR_SNAKE.search(word)}
    return [function for function in functions if function.name in names]


def _name_words(name: str) -> set[str]:
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", name).replace("_", " ").lower()
    return {word for word in spaced.split() if len(word) >= 3}


def _best_by_words(requirement: Requirement, candidates: list[Function]) -> Function | None:
    words = {word.lower() for word in _CONTENT_WORD.findall(requirement.sentence)}
    stems = {word[:5] for word in words}
    scores = []
    for function in candidates:
        mine = _name_words(function.name) | {w.lower() for w in _CONTENT_WORD.findall(function.doc)[:40]}
        scores.append((sum(1 for word in mine if word in words or word[:5] in stems), function))
    scores.sort(key=lambda item: -item[0])
    if scores and scores[0][0] > 0 and (len(scores) == 1 or scores[0][0] > scores[1][0]):
        return scores[0][1]
    return None


def _partner(requirement: Requirement, function: Function, functions: list[Function]) -> Function | None:
    by_name = {f.name: f for f in functions}
    options = requirement.options
    if options.get("inner") == function.name and options.get("outer") in by_name:
        return by_name[options["outer"]]
    for forward, backward in cues.INVERSE_PAIRS:
        for this, that in ((forward, backward), (backward, forward)):
            if this in function.name:
                other = function.name.replace(this, that, 1)
                if other != function.name and other in by_name:
                    return by_name[other]
    named = [f for f in _named(requirement, functions) if f.name != function.name]
    return named[0] if len(named) == 1 else None


def _resolve(requirement: Requirement, functions: list[Function]) -> tuple[list[Function], str, str]:
    """(functions, how, reason when none)."""
    named = _named(requirement, functions)
    if requirement.kind == cues.ROUNDTRIP and named:
        inner = requirement.options.get("inner")
        named = [f for f in named if f.name == inner] or named[:1]
    if named:
        return named[:MAX_TARGETS_PER_REQUIREMENT], NAMED, ""
    if requirement.source != REQUEST:
        return [], "", NO_FUNCTION                          # a spec's sentence must name what it speaks of
    candidates = [f for f in functions if f.changed and f.public]
    if not candidates:
        return [], "", NO_FUNCTION
    if len(candidates) == 1:
        return candidates, SOLE, ""
    best = _best_by_words(requirement, candidates)
    return ([best], WORDS, "") if best is not None else ([], "", AMBIGUOUS)


def plan(requirements: list[Requirement], functions: list[Function], *, python_only: bool = True) -> list[Planned]:
    planned: list[Planned] = []
    for requirement in requirements:
        if not functions:
            planned.append(Planned(requirement, reason=NOT_PYTHON if not python_only else NO_FUNCTION))
            continue
        chosen, how, reason = _resolve(requirement, functions)
        if not chosen:
            planned.append(Planned(requirement, reason=reason))
            continue
        for function in chosen:
            row = Planned(requirement, function, how=how, params=requirement.options)
            if requirement.kind == cues.ROUNDTRIP:
                row.partner = _partner(requirement, function, functions)
                if row.partner is None:
                    row.reason = NO_PARTNER
            planned.append(row)
    runnable = [row for row in planned if not row.reason]
    if len(runnable) > MAX_CHECKS:
        for row in runnable[MAX_CHECKS:]:
            planned.remove(row)
    return planned


__all__ = ["AMBIGUOUS", "Function", "NAMED", "NOT_PYTHON", "NO_FUNCTION", "NO_PARTNER", "Planned", "SOLE", "WORDS",
           "changed_functions", "other_languages", "plan"]
