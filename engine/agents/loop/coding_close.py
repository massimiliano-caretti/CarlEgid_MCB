"""
The closing answer of a coding turn that used up its steps: an honest report built on the facts of the turn.

Live 2026-11-06 (chat 00000000, FACE_TAG): after 75 steps the user got "Ho raggiunto il limite di 75 passaggi senza
completare il compito." and an /investigate offer; asked "hai finito?" the next morning, the model answered "Codice
scritto: ✅ Completo" with 0 of 29 tests passing and the web and MCP parts half written.

    facts(loop)          the files changed, the last test run (its summary line and first error), the last failed call
    report_request(...)  the request of one side query (no tools): Done / Verified / Not done / Next step, in the
                         user's language, with the facts above as the only source
    fallback(...)        the plain step-limit notice with the facts, when the model does not answer

Only facts the loop recorded are named: nothing is inferred.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

MAX_FILES = 25
LINE_CHARS = 220
SUMMARY_LINE = re.compile(r"^(?:Tests \([^)]*\):.*|.*\b\d+ (?:passed|failed)\b.*)$", re.MULTILINE)
ERROR_LINE = re.compile(r"^.*(?:Error|Exception)\b.*$", re.MULTILINE)

REPORT_REQUEST = (
    "No more tools: the steps of this turn are used up and the task is NOT finished. Write the final report to the "
    "user now, in the user's language, short, with these four parts: 1) Done: what was written (the files below); "
    "2) Verified: exactly the test result below - never 'complete', 'working' or a check mark when tests fail or did "
    "not run; 3) Not done: the parts of the request still missing or not working; 4) Next step: the one concrete "
    "action that unblocks the work (the blocking error first, e.g. a library to install). Use only these facts and "
    "the tool results above; invent nothing; do not mention steps or limits.\nFacts of the turn:\n{facts}")


def _short(text: str) -> str:
    line = " ".join((text or "").split())
    return line if len(line) <= LINE_CHARS else line[:LINE_CHARS - 3] + "..."


def _display(path: Any, root: Path | None) -> str:
    try:
        return str(Path(path).resolve().relative_to(Path(root).resolve())) if root else str(path)
    except (ValueError, OSError):
        return str(path)


def facts(loop: Any) -> list[str]:
    """One line per fact of the turn (empty when nothing was recorded)."""
    lines: list[str] = []
    root = getattr(getattr(loop, "_ctx", None), "code_root", None)
    files = [_display(p, root) for p in list(getattr(loop, "modified_files", []) or [])]
    if files:
        shown = ", ".join(files[:MAX_FILES]) + (f" (+{len(files) - MAX_FILES} more)" if len(files) > MAX_FILES else "")
        lines.append(f"- Files changed in this turn: {shown}")
    log = list(getattr(loop, "tool_log", []) or [])
    outputs = list(getattr(loop, "tool_outputs", []) or [])
    test_runs = [i for i, (name, _) in enumerate(log) if name == "run_tests"]
    if test_runs:
        index = test_runs[-1]
        output = outputs[index] if index < len(outputs) else ""
        summary = SUMMARY_LINE.search(output or "")
        error = ERROR_LINE.search(output or "")
        edits_after = sum(1 for name, ok in log[index + 1:] if ok and name in EDIT_NAMES)
        state = "passed" if log[index][1] else "FAILED"
        lines.append(f"- Last test run: {state}" + (f" - {_short(summary.group(0))}" if summary else "")
                     + (f"; first error: {_short(error.group(0))}" if error and not log[index][1] else "")
                     + (f"; {edits_after} edits made after it, not tested" if edits_after else ""))
    else:
        lines.append("- Tests: never run in this turn")
    failed = [(i, name) for i, (name, ok) in enumerate(log) if not ok]
    if failed:
        index, name = failed[-1]
        output = outputs[index] if index < len(outputs) else ""
        first = next((line for line in (output or "").splitlines() if line.strip()), "")
        if PLAN_REFUSED in (output or ""):            # live 2026-11-17: its "write the plan" made the next turn plan
            lines.append(f"- Last failed call: {name}: refused because the chat was in Plan mode in that turn")
        else:
            lines.append(f"- Last failed call: {name}: {_short(first)}")
    procedure = getattr(loop, "procedure", None)
    missing = sorted({m for found in (getattr(procedure, "missing", {}) or {}).values() for m in found})
    if missing:
        lines.append(f"- Libraries imported but NOT INSTALLED: {', '.join(missing)}")
    return lines


PLAN_REFUSED = "is not available in PLAN MODE"      # engine/agents/modes/plan_mode.py PLAN_MODE_REFUSAL
EDIT_NAMES = frozenset({"write_file", "edit_file", "multi_edit", "apply_patch", "replace_symbol", "refactor"})


def report_request(loop: Any) -> str:
    return REPORT_REQUEST.format(facts="\n".join(facts(loop)) or "- nothing recorded")


def fallback(notice: str, loop: Any) -> str:
    lines = facts(loop)
    return notice + ("\n\n" + "\n".join(lines) if lines else "")


__all__ = ["facts", "fallback", "report_request"]
