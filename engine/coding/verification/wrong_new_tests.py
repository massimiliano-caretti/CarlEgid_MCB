"""
A turn that only writes tests for the code as it is, stopped by its time with some of them still red: the red ones are
taken out, and the closing text names each of them.

The request says that the tests must pass on the current code and that the code must not change, so a new test that
fails states something false about the code: one of them makes the whole suite useless to the person (a red run on a
correct project). The advice to the model is already "change the value, or drop the case"
(findings.PINS_CURRENT_ADVICE); this drops the cases it had no time for.

    settle(loop)                 the lines for the closing text ([] = nothing was done)
    without_tests(path, text, names)   the text without these test cases (None = one of them not found exactly)

Never done when (settle): the request asks for anything else (session.tests_pin_current, test_evidence.only_tests_asked),
a source file changed in the turn, a red test was there before the turn, the runner gives no test names, more tests
would go than stay (the suite is wrong as a whole: the person must see it), or the suite is not green afterwards (the
file is put back as it was). No model call: two short runs of the files the turn wrote.
"""

from __future__ import annotations

import ast
import asyncio
import logging
import re
from pathlib import Path
from typing import Any

from engine.core.atomic_write import encode_text, read_text_file
from engine.core.i18n import localized, mark, msg

logger = logging.getLogger(__name__)

FRAMEWORKS = frozenset({"pytest", "node"})
MAX_NAMED = 12                    # tests named one by one in the closing text
REASON_CHARS = 160

REMOVED = mark("{count} of the {total} new tests did not match what the current code does and there was no time left to "
               "correct them: they were removed, so that the suite passes. Not covered by a test, then:")


# --------------------------------------------------------------------------- #
# The text of a test file without some of its cases
# --------------------------------------------------------------------------- #

def _cut(text: str, spans: list[tuple[int, int]]) -> str:
    """`text` without these line ranges (1-based, inclusive) and without the blank lines that separated them."""
    lines = re.findall(r"[^\n]*\n|[^\n]+", text)             # the lines ast counts: a form feed ends none
    for first, last in sorted(spans, reverse=True):
        while last < len(lines) and not lines[last].strip():
            last += 1
        if last >= len(lines):                               # the last case of the file: the blank lines above it go
            while first > 1 and not lines[first - 2].strip():
                first -= 1
        del lines[first - 1:last]
    return "".join(lines)


def _python_spans(text: str, names: set[str]) -> list[tuple[int, int]] | None:
    """Line ranges of the cases `test_x` / `TestClass::test_x`; a class left without tests goes whole."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    spans: list[tuple[int, int]] = []
    found: set[str] = set()

    def span(node: Any) -> tuple[int, int]:
        return min([node.lineno, *(d.lineno for d in node.decorator_list)]), node.end_lineno

    def visit(body: list[ast.stmt], prefix: str) -> None:
        for node in body:
            if isinstance(node, functions) and prefix + node.name in names:
                found.add(prefix + node.name)
                spans.append(span(node))
            elif isinstance(node, ast.ClassDef):
                inner = prefix + node.name + "::"
                tests = {inner + child.name for child in node.body
                         if isinstance(child, functions) and child.name.startswith("test")}
                if tests and tests <= names and not any(isinstance(child, ast.ClassDef) for child in node.body):
                    found.update(tests)
                    spans.append(span(node))
                else:
                    visit(node.body, inner)

    visit(tree.body, "")
    return spans if found == names else None


JS_CASE = re.compile(r"""^[ \t]*(?:await\s+)?(?:it|test)\s*\(\s*(['"`])((?:\\.|(?!\1).)*?)\1\s*,""", re.MULTILINE)
JS_SUITE = re.compile(r"""^[ \t]*(?:describe|suite)\s*\(\s*(['"`])((?:\\.|(?!\1).)*?)\1\s*,""", re.MULTILINE)


def _js_calls(text: str, blank: str, pattern: re.Pattern) -> list[tuple[int, int, str]]:
    """(start, end, title) of every whole call: from its line to the closing bracket and the `;`."""
    calls = []
    for match in pattern.finditer(text):
        start = match.start() + len(match.group(0)) - len(match.group(0).lstrip())
        if blank[start:start + 1].strip() == "":             # inside a comment or a string
            continue
        depth, at = 0, blank.index("(", start)
        while at < len(blank):
            depth += {"(": 1, ")": -1}.get(blank[at], 0)
            at += 1
            if not depth:
                break
        if depth:
            continue
        if blank[at:at + 1] == ";":
            at += 1
        calls.append((start, at, re.sub(r"\\(.)", r"\1", match.group(2))))
    return calls


def _js_spans(text: str, names: set[str]) -> list[tuple[int, int]] | None:
    """Line ranges of the cases `title` / `suite > title`. A title found twice is not exact: None."""
    from engine.coding.assist.test_evidence.js_api import blank_js

    blank = blank_js(text)
    suites = _js_calls(text, blank, JS_SUITE)
    spans: dict[str, tuple[int, int]] = {}
    for start, end, title in _js_calls(text, blank, JS_CASE):
        path = " > ".join([name for first, last, name in suites if first < start and end <= last] + [title])
        if path not in names:
            continue
        first, last = text.count("\n", 0, start) + 1, text.count("\n", 0, end) + 1
        line_end = text.find("\n", end)
        rest = blank[end:line_end if line_end >= 0 else len(blank)]
        if path in spans or rest.strip():                    # the same title twice, or more code on its last line
            return None
        spans[path] = (first, last)
    return list(spans.values()) if set(spans) == names else None


def without_tests(path: str, text: str, names: set[str]) -> str | None:
    """`text` without the cases `names` (ids without the file and without parameters); None when not exact."""
    if not names:
        return text
    spans = _python_spans(text, names) if path.endswith(".py") else _js_spans(text, names)
    return _cut(text, spans) if spans is not None else None


# --------------------------------------------------------------------------- #
# The turn
# --------------------------------------------------------------------------- #

def _case_of(test_id: str) -> tuple[str, str]:
    """(file, case) of an id: the parameters of a pytest case are left out (`test_x[1-2]` -> `test_x`)."""
    file, _, case = test_id.partition("::")
    return file, re.sub(r"\[.*\]$", "", case, flags=re.DOTALL) if file.endswith(".py") else case


def _reason(text: str) -> str:
    lines = [" ".join(line.split()) for line in (text or "").splitlines()]
    line = next((line for line in lines if re.search(r"\w*(?:Error|Exception|error:|assert)\b", line)), "")
    return line if len(line) <= REASON_CHARS else line[:REASON_CHARS - 3] + "..."


def _by_file(ids: list[str]) -> dict[str, set[str]]:
    grouped: dict[str, set[str]] = {}
    for test_id in ids:
        file, case = _case_of(test_id)
        grouped.setdefault(file, set()).add(case)
    return grouped


def _all_new(session: Any, changes: Any, framework: str, red: list[str]) -> bool:
    """Every red test was written in this turn: in a new file, or (pytest) a case the file did not have."""
    cases = {_case_of(test_id) for test_id in red}
    if all(changes.tests.get(file, "") is None for file, _ in cases):
        return True
    new = {_case_of(test_id) for test_id in session._new_test_ids(changes)} if framework == "pytest" else set()
    return all(changes.tests.get(case[0], "") is None or case in new for case in cases)


async def _outcome(session: Any, files: list[str], framework: str) -> Any | None:
    """The outcome of a run of these files that ended and named its tests. node's names say no file: one run each."""
    whole = None
    for group in ([file] for file in files) if framework == "node" else (files,):
        ran = await session._run("final", "final", files=list(group))
        if ran is None or ran[0].timed_out or not ran[1].statuses:
            return None
        outcome = ran[1]
        if framework == "node":
            for held in (outcome.statuses, outcome.failures):
                for test_id in [i for i in held if not i.startswith(f"{group[0]}::")]:
                    held[f"{group[0]}::{test_id}"] = held.pop(test_id)
        if whole is None:
            whole = outcome
        else:
            whole.statuses.update(outcome.statuses)
            whole.failures.update(outcome.failures)
    return whole


async def _drop(session: Any) -> tuple[dict[str, str], int]:
    """({removed test: why it failed}, new tests before); ({}, 0) when nothing was changed."""
    nothing: tuple[dict[str, str], int] = ({}, 0)
    changes = session.turn_changes()
    framework = await session.framework()
    if changes.sources or not changes.tests or framework is None or framework.name not in FRAMEWORKS:
        return nothing
    files = sorted(changes.tests)
    before = await _outcome(session, files, framework.name)
    if before is None:
        return nothing
    red = [i for i, status in before.statuses.items() if status in ("failed", "error")]
    if not red or not _all_new(session, changes, framework.name, red):
        return nothing                                       # green, or a test of the project fails too
    wrong, cases = _by_file(red), _by_file(list(before.statuses))
    total = sum(len(names) for names in cases.values())
    count = sum(len(names) for names in wrong.values())
    if not set(wrong) <= set(files) or count > total - count:
        return nothing
    stored, cut = {}, {}
    for file in wrong:
        text, form, stored[file] = await asyncio.to_thread(read_text_file, session.root / file)
        if (shorter := without_tests(file, text, wrong[file])) is None:
            return nothing
        cut[file] = encode_text(shorter, form)               # the encoding and the line endings of the file
    kept = False
    try:
        await _write(session, cut)
        after = await _outcome(session, files, framework.name)
        kept = after is not None and not after.ids("failed") and not after.ids("error") and bool(after.ids("passed"))
    finally:
        if not kept:
            await _write(session, stored)
    if not kept:
        return nothing
    reasons: dict[str, str] = {}
    for test_id in red:
        file, case = _case_of(test_id)
        reasons.setdefault(f"{file}::{case}", _reason(before.failures.get(test_id, "")))
    return reasons, total


async def _write(session: Any, contents: dict[str, bytes]) -> None:
    for file, content in contents.items():
        path: Path = session.root / file
        path.write_bytes(content)                            # not in a thread: a cancelled turn must not leave half
        session.note_edit(path)


async def settle(loop: Any) -> list[str]:
    """The lines of the closing text about the tests taken out; [] when the turn is not one of these."""
    session = getattr(loop, "verification", None)
    if session is None or getattr(session, "tests_pin_current", False) is not True:
        return []
    try:
        removed, total = await _drop(session)
    except Exception as exc:                                 # a help: the tests stay as the model left them
        logger.warning("Red new tests not taken out: %s: %s", type(exc).__name__, exc)
        return []
    if not removed:
        return []
    config, context = getattr(loop, "_config", None), getattr(loop, "_ctx", None)
    text = msg(REMOVED, count=len(removed), total=total)
    said = localized(text, getattr(context, "language", "") or "") if getattr(config, "stream_to_user", False) else str(text)
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("wrong_new_tests", f"{len(removed)} of {total} removed", problem=False)
    lines = [said] + [f"- `{name}`" + (f": {why}" if why else "") for name, why in list(removed.items())[:MAX_NAMED]]
    if len(removed) > MAX_NAMED:
        lines.append(f"- ... (+{len(removed) - MAX_NAMED})")
    return lines


__all__ = ["settle", "without_tests"]
