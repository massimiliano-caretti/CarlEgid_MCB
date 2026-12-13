"""
The lean coding mode's tool interface (agent.coding_lean_mode, engine/agents/loop/lean_mode.py; plan 2026-12-13 G2.1):
three tools for a small model, laid over CarlEgid's own tools like every dialect (docs/TOOL_DIALECTS.md), so each call
still runs through the loop's one path (permissions, path rules, request protections, snapshots, the write-time
syntax refusal, the sandbox, the deletion guard, the verification hooks, the audit).

  terminal{command, timeout?}            the chat's PERSISTENT shell (shell_session run: cd / export / a venv
                                         persist); run_shell when only it is offered
  editor{command, path, ...}             view (read_file with numbered lines; a folder: list_directory), create
                                         (write_file), str_replace (edit_file), insert (edit_file: lean_mode.py turns
                                         it into a str_replace anchored on the lines around insert_line), undo
                                         (undo_changes: the turn's file changes back to before the task)
  finish{message}                        the final answer: lean_mode.py takes it out of the calls before anything reads
                                         them, so the answer goes through the turn's end checks as any final text

CarlEgid's own result texts are kept (the exit code and folder of a command, the numbered lines of a read, the excerpt
around an edit, the refusals of the guards): only read_file's "continue with start_line" note is said in the editor's
words. Not offered as a choosable tool_dialect: the lean mode selects it (dialect_hooks.view).
"""

from __future__ import annotations

import re

from engine.tools.dialects.base import Dialect, StandardTool
from engine.tools.dialects.translate import obj, pruned, string, whole
from engine.tools.framework.definition import ToolDefinition

VIEW, CREATE, REPLACE, INSERT, UNDO = "view", "create", "str_replace", "insert", "undo"
COMMANDS = (VIEW, CREATE, REPLACE, INSERT, UNDO)
WHOLE_FILE_LINES = 2000                       # view_range [a, -1]: read_file's own maximum
CONTINUE = re.compile(r"^\[Continue with start_line=(\d+)\]$", re.M)

# --------------------------------------------------------------------------- #
# terminal
# --------------------------------------------------------------------------- #

TERMINAL = ToolDefinition(
    name="terminal",
    description=("Runs a bash command in a persistent shell that starts in the project (cd, exported variables and "
                 "activated environments persist between calls). Long outputs show their head and tail, the full "
                 "text saved in a log you can view. Chain related commands with && in one call."),
    input_schema=obj({"command": string("The bash command to run"),
                      "timeout": {"type": "integer", "description": "Seconds before the command is stopped "
                                                                    "(default 300)"}}, ["command"]))


def _terminal_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    timeout = whole(arguments.get("timeout"), 5, 3600)
    if "shell_session" in offered or "run_shell" not in offered:
        return "shell_session", pruned({"action": "run", "command": arguments.get("command"), "timeout": timeout})
    return "run_shell", pruned({"command": arguments.get("command"), "timeout_s": timeout})


def _terminal_out(tool: str, arguments: dict) -> dict:
    timeout = arguments.get("timeout" if tool == "shell_session" else "timeout_s")
    return pruned({"command": arguments.get("command"), "timeout": whole(timeout)})


# --------------------------------------------------------------------------- #
# editor
# --------------------------------------------------------------------------- #

EDITOR = ToolDefinition(
    name="editor",
    description=("Views, creates and edits files of the project. view: a file with numbered lines (view_range "
                 "[start, end], end -1 = to the end) or a folder's entries. create: a NEW file with file_text. "
                 "str_replace: replaces old_str, which must match exactly one place of the file (include enough "
                 "lines to make it unique), with new_str. insert: adds new_str after line insert_line (0 = at the "
                 "top). undo: puts every file changed in this task back as it was before the task. After an edit "
                 "the lines around it are shown: check them."),
    input_schema=obj({"command": {"type": "string", "enum": list(COMMANDS), "description": "What to do"},
                      "path": string("The file or folder (relative to the project, or absolute)"),
                      "view_range": {"type": "array", "items": {"type": "integer"},
                                     "description": "view: [first line, last line] (1-based; last -1 = to the end)"},
                      "file_text": string("create: the whole content of the new file"),
                      "old_str": string("str_replace: the exact text to replace"),
                      "new_str": string("str_replace: the replacement; insert: the lines to add"),
                      "insert_line": {"type": "integer", "description": "insert: the line after which new_str goes"}},
                     ["command", "path"]))


def command_of(arguments: dict) -> str:
    """The editor command, inferred when a small model leaves it out or misspells it (old_str -> str_replace...)."""
    command = str(arguments.get("command") or "").strip().lower().replace("-", "_")
    if command in COMMANDS:
        return command
    if command in ("replace", "edit", "str_replace_editor"):
        return REPLACE
    if "old_str" in arguments:
        return REPLACE
    if "file_text" in arguments:
        return CREATE
    if "insert_line" in arguments:
        return INSERT
    return UNDO if command in ("undo_edit", "revert") else VIEW


def view_window(view_range) -> tuple[int | None, int | None]:
    """(start_line, max_lines) of read_file for a view_range ([a, b], [a, -1], "a,b", a lone number)."""
    if isinstance(view_range, str):
        view_range = [part for part in re.split(r"[\s,:\-]+", view_range.strip("[]() ")) if part]
    if isinstance(view_range, (int, float)):
        view_range = [view_range]
    if not isinstance(view_range, (list, tuple)) or not view_range:
        return None, None
    start = whole(view_range[0], 1) or 1
    end = whole(view_range[1]) if len(view_range) > 1 else None
    if end is None or end < 0:
        return start, (WHOLE_FILE_LINES if end is not None else None)
    return start, max(1, min(WHOLE_FILE_LINES, end - start + 1))


def _editor_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    command, path = command_of(arguments), arguments.get("path")
    if command == CREATE:
        return "write_file", pruned({"path": path, "content": arguments.get("file_text") or ""})
    if command == REPLACE:
        return "edit_file", pruned({"path": path, "old_text": arguments.get("old_str"),
                                    "new_text": arguments.get("new_str") or ""})
    if command == INSERT:      # not anchored by lean_mode.prepare_calls (no such file / line): edit_file says why
        return "edit_file", pruned({"path": path, "old_text": "", "new_text": arguments.get("new_str") or ""})
    if command == UNDO:
        return "undo_changes", {"action": "undo"}
    start, count = view_window(arguments.get("view_range"))
    return "read_file", pruned({"path": path, "start_line": start if start and start > 1 else None,
                                "max_lines": count})


def _editor_out(tool: str, arguments: dict) -> dict:
    path = arguments.get("path")
    if tool == "write_file":
        return pruned({"command": CREATE, "path": path, "file_text": arguments.get("content")})
    if tool == "edit_file":
        return pruned({"command": REPLACE, "path": path, "old_str": arguments.get("old_text"),
                       "new_str": arguments.get("new_text")})
    if tool == "undo_changes":
        return {"command": UNDO, "path": "."}
    start, count = whole(arguments.get("start_line")), whole(arguments.get("max_lines"))
    shown = [start or 1, (start or 1) + count - 1] if count else ([start, -1] if start and start > 1 else None)
    return pruned({"command": VIEW, "path": path or ".", "view_range": shown})


def _editor_render(tool: str, arguments: dict, output: str) -> str:
    """CarlEgid's text; read_file's "continue" note in the editor's words."""
    if tool != "read_file":
        return output
    return CONTINUE.sub(lambda match: f"[Continue with view_range=[{match.group(1)}, -1]]", output)


# --------------------------------------------------------------------------- #
# finish
# --------------------------------------------------------------------------- #

FINISH = ToolDefinition(
    name="finish",
    description=("Ends the task with your final answer to the user: what you changed and how you verified it, or what "
                 "is still open and why. Call it alone, after the last check."),
    input_schema=obj({"message": string("The final answer")}, ["message"]))


def _unused(arguments: dict, offered: frozenset) -> tuple[str, dict]:   # never called: lean_mode takes finish out
    return "finish", dict(arguments)


TOOLS = (
    StandardTool(TERMINAL, ("shell_session", "run_shell"), _terminal_in, _terminal_out),
    StandardTool(EDITOR, ("read_file", "write_file", "edit_file", "undo_changes", "list_directory"), _editor_in,
                 _editor_out, _editor_render),
    StandardTool(FINISH, (), _unused, lambda tool, arguments: dict(arguments)),
)

LEAN = Dialect(
    name="lean",
    tools=TOOLS,
    preamble="",
    vocabulary=(("old_text", "old_str"), ("new_text", "new_str")),
    framed=False,                           # the lean prompt (engine/agents/prompts/lean_coding.py) is the framing
)
