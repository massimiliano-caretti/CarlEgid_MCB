"""
The agents board (PC-3.5, interface/js/components/agents_map_board.js): every agent session of the caller that runs
on this engine now, one card each, through GET /api/agent-sessions (engine/api/routes/chat/agent_sessions.py).

A session is a chat of the caller whose turn is running (ChatRunner.active_conversations, the same list as the
sidebar's "still working"). For each one:

  state         running | queued (waiting for a turn slot or for the model) | waiting (a permission request waits for
                the person)
  activity      the turn's activity tracker: phase, tool, label, detail, step number, elapsed time, output tokens,
                context in use, speed (what the chat's own activity line shows)
  agents        the sub-agents running in it (their map: GET /api/chat/{id}/agents)
  diff          what the turn changed so far, from its restore point (engine/coding/workspace/checkpoints.py): files,
                lines added and removed; None before its first edit
  permissions   the turn's permission requests still undecided, as the chat received them (permission_request
                events, without the tool's arguments: the chat's dialog does not show them either)
  batch         the `carlegid batch` item it belongs to (engine/coding/batch/registry.py), when it is one

Memory only, plus the restore point's files: the line counts are computed in a worker thread, at most every
DIFF_EVERY_S per chat, and each file's counts are cached by its size and modification time, so the board's refresh
every few seconds costs little. Nothing here starts, stops or decides anything: the board stops a turn with
POST /api/chat/{id}/stop and decides a permission in the chat's own dialog (POST /api/permissions/{request_id}).
"""

from __future__ import annotations

import difflib
import logging
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.core.service_views import ChatWorkspace, SettingsView

logger = logging.getLogger(__name__)

ACTIVITY_FIELDS = ("phase", "tool", "label", "detail", "progress", "step", "elapsed_s", "output_tokens",
                   "context_used", "num_ctx", "tokens_per_s")
HIDDEN_PERMISSION_FIELDS = ("arguments",)     # possibly large (a whole file to write), never shown by the dialog
DIFF_EVERY_S = 10.0                            # a chat's line counts are computed again at most this often
MAX_DIFF_FILES = 200                           # beyond this many changed files only the files are counted
MAX_DIFF_BYTES = 512 * 1024                    # a bigger file (before or after) counts as changed, its lines are not
MAX_CACHED_FILES = 2000


# --------------------------------------------------------------------------- #
# The sessions (memory only: called on the event loop)
# --------------------------------------------------------------------------- #

def sessions(runner: Any, services: "ChatWorkspace", user_id: str | None) -> list[dict[str, Any]]:
    """The caller's running sessions, the ones that need the person first, then the oldest first."""
    batches = batch_items(services)
    rows = []
    for conversation_id in runner.active_conversations(user_id, all_users=False):
        conversation = services.conversations.get_conversation(conversation_id)
        if not services.conversations.belongs_to(conversation, user_id):
            continue                                   # deleted meanwhile
        try:
            rows.append(session(runner, services, conversation, batches.get(conversation_id)))
        except Exception as exc:                       # one unreadable turn never hides the others
            logger.warning("Agents board: session %s not read: %r", conversation_id, exc)
    rows.sort(key=lambda row: (row["state"] != "waiting", -float(row["activity"].get("elapsed_s") or 0)))
    return rows


def session(runner: Any, services: "ChatWorkspace", conversation: dict, batch: dict | None) -> dict[str, Any]:
    from engine.agents.chat.chat_links import chat_title

    conversation_id = conversation["id"]
    broadcast = runner.turn_broadcast(conversation_id)
    tracker = getattr(broadcast, "activity", None)
    snapshot = tracker.snapshot() if tracker is not None else {}
    activity = {key: snapshot.get(key) for key in ACTIVITY_FIELDS if snapshot.get(key) not in (None, "")}
    permissions = open_permissions(services, conversation_id, broadcast)
    state = runner.chat_state(conversation_id)
    if permissions:
        state = "waiting"
    elif state not in ("running", "queued"):
        state = "running"                              # ended between the list and this read: shown until next time
    registry = getattr(broadcast, "agents", None)
    return {"conversation_id": conversation_id, "title": chat_title(conversation), "state": state,
            "model": str(getattr(tracker, "model", "") or conversation.get("model") or ""),
            "activity": activity, "agents": int(getattr(registry, "count", 0) or 0), "diff": None,
            "permissions": permissions, "batch": batch}


def open_permissions(services: "ChatWorkspace", conversation_id: str, broadcast: Any) -> list[dict[str, Any]]:
    """The permission requests of the turn the permission manager still waits on (one decided a moment ago is gone)."""
    if broadcast is None:
        return []
    found = []
    for event in broadcast.open_requests():
        request_id = event.data.get("request_id")
        if services.permissions.conversation_of(request_id) != conversation_id:
            continue
        found.append({key: value for key, value in event.data.items() if key not in HIDDEN_PERMISSION_FIELDS})
    return found


def batch_items(services: "SettingsView") -> dict[str, dict[str, Any]]:
    """The busy `carlegid batch` items by chat (nothing when no batch ran since the start)."""
    if getattr(services, "_coding_batches", None) is None:
        return {}
    from engine.coding.batch.registry import monitor_part

    found: dict[str, dict[str, Any]] = {}
    for batch in monitor_part(services) or []:
        for item in batch.get("items") or []:
            if item.get("conversation_id"):
                found[item["conversation_id"]] = {"id": batch["id"], "title": batch.get("title") or "",
                                                  "n": item.get("n"), "branch": item.get("branch") or "",
                                                  "state": item.get("state") or ""}
    return found


def batches_view(services: "SettingsView") -> list[dict[str, Any]] | None:
    """The batches with their counts by state, without their items (the board's strip; owner only)."""
    if getattr(services, "_coding_batches", None) is None:
        return None
    from engine.coding.batch.registry import monitor_part

    return [{key: batch[key] for key in ("id", "title", "state", "total", "counts", "elapsed_s")}
            for batch in monitor_part(services) or []] or None


# --------------------------------------------------------------------------- #
# The size of each turn's changes (in a worker thread)
# --------------------------------------------------------------------------- #

class DiffCounter:
    """Lines added and removed by each running turn, from its restore point; cached per chat and per file."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._chats: dict[str, tuple[float, dict[str, Any] | None]] = {}
        self._files: OrderedDict[tuple, tuple[int, int]] = OrderedDict()

    def add(self, services: "ChatWorkspace", rows: list[dict[str, Any]]) -> None:
        """Fills each row's diff (None while its turn changed nothing)."""
        store = getattr(services, "checkpoints", None)
        if store is None:
            return
        now = self._clock()
        with self._lock:
            live = {row["conversation_id"] for row in rows}
            for conversation_id in [cid for cid in self._chats if cid not in live]:
                self._chats.pop(conversation_id)
        for row in rows:
            conversation_id = row["conversation_id"]
            with self._lock:
                cached = self._chats.get(conversation_id)
            if cached is None or now - cached[0] >= DIFF_EVERY_S:
                try:
                    cached = (now, self.count(store, conversation_id))
                except Exception as exc:              # an unreadable restore point: no size shown
                    logger.debug("Agents board: diff of %s not counted: %r", conversation_id, exc)
                    cached = (now, None)
                with self._lock:
                    self._chats[conversation_id] = cached
            row["diff"] = cached[1]

    def count(self, store: Any, conversation_id: str) -> dict[str, Any] | None:
        changes = store.turn_changes(conversation_id)
        if not changes:
            return None
        insertions = deletions = files = 0
        counted = True
        for index, (path, original) in enumerate(changes):
            measured = None if index >= MAX_DIFF_FILES else self._file(Path(path), original)
            if measured is None:
                counted = False
                files += 1
                continue
            added, removed = measured
            if added or removed:
                files += 1
            insertions, deletions = insertions + added, deletions + removed
        return {"files": files, "insertions": insertions, "deletions": deletions, "counted": counted}

    def _file(self, path: Path, original: str | None) -> tuple[int, int] | None:
        """(added, removed) lines of one file against its original; None when too big to count."""
        try:
            stat = path.stat()
            size, modified = stat.st_size, stat.st_mtime_ns
        except OSError:
            size, modified = -1, 0                     # deleted by the turn
        if size > MAX_DIFF_BYTES or len(original or "") > MAX_DIFF_BYTES:
            return None
        key = (str(path), size, modified, len(original or ""), hash(original))
        with self._lock:
            if key in self._files:
                self._files.move_to_end(key)
                return self._files[key]
        current = _read_text(path) if size >= 0 else None
        measured = line_counts(original, current)
        with self._lock:
            self._files[key] = measured
            while len(self._files) > MAX_CACHED_FILES:
                self._files.popitem(last=False)
        return measured


def _read_text(path: Path) -> str | None:
    from engine.core.atomic_write import decode_text

    try:
        return decode_text(path.read_bytes())[0]
    except OSError:
        return None


def line_counts(before: str | None, after: str | None) -> tuple[int, int]:
    """(lines added, lines removed) from `before` to `after` (None: the file did not exist)."""
    old = before.splitlines() if before else []
    new = after.splitlines() if after else []
    if old == new:
        return 0, 0
    added = removed = 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new).get_opcodes():
        if tag in ("replace", "delete"):
            removed += i2 - i1
        if tag in ("replace", "insert"):
            added += j2 - j1
    return added, removed


_counter: DiffCounter | None = None


def diff_counter() -> DiffCounter:
    """One counter per engine (its caches are shared by every board open)."""
    global _counter
    if _counter is None:
        _counter = DiffCounter()
    return _counter


__all__ = ["DiffCounter", "batch_items", "batches_view", "diff_counter", "line_counts", "open_permissions",
           "session", "sessions"]
