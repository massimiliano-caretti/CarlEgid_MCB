"""
The deterministic plan of an edit request on an open artifact (the owner, 2026-11-16: "per non perdere niente,
massima affidabilità e qualità"): a parser of the user's message, Italian and English, beside the local model.

The message is cut into its requests (words.clauses). Each kind's parser reads one request and answers a Step (the
kind's edit ops, edits/__init__.py, and one English line on what they do), or nothing when it does not understand the
whole request:

    found = plan(kind, message, files, history)
    found.files        the changed files of the SURE steps ({} = none): CarlEgid publishes them before the model runs
    found.done         what those steps did, one line each (the turn note tells the model, nothing is redone)
    found.rest         the requests left to the model, in the user's words (numbers of slides annotated after a
                       move: "slide 3 (now slide 4, «Risparmio»)")
    found.candidate    the files with the GUESSED steps applied too (a pronoun resolved from the chat, a chart over
                       columns that are not side by side): published only when the model's own change fails or
                       changes nothing
    found.complete     every request was understood with certainty: the model only confirms (no publish tool)

A step is SURE only when the parser read every word of its request that matters (an ordinal, a quoted title, a column
the sheet has); otherwise it is a candidate or nothing at all, and the model decides as before. A step that fails or
changes nothing is no step. A deck's requests all name the slides as the user saw them (one call of the slide ops);
the other kinds read each request on the state the one before left ("a column Totale, then a chart of the totals").

  slides       slides_plan.py   move / swap / delete / duplicate / rename / theme / layout
  spreadsheet  sheet_plan.py    chart, a computed column, a total row, add / delete a row or column, set a value,
                                format
  dashboard    dash_plan.py     add a chart (bar, line, pie, kpi, table...), change a chart's type or series,
                                delete a chart, add a data row, rename
  whiteboard   board_plan.py    add a note / box with arrows, delete, rename, colour, title
  document     doc_plan.py      delete / rename / move a section, the title, a table of contents
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from engine.assistant.artifacts.plans.words import clauses

logger = logging.getLogger(__name__)

MAX_CLAUSES = 12
SEQUENTIAL = frozenset({"spreadsheet", "dashboard", "whiteboard", "document"})


@dataclass
class Step:
    ops: list[dict[str, Any]]
    done: str                       # English, for the turn note: "moved slide 4 after slide 1"
    sure: bool = True
    order: int = 0                  # the order of application in one call (a deck's ops)
    clause: str = ""                # the request it reads (set by plan)


@dataclass
class Plan:
    kind: str
    files: dict[str, str] = field(default_factory=dict)
    done: list[str] = field(default_factory=list)
    rest: list[str] = field(default_factory=list)
    candidate: dict[str, str] = field(default_factory=dict)
    guessed: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return bool(self.files) and not self.rest


Reader = Callable[[str, dict[str, str], dict[str, Any]], "Step | None"]


def _readers() -> dict[str, tuple[Reader, Callable[..., list[str]] | None]]:
    from engine.assistant.artifacts.plans import board_plan, dash_plan, doc_plan, sheet_plan, slides_plan
    return {"slides": (slides_plan.read, slides_plan.annotate), "spreadsheet": (sheet_plan.read, None),
            "dashboard": (dash_plan.read, None), "whiteboard": (board_plan.read, None),
            "document": (doc_plan.read, None)}


def _applied(kind: str, files: dict[str, str], steps: list[Step]) -> dict[str, str]:
    """The changed files of the steps applied in one call (edits.apply), {} when they change nothing."""
    from engine.assistant.artifacts import edits

    ops = [dict(item) for step in sorted(steps, key=lambda one: one.order) for item in step.ops]
    for number, item in enumerate(ops, 1):
        item["_n"] = number
    changed = {item["path"]: item["content"] for item in edits.apply(kind, files, ops)}
    return {path: text for path, text in changed.items() if text != files.get(path)}


def _read(read: Reader, kind: str, clause: str, state: dict[str, str], context: dict[str, Any]
          ) -> tuple[Step | None, dict[str, str]]:
    """(the clause's step or None, the files it changes on `state`)."""
    from engine.assistant.artifacts import edits

    try:
        step = read(clause, state, context)
        changed = _applied(kind, state, [step]) if step is not None and step.ops else {}
    except edits.Problem as problem:
        logger.debug("Plan step %r dropped: %s", clause[:60], problem)
        return None, {}
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as error:   # a slip never breaks the turn
        logger.warning("Plan step %r failed: %s", clause[:60], error)
        return None, {}
    if step is None:
        return None, {}
    step.clause = clause
    return (None, {}) if step.ops and not changed else (step, changed)


def plan(kind: str, message: str, files: dict[str, str], history: str = "") -> Plan:
    """The plan of the message on `files` (the version the user sees); an empty Plan for a kind without a parser."""
    found = Plan(kind)
    readers = _readers()
    if kind not in readers or not files or not str(message or "").strip():
        return found
    read, annotate = readers[kind]
    parts = clauses(message)[:MAX_CLAUSES]
    context: dict[str, Any] = {"history": history, "last": None}
    sequential = kind in SEQUENTIAL
    state = dict(files)
    sure: list[Step] = []
    guessed: list[Step] = []
    left: list[str] = []
    for clause in parts:
        step, changed = _read(read, kind, clause, state if sequential else files, context)
        if step is not None and step.sure and not step.ops:
            continue                                 # understood, nothing to change ("prendi la slide 4")
        if step is not None and step.sure:
            sure.append(step)
            state.update(changed if sequential else {})
            continue
        left.append(clause)
        if step is not None and step.ops:
            guessed.append(step)
    if sequential:
        found.files = {path: text for path, text in state.items() if text != files.get(path)}
        kept = sure if found.files else []
    else:
        found.files, kept = _together(kind, files, sure)
    found.done = [step.done for step in kept]
    found.rest = [clause for clause in parts if clause in left or clause in {s.clause for s in sure if s not in kept}]
    if guessed:
        found.candidate, found.guessed = _candidate(kind, files, state, kept, guessed, sequential)
    if annotate is not None and found.files and found.rest:
        found.rest = annotate(found.rest, files, found.files)
    return found


def _candidate(kind: str, files: dict[str, str], state: dict[str, str], kept: list[Step], guessed: list[Step],
               sequential: bool) -> tuple[dict[str, str], list[str]]:
    """The files with the guessed steps on top of the sure ones, and what the guesses do."""
    from engine.assistant.artifacts import edits

    if not sequential:
        changed, used = _together(kind, files, kept + guessed)
        done = [step.done for step in used if step not in kept]
        return (changed, done) if done else ({}, [])
    work, done = dict(state), []
    for step in guessed:
        try:
            work.update(_applied(kind, work, [step]))
            done.append(step.done)
        except edits.Problem:
            continue
    changed = {path: text for path, text in work.items() if text != files.get(path)}
    return (changed, done) if done else ({}, [])


def _together(kind: str, files: dict[str, str], steps: list[Step]) -> tuple[dict[str, str], list[Step]]:
    """(the changed files of the steps applied together, the steps kept): when they clash, the first ones that
    still apply."""
    from engine.assistant.artifacts import edits

    if not steps:
        return {}, []
    try:
        return _applied(kind, files, steps), list(steps)
    except edits.Problem as problem:
        logger.info("Plan steps not applied together (%s): one by one", problem)
    kept: list[Step] = []
    for step in steps:
        try:
            _applied(kind, files, kept + [step])
            kept.append(step)
        except edits.Problem:
            continue
    return (_applied(kind, files, kept) if kept else {}), kept


__all__ = ["Plan", "Step", "plan"]
