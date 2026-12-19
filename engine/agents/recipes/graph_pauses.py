"""
The script graph pauses waiting for a decision, for the web interface (PC-6.2).

A pause's dialog streams to the script that asked it (POST /api/graphs/interrupt, graph_interrupt.py), never to a chat
turn the interface watches. While it waits it is listed here (GET /api/graphs/pending: the caller's own pauses), so
the interface shows its card wherever the person is, and one bell notice says it waits (scheduler.tasks.notify, in
the interface only: nothing is pushed to the devices, since a pushed notice cannot be taken back). Both go when the
dialog ends: answered, expired, withdrawn (the script went away) or stopped. The answer goes through
POST /api/permissions/{id} like every dialog's; nothing here decides anything.

In memory, per engine: a restarted engine waits for no pause (the scripts' streams ended with it), and the first use
of this module removes the notices an earlier engine left behind.
"""

from __future__ import annotations

import logging
import time
import weakref
from dataclasses import dataclass, field
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import ChatApprovals

logger = logging.getLogger(__name__)

NOTICE_TITLE = "⏸️ A graph waits for your decision: {graph}"     # the template of the bell notice (notice_title)


@dataclass
class WaitingPause:
    request_id: str
    conversation_id: str
    user_id: str | None
    manager: Any = field(repr=False)                 # the PermissionManager whose dialog it is
    arguments: dict[str, Any] = field(repr=False)    # graph_interrupt.dialog_arguments
    started: float = field(default_factory=time.monotonic)
    notice_id: str | None = None


_waiting: dict[str, WaitingPause] = {}               # request id -> the pause
_swept: "weakref.WeakSet[Any]" = weakref.WeakSet()  # the task stores already cleared of an earlier engine's notices


# --------------------------------------------------------------------------- #
# A pause starts and ends waiting
# --------------------------------------------------------------------------- #

def opened(services: ChatApprovals, conversation_id: str, user_id: str | None, request_id: str, arguments: dict[str, Any],
           summary: str) -> None:
    """The pause's dialog was shown: listed for the interface, and its bell notice."""
    pause = WaitingPause(request_id, conversation_id, user_id, services.permissions, arguments)
    _waiting[request_id] = pause
    tasks = _tasks(services)
    if tasks is None:
        return
    try:
        _sweep(tasks)
        pause.notice_id = tasks.notify(user_id, notice_title(arguments["graph"]), summary, conversation_id,
                                       push=False, coalesce=False)
    except Exception as exc:                         # a notice never changes the pause
        logger.warning("Graph pause notice not saved: %s", exc)


def closed(services: ChatApprovals, request_id: str) -> None:
    """The dialog ended (any way): the pause leaves the list and its notice the bell."""
    pause = _waiting.pop(request_id, None)
    tasks = _tasks(services)
    if pause is None or pause.notice_id is None or tasks is None:
        return
    try:
        tasks.delete_notification(pause.notice_id)
    except Exception as exc:
        logger.warning("Graph pause notice not removed: %s", exc)


# --------------------------------------------------------------------------- #
# What the interface reads
# --------------------------------------------------------------------------- #

def pending(services: ChatApprovals, user_id: str | None) -> list[dict[str, Any]]:
    """The caller's pauses still waiting in this engine, oldest first (what the card shows)."""
    from engine.agents.chat.chat_links import chat_title
    from engine.security.permissions.permission_manager import PERMISSION_TIMEOUT_S

    tasks = _tasks(services)
    if tasks is not None:
        try:
            _sweep(tasks)
        except Exception as exc:
            logger.warning("Graph pause notices not cleared: %s", exc)
    manager, now, shown = services.permissions, time.monotonic(), []
    for pause in sorted(_waiting.values(), key=lambda item: item.started):
        if pause.manager is not manager or pause.user_id != user_id or not _still_open(manager, pause):
            continue
        waited = now - pause.started
        conversation = services.conversations.get_conversation(pause.conversation_id)
        shown.append({"request_id": pause.request_id, "conversation_id": pause.conversation_id,
                      "chat_title": chat_title(conversation),
                      **{key: pause.arguments.get(key) for key in ("graph", "run_id", "node", "when", "question")},
                      "state": pause.arguments.get("state") or {}, "editable": list(pause.arguments.get("editable") or []),
                      "types": pause.arguments.get("types") or {},
                      "waiting_s": round(waited, 1), "expires_in_s": round(max(0.0, PERMISSION_TIMEOUT_S - waited), 1)})
    return shown


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def notice_title(graph: str) -> str:
    return msg("⏸️ A graph waits for your decision: {graph}", graph=graph)    # == NOTICE_TITLE (the sweep's key)


def _still_open(manager: Any, pause: WaitingPause) -> bool:
    """The dialog is still undecided (an answer just given is gone at once, before its request winds up)."""
    return any(item.request_id == pause.request_id for item in manager.waiting(pause.conversation_id))


def _tasks(services: ChatApprovals) -> Any:
    scheduler = getattr(services, "scheduler", None)
    return getattr(scheduler, "tasks", None)


def _sweep(tasks) -> None:
    """Once per task store: the notices of pauses no engine waits for any more (left by a stopped engine)."""
    if tasks in _swept:
        return
    _swept.add(tasks)
    keep = {pause.notice_id for pause in _waiting.values() if pause.notice_id}
    removed = tasks.delete_notices(NOTICE_TITLE, keep)
    if removed:
        logger.info("Removed %d graph pause notice(s) left by an earlier engine", removed)
