"""
The deterministic final gate of a coding turn (agent.coding_final_gate; auto = models of size class small, <= 14B:
plan 2026-12-13 G1.5; always in a lean-mode turn, agent.coding_lean_mode). It replaces the model chain at the end of a small model's turn (the self-review note, the
independent reviewer, the requirements and ripple judges, a fix round for ripple items that are not required:
small_turn.py): every check reads the record of the turn and the files, none calls a model.

When the model wants to finish, after the test verification (which already blocks a test that passed at the
baseline and now fails), it blocks on:

  command       the last project command after the last edit (run_python, run_shell, shell_session, python_session)
                failed with an error (bench 2026-12-12, task 10: a script failing with exit 1 was ignored)
  request       the request's deterministic checks (request_checks.py, G2.2): a rename ("rename X to Y", "rinomina X
                in Y", "X diventa Y") left the old name in the project (history, vendored and protected files
                excluded); a move left the old path or did not create the new one; a file to delete is still there;
                a path the request says not to change was changed (by a command: the write tools already refuse it);
                the failing test the request names still fails, or has not run since the last edit
  no change     the request asks for a change and no file of the project changed (no_change.py: the edit tools
                and the commands' snapshot): one note, then reported as still open (bench / PC-7 2026-12-12: "Done"
                with an empty diff)

And it only states, for the model's report and the person (advice; it never costs a round on its own):

  scope         changed files outside the request (scope_check.py), with the request's words counted as named files:
                "README" named without its extension is in scope (bench task 07: the unrelated-hunks note made the
                model revert the README the request asked for). Never "restore them": told so, the model took the
                requested tests out again in 5 of 7 recorded rounds (audit 2026-12-25). A path the request protects
                stays blocking (request, above)

At most agent.coding_final_gate_rounds notes per turn; nothing is ever reverted for the model: each note asks to fix
it or to say in the final answer why it is intended. What is still open after the rounds is reported (report_lines,
in the claim check's extra lines), never dropped.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from engine.coding.verification import request_checks
from engine.coding.verification.request_checks import is_path as _is_path, rename_pairs  # noqa: F401 (public path)

logger = logging.getLogger(__name__)

COMMAND_TOOLS = frozenset({"run_python", "run_shell", "shell_session", "python_session"})
EXIT_CODE = re.compile(r"^Exit code: (-?\d+)", re.M)
ERROR_SIGN = re.compile(r"Traceback \(most recent call last\)|^\s*(?:[\w.]*(?:Error|Exception)\b|FAILED\b|npm ERR!|"
                        r"error(?:\[E\d+\])?:|error TS\d+)", re.M)
DEFAULT_ROUNDS = 2
WORD = re.compile(r"[A-Za-z_][\w-]{2,}")

FINAL_NOTE = ("[Final checks before your answer]\n{lines}\nFix each of them, or say in one line of your final answer "
              "why it is intended. Nothing is reverted for you.")
ADVICE_NOTE = "\nFor information, nothing to undo (a change the request needs stays): {lines}"


def active(loop: Any) -> bool:
    """The main coding agent's turn on a project, with the gate on for its model (never raises)."""
    try:
        config, context = loop._config, loop._ctx
        if not getattr(config, "coding", False) or getattr(context, "project_root", None) is None:
            return False
        if getattr(context, "plan_mode", False) or getattr(context, "restricted", False) \
                or getattr(context, "delegation_depth", 0):
            return False
        from engine.llm.catalogue.model_profile import on_for_size
        agent = getattr(getattr(loop._services, "settings", None), "agent", None)
        if getattr(config, "lean_mode", False):      # agent.coding_lean_mode: the gate is part of the mode
            return True
        return on_for_size(agent, "coding_final_gate", getattr(config, "model", None))
    except Exception:
        return False


def _rounds(loop: Any) -> int:
    agent = getattr(getattr(loop._services, "settings", None), "agent", None)
    try:
        return max(0, int(getattr(agent, "coding_final_gate_rounds", DEFAULT_ROUNDS)))
    except (TypeError, ValueError):
        return DEFAULT_ROUNDS


async def end_gate(loop: Any) -> bool:
    """When the model wants to finish: True = a note was added and the model goes on (at most the rounds)."""
    if not active(loop):
        return False
    import asyncio
    if not getattr(loop, "modified_files", None):     # a change asked and nothing changed: once, then reported
        return await _no_change_gate(loop)
    try:
        lines, advice = await asyncio.to_thread(review, loop)
    except Exception as exc:                          # a help: never breaks the turn
        logger.warning("Final gate failed: %s", exc, exc_info=True)
        return False
    loop.final_gate_open, loop.final_gate_advice = lines, advice
    if not lines:
        return False
    used = int(getattr(loop, "_final_gate_rounds", 0) or 0)
    trace = getattr(loop, "_trace", None)
    if used >= _rounds(loop):
        if trace is not None:
            trace.event("final_gate_open", "; ".join(lines)[:300], problem=True)
        return False
    loop._final_gate_rounds = used + 1
    if trace is not None:
        trace.event("final_gate", "; ".join(lines)[:300], problem=False)
    loop.add_note(FINAL_NOTE.format(lines="\n".join(f"- {line}" for line in lines))
                  + (ADVICE_NOTE.format(lines="; ".join(advice)) if advice else ""))
    return True


async def _no_change_gate(loop: Any) -> bool:
    """The request asks for a change and no file changed (no_change.py): one note, then "still open" in the report."""
    import asyncio
    from engine.coding.verification import no_change
    try:
        line = await asyncio.to_thread(no_change.finding, loop)
    except Exception as exc:                          # a help: never breaks the turn
        logger.warning("No-change check failed: %s", exc)
        return False
    loop.final_gate_open = [line] if line else []
    if not line or _rounds(loop) < 1 or not no_change.first_time(loop):
        return False                                  # coding_final_gate_rounds 0: reported only, as the other findings
    trace = getattr(loop, "_trace", None)
    if trace is not None:
        trace.event("final_gate", line[:300], problem=False)
    loop.add_note(FINAL_NOTE.format(lines=f"- {line}"))
    return True


def report_lines(loop: Any) -> list[str]:
    """What the gate still found at the end of the turn, then its advice (for the final report; [] when nothing)."""
    return [f"Still open at the end of the turn: {line}" for line in getattr(loop, "final_gate_open", None) or []] \
        + [f"For information: {line}" for line in getattr(loop, "final_gate_advice", None) or []]


def review(loop: Any) -> tuple[list[str], list[str]]:
    """(what blocks the end, what is only stated), one line each (blocking file reads: run off the event loop)."""
    root = Path(loop._ctx.project_root)
    request = request_checks.request_of(loop)
    changes = turn_changes(loop)
    lines = command_failure(loop) + request_checks.finding_lines(request_checks.for_loop(loop, changes))
    return lines, out_of_scope(loop, root, changes, request, rename_pairs(request))


# --------------------------------------------------------------------------- #
# The checks
# --------------------------------------------------------------------------- #

def command_failure(loop: Any) -> list[str]:
    """The last project command after the last edit, when it failed with an error ([] otherwise)."""
    log = list(getattr(loop, "tool_log", None) or [])
    outputs = list(getattr(loop, "tool_outputs", None) or [])
    edits = [i for i in getattr(loop, "edit_log_indexes", None) or () if i < len(log)]
    start = max(edits) + 1 if edits else 0
    runs = [i for i in range(start, len(log)) if log[i][0] in COMMAND_TOOLS]
    if not runs:
        return []
    index = runs[-1]
    output = str(outputs[index]) if index < len(outputs) else ""
    code = EXIT_CODE.search(output)
    if code is None or int(code.group(1)) == 0 or not ERROR_SIGN.search(output):
        return []
    error = next((line.strip() for line in reversed(output.splitlines()) if ERROR_SIGN.search(line)), "")
    return [f"the last command after your last edit ({log[index][0]}) failed with exit code {code.group(1)}"
            + (f": {error[:160]}" if error else "")]


def leftover_names(root: Path, renames: list[tuple[str, str]], protected: tuple = ()) -> list[str]:
    """The old names a done rename left: an old path still there, an old identifier still used (lines that name the
    new one too, "Customer = Client" or "renamed Customer to Client", are not counted; request_checks.py)."""
    checks = request_checks.checks_of_pairs(renames)
    return request_checks.finding_lines(request_checks.run_checks(root, checks, protected=protected)) if checks else []


def protected_touched(root: Path, changes, protected: tuple) -> list[str]:
    """Changed files (by the write tools) the request says not to change."""
    if not protected or not changes:
        return []
    changed = [rel for rel, _original in _changed(root, changes)]
    checks = [request_checks.RequestCheck(request_checks.UNTOUCHED, glob) for glob in protected]
    return request_checks.finding_lines(request_checks.run_checks(root, checks, changed=changed))


def out_of_scope(loop: Any, root: Path, changes, request: str, renames: list[tuple[str, str]]) -> list[str]:
    """Changed files that look outside the request, stated and never asked back (nothing is reverted for the model)."""
    changed = _changed(root, changes)
    if not changed:
        return []
    from engine.agents.modes.requirements import files_in
    from engine.coding.assist.scope_check import unrelated_changes
    named = files_in(request)
    requirements = getattr(loop, "requirements", None)
    named += list(getattr(requirements, "request_files", None) or [])
    words = {word.lower() for word in WORD.findall(request)}
    olds = [old for old, _new in renames if not _is_path(old)]
    for rel, original in changed:
        if _named_by(rel, words) or any(old in (original or "") for old in olds):
            named.append(rel)                        # "README" named, or a file the rename had to touch
    found = unrelated_changes(root, changes, list(dict.fromkeys(named)), _localized(loop), request)
    if not found:
        return []
    return ["these files changed although the request does not seem to name them: " + ", ".join(f.path for f in found)]


def _named_by(rel: str, words: set[str]) -> bool:
    """The request's words name the file: its name with or without the extension, or a folder of its path with an
    identifier's name ("route_planner must keep the same ETAs"); a plain word ("core", "report") names no folder."""
    path = Path(rel)
    return (path.stem.lower() in words or path.name.lower() in words
            or any(part.lower() in words and re.search(r"[_-]", part.strip("_-")) for part in path.parts[:-1]))


# --------------------------------------------------------------------------- #
# Reading the turn and the project
# --------------------------------------------------------------------------- #

def turn_changes(loop: Any) -> list:
    checkpoints = getattr(loop._services, "checkpoints", None)
    if checkpoints is None:
        return []
    try:
        return list(checkpoints.turn_changes(loop._ctx.conversation_id) or [])
    except Exception as exc:
        logger.debug("Turn changes not read: %s", exc)
        return []


def _changed(root: Path, changes) -> list[tuple[str, str | None]]:
    """(project-relative path, original text) of the files really changed (put back as they were: left out)."""
    from engine.coding.assist.self_review import read_current
    result = []
    for path, original in changes or ():
        current = read_current(Path(path))
        if current is None or current == (original or ""):
            continue
        try:
            rel = Path(path).resolve().relative_to(root.resolve()).as_posix()
        except (OSError, ValueError):
            continue
        result.append((rel, original))
    return result


def _localized(loop: Any) -> list[str]:
    localization = getattr(loop, "localization", None)
    if localization is None:
        return []
    files = [c.path for c in getattr(localization, "files", None) or []]
    files += list(getattr(localization, "tests", None) or [])
    files += [r.path for r in getattr(localization, "ranges", None) or []]
    return [f for f in dict.fromkeys(files) if f]
