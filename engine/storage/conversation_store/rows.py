"""Conversation and message rows as dicts, and the per-chat message cache."""

from __future__ import annotations

import json
import logging
import threading
import weakref
from collections import OrderedDict
from typing import Any

from engine.storage.database import Database


logger = logging.getLogger("engine.storage.conversation_store")

DEFAULT_TITLE = "New chat"
LEGACY_DEFAULT_TITLES = ("Nuova chat",)          # default title written by earlier versions, still in existing databases
UPDATABLE = frozenset({"title", "model", "archived", "pinned", "profile", "code_folder", "persona", "plan_mode",
                       "hints_mode", "knowledge_collection", "documents_only", "extra_folders", "speech_override", "toolbox",
                       "permission_mode", "fast_mode", "remote_workspace", "participants"})
CLEARED_BY_EMPTY = ("code_folder", "knowledge_collection", "toolbox", "remote_workspace")      # "" stored as NULL


def is_default_title(title: str | None) -> bool:
    """True when the chat is still untitled: its title is the default one (current or legacy)."""
    return title == DEFAULT_TITLE or title in LEGACY_DEFAULT_TITLES


# ---------------------------------------------------------------------------
# Conversion of SQLite rows -> dictionaries
# ---------------------------------------------------------------------------

def _folder_list(raw: str | None) -> list[str]:
    """The JSON list of the /add-dir folders ([] when missing or not valid)."""
    try:
        value = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        return []
    return [str(item) for item in value if isinstance(item, str) and item] if isinstance(value, list) else []


def like_literal(text: str) -> str:
    """Text matched literally by a LIKE ... ESCAPE '\\' pattern ("%", "_" and the escape character escaped)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _json_object(raw: str | None) -> dict[str, Any]:
    """A JSON object column as a dict ({} when empty or unreadable)."""
    try:
        value = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}



def _conversation_to_dict(row) -> dict[str, Any]:
    keys = set(row.keys())          # once per row: the history converts every chat (UNS-19 measured it)
    return {
        "id": row["id"],
        "title": row["title"],
        "model": row["model"],
        "archived": bool(row["archived"]),
        "pinned": bool(row["pinned"]),
        "profile": row["profile"],
        "user_id": row["user_id"],
        "project_id": row["project_id"],
        "temporary": bool(row["temporary"]),
        "code_folder": row["code_folder"] if "code_folder" in keys else None,
        "persona": row["persona"] if "persona" in keys else None,
        "plan_mode": bool(row["plan_mode"]) if "plan_mode" in keys else False,
        "hints_mode": bool(row["hints_mode"]) if "hints_mode" in keys else False,   # "Explain my choices"
        "documents_only": bool(row["documents_only"]) if "documents_only" in keys else False,   # "Documents only"
        # Extra working folders added with /add-dir (engine/coding/workspace/added_folders.py); [] = none
        "extra_folders": _folder_list(row["extra_folders"] if "extra_folders" in keys else None),
        # Per-chat speech override said by voice ("speak slower / shorter", engine/assistant/speech/speech_override.py); {} = none
        "speech_override": _json_object(row["speech_override"] if "speech_override" in keys else None),
        # Document collection the chat searches (engine/knowledge: None = all the user's documents)
        "knowledge_collection": row["knowledge_collection"] if "knowledge_collection" in keys else None,
        # The chat's remote SSH workspace {url, bound_at} (engine/coding/remote/binding.py); {} = this computer
        "remote_workspace": _json_object(row["remote_workspace"] if "remote_workspace" in keys else None),
        "toolbox": row["toolbox"] if "toolbox" in keys else None,   # the chat's own tool groups (JSON, I217 M4)
        # ask | accept_edits: the chat's permission mode under plan (engine/security/permissions/permission_modes.py)
        "permission_mode": (row["permission_mode"] or "ask") if "permission_mode" in keys else "ask",
        # Fast mode on the same model (engine/agents/strategy/fast_mode.py: no thinking, lean coding, light checks)
        "fast_mode": bool(row["fast_mode"]) if "fast_mode" in keys else False,
        # The participants of a group chat (docs/GROUP_CHAT.md; refused in CarlEgid); [] = an ordinary chat
        "participants": _folder_list(row["participants"] if "participants" in keys else None),
        # The place the user dragged a pinned chat to in the sidebar (chat_order.py, UNS-19); None = never placed
        "sort_order": row["sort_order"] if "sort_order" in keys else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _message_to_dict(row) -> dict[str, Any]:
    message = {
        "id": row["id"],
        "seq": row["seq"],
        "conversation_id": row["conversation_id"],
        "role": row["role"],
        "content": row["content"],
        "thinking": row["thinking"],
        "tool_calls": json.loads(row["tool_calls"]) if row["tool_calls"] else [],
        "tool_call_id": row["tool_call_id"],
        "tool_name": row["tool_name"],
        "tool_ok": None if row["tool_ok"] is None else bool(row["tool_ok"]),
        "feedback": row["feedback"],
        "variant_group": row["variant_group"],
        "attachments": json.loads(row["attachments"]) if row["attachments"] else [],
        "model": row["model"],
        "created_at": row["created_at"],
    }
    # Thinking/answer statistics of the live activity indicator (agents/activity.py): only when present
    stats = row["stats"] if "stats" in row.keys() else None
    if stats:
        try:
            message["stats"] = json.loads(stats)
        except ValueError:
            pass
    return message


# ---------------------------------------------------------------------------
# Cache of the visible messages (list_messages runs many times per turn)
# ---------------------------------------------------------------------------

# Conversations whose messages are kept in memory (least recently used ones are dropped)
MESSAGE_CACHE_CONVERSATIONS = 64


def _json_copy(value: Any) -> Any:
    """Copy of a JSON-like value (dicts, lists, scalars): much faster than copy.deepcopy."""
    if isinstance(value, dict):
        return {k: _json_copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_copy(v) for v in value]
    return value


def _copy_message(message: dict[str, Any]) -> dict[str, Any]:
    """Callers may modify the messages they receive: the cached ones are never handed out."""
    copy = {**message, "tool_calls": _json_copy(message["tool_calls"]), "attachments": _json_copy(message["attachments"])}
    if "stats" in message:
        copy["stats"] = _json_copy(message["stats"])
    return copy


class _MessageCache:
    """
    Visible messages of the recently used conversations of ONE database, shared by every store on it, kept frozen
    (views.FrozenMessage: the turn's read-only views share them; list_messages hands out changeable copies).
    Every write path of the store updates or drops the entry of its conversation AFTER the commit;
    `writes` counts the invalidations, so a read that overlapped a write is returned but not cached.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.entries: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self.writes = 0
        self.generation = 0          # Database.generation the entries were read at (a restore replaces everything)

    def check_generation(self, generation: int) -> None:
        """Called with the lock held: after a restore of the database nothing cached is valid."""
        if generation != self.generation:
            self.entries.clear()
            self.generation = generation
            self.writes += 1

    def invalidate(self, conversation_id: str | None = None) -> None:
        with self.lock:
            self.writes += 1
            if conversation_id is None:
                self.entries.clear()
            else:
                self.entries.pop(conversation_id, None)


_CACHES: "weakref.WeakKeyDictionary[Database, _MessageCache]" = weakref.WeakKeyDictionary()
_CACHES_LOCK = threading.Lock()


def _cache_for(database: Database) -> _MessageCache:
    with _CACHES_LOCK:
        cache = _CACHES.get(database)
        if cache is None:
            cache = _CACHES[database] = _MessageCache()
        return cache


def invalidate_message_cache(database: Database, conversation_id: str | None = None) -> None:
    """
    For code that writes the messages table WITHOUT going through ConversationStore (avoid it when possible):
    drops the cached messages of the conversation (None = of all the conversations).
    """
    _cache_for(database).invalidate(conversation_id)
