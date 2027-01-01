"""
UNS-1: the Training page's calls go to the SAME tools the chat uses (finetune_read / finetune_run, through the one
path of calls from outside a model's turn: engine/agents/loop/invoke.py, origin "api"), so the page gets every check
of the chat: the strict arguments, the path rules, owner only, one GPU job at a time, the VRAM kept for the chat model,
the disk margin, the export's sample read, the audit row. The owner's click on the page's own confirmation is the
consent the tools ask for before start, resume and an export run (call(..., confirmed=True)).

A run started from the page lives under the owner's PAGE CHAT: an empty chat of his (no message, so never listed in
Recents) whose working folder holds the runs' logs and job list, as a chat's would; <training_root>/page_chats.json
keeps its id per account.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

from engine.core.service_views import ToolTurn
from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_record

PAGE_CHATS = "page_chats.json"
PAGE_TITLE = "Training"
GUEST = "_guest"                                       # the owner at this computer with nobody signed in
_lock = threading.Lock()


class NeedsConsent(Exception):
    """An operation the tools ask the owner about, called without the page's confirmation."""

    def __init__(self, summary: str):
        super().__init__(summary)
        self.summary = summary


# --------------------------------------------------------------------------- #
# The page chat and its tool context
# --------------------------------------------------------------------------- #

def page_conversation(services: ToolTurn, user_id: str | None) -> dict:
    """The owner's page chat (made at the first call, made again when it was deleted)."""
    path = run_record.training_root(services.settings) / PAGE_CHATS
    key = user_id or GUEST
    with _lock:
        known = files.read_json(path)
        found = services.conversations.get_conversation(str(known.get(key) or "")) if known.get(key) else None
        if found and services.conversations.belongs_to(found, user_id):
            return found
        made = services.conversations.create_conversation(title=PAGE_TITLE, user_id=user_id)
        files.write_json(path, {**known, key: made["id"]})
        return made


def page_context(services: ToolTurn, conversation: dict, user_id: str | None) -> Any:
    from engine.tools.framework.base import ToolContext

    async def nowhere(_event) -> None:
        return None

    return ToolContext(conversation_id=conversation["id"], model_name="", services=services, emit=nowhere,
                       computer_access=True, user_id=user_id, restricted=False)


# --------------------------------------------------------------------------- #
# The calls
# --------------------------------------------------------------------------- #

def _tool(name: str) -> Any:
    from engine.domains.science.mlresearch.tools.finetune import FinetuneReadTool, FinetuneRunTool

    return FinetuneReadTool() if name == "finetune_read" else FinetuneRunTool()


def failure_text(result: Any) -> str:
    text = str(result.output or "").strip()
    return text[len("ERROR: "):] if text.startswith("ERROR: ") else text


async def call(services: ToolTurn, user_id: str | None, tool_name: str, operation: str, args: dict,
               confirmed: bool = False) -> Any:
    """One operation of finetune_read / finetune_run as the owner's page; NeedsConsent before an unconfirmed ask."""
    from engine.agents.loop.invoke import ORIGIN_API, invoke_tool

    tool = _tool(tool_name)
    arguments = {"operation": operation, "args": dict(args)}
    asks = getattr(tool, "requires_confirmation", None)
    if callable(asks) and asks(arguments, None) and not confirmed:
        raise NeedsConsent(tool.permission_summary(arguments))
    conversation = await asyncio.to_thread(page_conversation, services, user_id)
    context = page_context(services, conversation, user_id)
    return await invoke_tool(services, context, tool.name, arguments, ORIGIN_API, tool=tool)


# --------------------------------------------------------------------------- #
# The runs as the page lists them
# --------------------------------------------------------------------------- #

_rows: dict[str, tuple[tuple, dict]] = {}              # run folder -> (its files' mtimes, its row): finished runs


STAMPED = (files.RUN, files.PROGRESS, files.STOP_REQUEST, files.CHECKPOINTS, f"{files.METRICS}/{files.RUN_METRICS}",
           "export/export.json")


def _stamp(run_dir: Path) -> tuple:
    stamps = []
    for name in STAMPED:
        try:
            stamps.append((run_dir / name).stat().st_mtime_ns)
        except OSError:
            stamps.append(0)
    for path in sorted((run_dir / "export").glob("*/export.json")):      # UNS-7: the checkpoints' exports
        try:
            stamps.append(path.stat().st_mtime_ns)
        except OSError:
            stamps.append(0)
    return tuple(stamps)


def run_rows(services: ToolTurn) -> list[dict]:
    """Every run, newest first: finetune_read list's row and its status (step, loss, ETA, checkpoints), without the
    result links; a run that is not active and whose files did not change since the last call is not read again."""
    from engine.domains.science.mlresearch.training.job_status import run_status

    root = run_record.runs_root(services.settings)
    if not root.is_dir():
        return []
    resumable = {run["handle"] for run in run_record.resumable(root)}
    rows = []
    for run in run_record.runs(root):
        run_dir = Path(run["run_dir"])
        stamp = _stamp(run_dir)
        cached = _rows.get(str(run_dir))
        if cached and cached[0] == stamp and run.get("status") not in files.ACTIVE:
            status = cached[1]
        else:
            status = run_status(run_dir, links=False)
            _rows[str(run_dir)] = (stamp, status)
        rows.append({"handle": run["handle"], **status, "resumable": run["handle"] in resumable})
    return rows


def active_handle(services: ToolTurn) -> str:
    active = run_record.active_run(run_record.runs_root(services.settings))
    return active["handle"] if active else ""
