"""
A status line from the owner's own script, like Claude Code's statusLine: interface.status_line_command ("" = none,
the default) runs at the end of every turn and every interface.status_line_interval_s while a chat is open, and the
FIRST line of its stdout is shown in the web status bar (and in VS Code's when it is short).

The script reads one JSON object on stdin (the hook protocol's payload, engine/coding/workspace/hook_protocol.py):

    {"hook_event_name": "status_line", "conversation_id", "cwd", "model", "chat": {"id", "title"},
     "project": {"name", "folder"}, "branch", "context": {"used", "window", "percent"},
     "cost": {"answering_s", "last_answer_s"}, "mode": {"effort", "permission_mode", "plan", "fast"}}

It runs through the safe runner of the hooks: the sandbox of a hook (engine/sandbox, PURPOSE_HOOK; it writes only in
the chat's working folder), the hook's process runner (stdin given, stdout and stderr apart, 256 KB kept each,
terminated after interface.status_line_timeout_s). The sandbox hides the home folder: the folders of the files the
command names (its script, "~/bin/status.sh" or "python3 ~/bin/status.py") are added read-only. The command is the owner's setting, run as it is: nothing of the
chat (its title, the model's name...) is ever put into the command line, only into the stdin JSON, so a title such as
"$(rm -rf ~)" stays data. Never for network users or without computer access; one run at a time per chat, and a
result younger than MIN_REFRESH_S is reused.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.app.container import EngineServices

EVENT = "status_line"
DEFAULT_TIMEOUT_S = 3.0
MAX_TIMEOUT_S = 10.0
MAX_TEXT_CHARS = 200
MIN_REFRESH_S = 2.0
MAX_TRACKED_CHATS = 256
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

_cache: dict[str, tuple[float, dict]] = {}
_locks: dict[str, asyncio.Lock] = {}


# --------------------------------------------------------------------------- #
# Settings and the text shown
# --------------------------------------------------------------------------- #

def command_of(settings: Any) -> str:
    return str(getattr(getattr(settings, "interface", None), "status_line_command", "") or "").strip()


def timeout_of(settings: Any) -> float:
    value = float(getattr(getattr(settings, "interface", None), "status_line_timeout_s", DEFAULT_TIMEOUT_S) or 0)
    return min(max(value, 0.5), MAX_TIMEOUT_S) if value > 0 else DEFAULT_TIMEOUT_S


def first_line(stdout: str) -> str:
    """The first non-empty line, without terminal colour codes and control characters, at most MAX_TEXT_CHARS."""
    for line in str(stdout or "").splitlines():
        text = _CONTROL.sub("", _ANSI.sub("", line)).strip()
        if text:
            return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS - 1].rstrip() + "…"
    return ""


def script_folders(command: str) -> list[Path]:
    """The folders of the existing files the command names (read-only in the sandbox: the script must be seen)."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        return []
    folders = []
    for token in tokens:
        path = Path(os.path.expanduser(token))
        if path.is_absolute() and path.is_file():
            folders.append(path.resolve().parent)
    return list(dict.fromkeys(folders))


def status_input(conversation: dict, folder: Path | None, branch: str, client: dict) -> dict[str, Any]:
    """The fields of the stdin JSON (the payload adds the event, the chat's id and the working folder)."""
    used, window = client.get("context_used"), client.get("context_window")
    percent = round(100.0 * float(used) / float(window), 1) if used and window else None
    return {
        "model": client.get("model") or conversation.get("model") or "",
        "chat": {"id": conversation.get("id"), "title": conversation.get("title") or ""},
        "project": {"name": folder.name if folder else "", "folder": str(folder) if folder else ""},
        "branch": branch,
        "context": {"used": used, "window": window, "percent": percent},
        "cost": {"answering_s": client.get("seconds"), "last_answer_s": client.get("last_seconds")},
        "mode": {"effort": client.get("effort") or "normal",
                 "permission_mode": conversation.get("permission_mode") or "ask",
                 "plan": bool(conversation.get("plan_mode")), "fast": bool(conversation.get("fast_mode"))},
    }


# --------------------------------------------------------------------------- #
# Running the script
# --------------------------------------------------------------------------- #

async def _run(services: "EngineServices", conversation: dict, command: str, client: dict) -> dict:
    from engine.coding.strategies.review_targets import current_branch
    from engine.coding.workspace import hook_protocol
    from engine.coding.workspace.hook_events import unattended_context
    from engine.core.platform.os_support import sandboxed_shell_argv
    from engine.sandbox.core import PURPOSE_HOOK, plan_for

    context = unattended_context(services, conversation, owner=True)
    folder = context.project_root
    workspace = context.workspace
    cwd = folder or workspace
    branch = await asyncio.to_thread(current_branch, folder) if folder else ""
    plan = plan_for(context, purpose=PURPOSE_HOOK, writable=[workspace], readable=script_folders(command), cwd=cwd,
                    include_project=False)
    environment = {**plan.environment(), "CARLEGID_HOOK_EVENT": EVENT,
                   "CARLEGID_CONVERSATION_ID": str(conversation.get("id") or "")}
    stdin = hook_protocol.stdin_bytes(hook_protocol.payload(EVENT, conversation.get("id"), cwd,
                                                            **status_input(conversation, folder, branch, client)))
    code, stdout, stderr = await hook_protocol.run_process(sandboxed_shell_argv(plan.prefix, command), cwd,
                                                           timeout_of(services.settings), environment, stdin)
    text = first_line(stdout)
    error = "" if code == 0 or text else (first_line(stderr) or f"exit code {code}")
    return {"configured": True, "text": text, "error": error}


async def status_line(services: "EngineServices", conversation: dict | None, owner: bool, client: dict) -> dict:
    """{configured, text, error}: the script's first line for the chat (configured False: nothing to show)."""
    command = command_of(services.settings)
    if not command or not owner or conversation is None:
        return {"configured": False, "text": "", "error": ""}
    key = str(conversation.get("id") or "")
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < MIN_REFRESH_S:
        return cached[1]
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:                                  # one run at a time per chat; the waiting ones reuse it
        cached = _cache.get(key)
        if cached and time.monotonic() - cached[0] < MIN_REFRESH_S:
            return cached[1]
        try:
            result = await _run(services, conversation, command, client)
        except (OSError, ValueError) as exc:          # no shell, a sandbox that cannot start: said, never raised
            result = {"configured": True, "text": "", "error": f"{type(exc).__name__}: {exc}"[:MAX_TEXT_CHARS]}
        _cache[key] = (time.monotonic(), result)
        if len(_cache) > MAX_TRACKED_CHATS:           # the oldest chats are forgotten (their lock too, when idle)
            for old, _ in sorted(_cache.items(), key=lambda item: item[1][0])[:len(_cache) - MAX_TRACKED_CHATS]:
                _cache.pop(old, None)
                if old in _locks and not _locks[old].locked():
                    _locks.pop(old, None)
        return result
