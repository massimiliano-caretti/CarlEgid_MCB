"""
The lean coding mode (agent.coding_lean_mode: off | auto = models of size class small, <= 14B | on; the request's
coding_lean_mode field for one turn: the bench's lean arm). Plan 2026-12-13 G2.1, docs/documenti_di_piano/PLAN_CODING_BEAT_OPENHANDS.md.

A small model loses tasks to the harness around it (bench 2026-12-12: the same 9B, 1/4 in CarlEgid against 3/4 in
OpenHands; a November A/B: a minimal loop 4/4 at 179 s against the full harness 2/4 at 421 s). The lean mode keeps
CarlEgid's deterministic guards and drops what the model has to read and choose among:

  prompt   engine/agents/prompts/lean_coding.py: a short static method (about 410 tokens against about 1,650 of the
           full small-model prompt, Qwen3 tokenizer) with the user's own rules; the dynamic part last
  tools    terminal / editor / finish (engine/tools/dialects/lean.py, about 610 tokens of schemas against about
           3,130 of the small-model base): the chat's persistent shell (shell_session) and CarlEgid's own file tools
           (read_file, write_file, edit_file, undo_changes, list_directory) under one editor; every call runs as the
           CarlEgid tool through the loop's one path
  turn     the lean harness profile's turn (no model call before step 1, no assists, no debugging-protocol notes, no
           recitation, no compaction call) WITHOUT its verification cap: the turn's verification level stays (the
           baseline and impact tests), and nothing runs before step 1 (no failing-test pre-fetch, no localization)
  watch    LeanWatch (engine/agents/loop/lean_watch.py): the impasse rule's identical failures and a command giving
           the same result again with nothing changed in between (a note first, then the turn ends with a plain "I
           stopped" text, never a claim); a model that only talks gets one nudge (prepare_calls)

Never changed: the turn's snapshot and undo card, protected paths and the request's protections, the write-time
syntax refusal, the sandbox and the deletion guard (reversible project deletes), the verification hooks, the final
gate (always on in this mode), the claim check (0 false "done"). Only the main agent's coding turn on a project, with
tools, outside plan mode, fast mode, a custom agent, fixed tools and a network user.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.core.service_views import ToolCatalogue, ToolTurn

logger = logging.getLogger(__name__)

SETTING = "coding_lean_mode"
TOOLS = ("shell_session", "run_shell", "read_file", "write_file", "edit_file", "undo_changes", "list_directory")
ADDED = ("shell_session", "undo_changes", "list_directory")       # brought in when the turn's tools allow their kind
CALLABLE = ("run_tests",)                                         # named by CarlEgid's notes: callable, not offered
MONOLOGUE_REPLIES = 2              # replies in a row without a tool call that did not end the turn: a nudge
ANCHOR_LINES = 6                   # insert: lines tried around insert_line to make the anchor unique
MONOLOGUE_NOTE = ("[Act, do not only describe: use terminal or editor for what is still open, or call finish with "
                  "your final answer.]")


# --------------------------------------------------------------------------- #
# The decision
# --------------------------------------------------------------------------- #

def wanted(agent, model, requested: str | None = None) -> bool:
    """The setting (or the request's value) for this model: off | auto (size class small) | on. Never raises."""
    from engine.llm.catalogue.model_profile import OFF, on_for_size
    source = SimpleNamespace(**{SETTING: requested}) if requested is not None else agent
    try:
        return on_for_size(source, SETTING, model, default=OFF)
    except Exception:
        return False


def applies(turn, request, agent) -> bool:
    """The lean mode for this turn: the main agent's coding turn on a project (module docstring)."""
    if not (turn.coding_task and turn.project_root is not None and turn.model.has_tools):
        return False
    if turn.plan_turn or turn.agent_def is not None or turn.cpu_lane or request.fixed_tools is not None \
            or request.restricted or getattr(request, "fast_mode", False):
        return False
    return wanted(agent, turn.model, getattr(request, SETTING, None))


def turn_tools(services: ToolCatalogue, turn) -> list:
    """The turn's tools for the lean interface (restrict-only; the shell, undo and listing join where the turn may
    already run commands, edit or read: never on a custom assistant's narrowed set)."""
    tools = [tool for tool in turn.tools if tool.name in TOOLS]
    names = {tool.name for tool in tools}
    kinds = {"shell_session": "run_shell" in names, "undo_changes": bool(names & {"edit_file", "write_file"}),
             "list_directory": "read_file" in names}
    wanted_names = [name for name in ADDED if name not in names and kinds[name] and not turn.narrowed]
    if wanted_names:
        tools += services.tools.select(wanted_names, computer_access=turn.tool_context.computer_access)
    return sorted(tools, key=lambda tool: TOOLS.index(tool.name))      # terminal, editor, finish: one fixed order


def keep_callable(services: ToolTurn, turn) -> None:
    """run_tests, which CarlEgid's own notes (verification, final checks) may name: callable, never offered, where the
    turn may run commands (the project's toolbox and the user's deny rules still decide)."""
    from engine.security.permissions.rule_sources import without_denied_tools
    if not {"shell_session", "run_shell"} & set(turn.loop._tools) or "run_tests" in turn.loop._tools:
        return
    pool = services.tools.select(list(CALLABLE), computer_access=turn.tool_context.computer_access)
    if turn.project_policy is not None and turn.project_policy.filters_tools:
        pool = turn.project_policy.filter(pool)
    for tool in without_denied_tools(services, turn.tool_context, pool):
        turn.loop._hidden_tools[tool.name] = tool


# --------------------------------------------------------------------------- #
# The calls of a step, before the dialect translates them
# --------------------------------------------------------------------------- #

def prepare_calls(loop, turn) -> None:
    """finish -> the final answer; insert -> a str_replace anchored on its lines; view of a folder -> its listing; a
    reply that only talks counted (the monologue nudge). In place, before any reader of the calls."""
    if not getattr(loop._config, "lean_mode", False):
        return
    kept = []
    for call in turn.tool_calls:
        arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
        if call.get("name") == "finish":
            message = str(arguments.get("message") or arguments.get("text") or "").strip()
            if message and message not in (turn.content or ""):
                turn.content = f"{turn.content.rstrip()}\n\n{message}".strip() if turn.content else message
            continue
        if call.get("name") == "editor":
            _editor_call(loop, call, arguments)
        kept.append(call)
    finished = len(kept) < len(turn.tool_calls)
    if finished and kept:                          # finish beside other calls: they run, the answer comes after them
        logger.info("Lean mode: finish called with %d other calls: they run first", len(kept))
    turn.tool_calls = kept
    _count_monologue(loop, turn, finished)


def _count_monologue(loop, turn, finished: bool) -> None:
    watch = getattr(loop, "lean_watch", None)
    if watch is None or turn.call_failed:
        return
    if turn.tool_calls or finished:
        watch.talking = 0
        return
    watch.talking += 1
    if watch.talking == MONOLOGUE_REPLIES and not watch.monologue_noted:
        watch.monologue_noted = True
        loop.add_note(MONOLOGUE_NOTE)
        loop._trace.event("lean_monologue", "replies without a tool call: nudge", problem=False)


def _editor_call(loop, call: dict, arguments: dict) -> None:
    from engine.tools.dialects.lean import INSERT, VIEW, command_of
    command = command_of(arguments)
    path = _resolved(loop, arguments.get("path"))
    if command == VIEW and path is not None and path.is_dir():
        call["name"], call["arguments"] = "list_directory", {"path": str(arguments.get("path") or ".")}
    elif command == INSERT and path is not None and path.is_file():
        anchored = insert_as_replace(path, arguments)
        if anchored is not None:
            call["arguments"] = {**arguments, **anchored}


def _resolved(loop, raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        from engine.coding.workspace.paths import resolve_code_path
        return resolve_code_path(raw, loop._ctx)
    except Exception:
        return None


def insert_as_replace(path, arguments: dict) -> dict | None:
    """insert(new_str after insert_line) as a str_replace whose old_str is the nearest unique run of lines around the
    point (edit_file then applies it with every guard). None: no such line, or no unique anchor (edit_file says why)."""
    from engine.tools.dialects.translate import whole
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    line, new = whole(arguments.get("insert_line")), str(arguments.get("new_str") or "")
    lines = text.splitlines(keepends=True)
    if line is None or not 0 <= line <= len(lines) or not lines:
        return None
    added = new if new.endswith("\n") else new + "\n"
    for size in range(1, min(ANCHOR_LINES, len(lines)) + 1):
        if line > 0:
            before = "".join(lines[max(0, line - size):line])
            if text.count(before) == 1:
                joined = before if before.endswith("\n") else before + "\n"
                return {"command": "str_replace", "old_str": before, "new_str": joined + added.rstrip("\n")
                        + ("\n" if before.endswith("\n") else "")}
        else:
            after = "".join(lines[:size])
            if text.count(after) == 1:
                return {"command": "str_replace", "old_str": after, "new_str": added + after}
    return None
