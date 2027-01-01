"""
Where the Media studio's files live (UNS-11): a chat of the account, so every tool writes exactly where it writes in
a chat (the chat's working folder, outputs/) and its files are served, owned and removed like any chat's.

  studio_chat(services, user_id)       the account's studio chat: an empty chat (no message, so never listed in
                                       Recents), made at the first use and again when it was deleted;
                                       <data>/media_studio/page_chats.json keeps its id per account
  temporary_chat(services, user_id)    the page opened in temporary mode: a TEMPORARY chat of the account (its files
                                       in TEMPORARY_CHAT/<id>, removed when the page closes, or swept with the other
                                       abandoned temporary chats); kept in memory only
  recent_files(services, chat_id)      the chat's files, newest first, those still on disk (uploads and results)
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from engine.core.service_views import ConversationStorage

PAGE_CHATS = "page_chats.json"
TITLE = "Media studio"
GUEST = "_guest"
RECENT = 60
_lock = threading.Lock()
_temporary: dict[str, str] = {}                        # account -> its temporary studio chat (this process only)


def _store(services: ConversationStorage) -> Path:
    return Path(services.settings.paths.data_dir) / "media_studio" / PAGE_CHATS


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(partial, path)


def _usable(services: ConversationStorage, chat_id: str, user_id: str | None, temporary: bool) -> dict | None:
    found = services.conversations.get_conversation(chat_id) if chat_id else None
    if found and services.conversations.belongs_to(found, user_id) and bool(found.get("temporary")) == temporary:
        return found
    return None


def studio_chat(services: ConversationStorage, user_id: str | None) -> dict:
    path, key = _store(services), user_id or GUEST
    with _lock:
        known = _read(path)
        found = _usable(services, str(known.get(key) or ""), user_id, False)
        if found:
            return found
        made = services.conversations.create_conversation(title=TITLE, user_id=user_id)
        _write(path, {**known, key: made["id"]})
        return made


def temporary_chat(services: ConversationStorage, user_id: str | None) -> dict:
    key = user_id or GUEST
    with _lock:
        found = _usable(services, _temporary.get(key, ""), user_id, True)
        if found:
            return found
        made = services.conversations.create_conversation(title=TITLE, user_id=user_id, temporary=True)
        _temporary[key] = made["id"]
        return made


def forget_temporary(chat_id: str) -> None:
    with _lock:
        for key, known in list(_temporary.items()):
            if known == chat_id:
                del _temporary[key]


def is_studio_chat(services: ConversationStorage, chat_id: str, user_id: str | None) -> bool:
    key = user_id or GUEST
    with _lock:
        return chat_id in (_temporary.get(key), str(_read(_store(services)).get(key) or ""))


def recent_files(services: ConversationStorage, chat_id: str, limit: int = RECENT) -> list[dict[str, Any]]:
    rows = services.database.query(
        "SELECT id, name, path, mime, kind, origin, created_at FROM files WHERE conversation_id = ? "
        "ORDER BY created_at DESC LIMIT ?", (chat_id, max(1, int(limit))))
    return [{"id": row["id"], "name": row["name"], "mime": row["mime"], "kind": row["kind"], "origin": row["origin"],
             "url": f"/api/files/{row['id']}", "created_at": row["created_at"]}
            for row in rows if Path(row["path"]).is_file()]
