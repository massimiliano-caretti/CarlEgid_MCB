"""
What a tool call really did, checked by the harness (agent.verified_results), with no model call.

SAME FAILURE (live 2026-10-24, chat 00000000, #9986 and #9988): read_file on a PNG, "binary file: use analyze_image",
then the same call with other line numbers, the same error. In a chat turn a call that failed is refused when it comes
again with the same arguments (paging apart, PAGING) and nothing has changed since: no other call that may change
something has succeeded (a `pip install` between two `import`s lets the second run). An error that passes by itself
(TRANSIENT) may be tried again; a permission denied has its own text. Coding turns keep their own rules (attempts.py).
FLAKY RETRY (Q9, agent.verified_results_retry_exec, off): a test command run again unchanged may pass the second time
(a flaky test), so with the switch on an execution tool (EXECUTION) may run ONE identical re-run before the refusal;
read-only tools keep the rule above.

READ-BACK (live 2026-10-23, chat 00000000, #9730 -> #9777): write_file answered "File created: .../CarlEgid/data/workspace/
<id> /video_face_tagger.py", a stray space in a folder of the install, not the chat's; the file "did not exist" 20 minutes
later. After a call that says it made files: each one exists, and it is not empty for a tool that makes a work (never
a script's output, whose empty file may be the point, nor a write_file of empty content); a write that landed in a
misspelt copy of the chat's folder is failed with the real path. One stat per file, silent when all is well.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from engine.tools.framework.base import ToolResult

PAGING = frozenset({"start_line", "max_lines", "end_line", "offset", "limit", "page", "head", "tail"})
TRANSIENT = re.compile(r"timed? ?out|timeout|temporar|rate.?limit|\b(?:429|500|502|503|504)\b|connection|"
                       r"interrupted|network", re.IGNORECASE)
ERROR_CHARS = 300
UNAVAILABLE = re.compile(r"tool '[^']+' not available", re.IGNORECASE)   # a tool not offered: not its failure
REFUSED = ("this same call already failed in this turn and nothing has changed since, so it was not run again. The "
           "error was: {error}\nChange approach: other arguments, another tool, or tell the person what went wrong.")
MISSING = "the tool says it made {path}, but the file is not there."
EMPTY = "the tool says it made {path}, but the file is empty."
STRAY = ("the file was written to {path}, which is not this chat's folder ({folder}): nothing will find it there. "
         "Write it again at the right path, under {folder}.")
WORK_GROUPS = frozenset({"files", "media"})
EXECUTION = frozenset({"run_shell", "run_python", "python_session"})   # whose result can differ on the same arguments


def _enabled(loop: Any) -> bool:
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return getattr(agent, "verified_results", True) is True


def _signature(call: dict) -> str:
    arguments = call.get("arguments")
    kept = {key: value for key, value in arguments.items() if key not in PAGING} if isinstance(arguments, dict) else arguments
    return f"{call.get('name')}\0{json.dumps(kept, sort_keys=True, ensure_ascii=False, default=str)}"


def _failed_calls(loop: Any) -> dict[str, str]:
    return loop.__dict__.setdefault("_failed_calls", {})


def _retried(loop: Any) -> set[str]:
    return loop.__dict__.setdefault("_retried_calls", set())


def _retry_exec(loop: Any) -> bool:
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return getattr(agent, "verified_results_retry_exec", False) is True


def repeated(loop: Any, call: dict) -> ToolResult | None:
    """The refusal of a call that already failed the same way, None when it runs."""
    if getattr(getattr(loop, "_config", None), "coding", False) or not _enabled(loop):
        return None
    signature = _signature(call)
    error = _failed_calls(loop).get(signature)
    if error is None:
        return None
    if call.get("name") in EXECUTION and signature not in _retried(loop) and _retry_exec(loop):
        _retried(loop).add(signature)       # FLAKY RETRY: one identical re-run, the next one is refused
        loop._trace.event("same_failure", f"{call.get('name')}: run again once (may be flaky)")
        return None
    loop._trace.event("same_failure", f"{call.get('name')}: not run again", problem=True)
    return ToolResult.failure(REFUSED.format(error=error))


def after_call(loop: Any, call: dict, result: ToolResult, denied: bool) -> None:
    """A failure is remembered; a success that may change something forgets them all."""
    if result.ok:
        tool = loop._tools.get(call["name"]) or loop._hidden_tools.get(call["name"])
        # find_tools enables tools: a call refused as "not available" may run now (the owner's slides, 2026-11-16)
        if tool is None or not getattr(tool, "read_only", False) or call["name"] == "find_tools":
            _failed_calls(loop).clear()
            _retried(loop).clear()
    elif not denied and not TRANSIENT.search(result.output or "") and not UNAVAILABLE.search(result.output or ""):
        _failed_calls(loop).setdefault(_signature(call), " ".join(str(result.output).split())[:ERROR_CHARS])


def _stray(path: Path, workspace: Path, conversation: str, project_root: Path | None = None) -> bool:
    """
    The path names this chat's folder, misspelt or under the wrong root: the file is not in it. A file of the turn's
    project is never stray (the chat's isolated worktree lives in data/chat_worktrees/<chat>/: chat_worktree.py).
    """
    if not conversation or path.is_relative_to(workspace):
        return False
    if project_root is not None and path.is_relative_to(project_root):
        return False
    return any(part != conversation and part.strip() == conversation or part == conversation for part in path.parts)


def problem(tool: Any, call: dict, result: ToolResult, context: Any) -> str:
    """What the read-back found ("" = all is well)."""
    keeps_empty = getattr(tool, "group", "") not in WORK_GROUPS or not str((call.get("arguments") or {}).get("content", "x"))
    for path in result.files:
        if not path.exists():
            return MISSING.format(path=path)
        if path.is_file() and path.stat().st_size == 0 and not keeps_empty:
            return EMPTY.format(path=path)
        workspace = Path(context.workspace)
        root = getattr(context, "project_root", None)
        if _stray(path, workspace, str(getattr(context, "conversation_id", "") or ""), Path(root) if root else None):
            return STRAY.format(path=path, folder=workspace)
    return ""


def read_back(loop: Any, call: dict, result: ToolResult) -> None:
    """A successful call whose files are not what it says becomes a failed result (module docstring)."""
    if not result.ok or not result.files or not _enabled(loop):
        return
    tool = loop._tools.get(call["name"]) or loop._hidden_tools.get(call["name"])
    found = problem(tool, call, result, loop._ctx)
    if found:
        loop._trace.event("read_back", found[:160], problem=True)
        failed = ToolResult.failure(found)
        result.output, result.ok, result.error_kind = failed.output, False, failed.error_kind
        result.files = []


__all__ = ["EXECUTION", "REFUSED", "after_call", "problem", "read_back", "repeated"]
