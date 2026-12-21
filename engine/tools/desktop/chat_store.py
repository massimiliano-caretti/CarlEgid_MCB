"""
The chat's Desktop chip and the mode picked next to it, kept across restarts (DESK chat). Imported on use only (the
chip's routes, the desktop tools and the turn note with desktop_agent.enabled on), never at start-up; stdlib only
(and the temporary chats' registry, read when saving).

  <data_dir>/desktop_chats.json   {"version": 1, "chats": {<chat id>: {"on": true, "mode": "background"}}}: the
                                  owner's choices, a few lines (backup: include). Only a chat that differs from the
                                  default (chip off, guide) has a line; written atomically, 0600 (a failed write is
                                  logged: the choice holds until the restart)
  after a restart                 the chip and the mode come back as they were; NO desktop session is running (one
                                  opens at the chat's next desktop call, as always) and nothing else is needed: a stop
                                  lives in memory only, so a restarted CarlEgid starts un-stopped
  bind(settings)                  where the file is (the engine's data folder); loaded once. Without a data folder (a
                                  script, a test) the state stays in memory only
  forget_all()                    the memory only (tests): the file stays, read again at the next bind
  a temporary chat                its chip and mode live in memory only: never written (DESK-13)

A new file: an older CarlEgid ignores it (its chip starts off, its mode guide, as before); nothing to migrate.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

FILE_NAME = "desktop_chats.json"
VERSION = 1
MAX_CHATS = 500                      # lines kept at most (the oldest first out): a deleted chat's line ages out
DEFAULT_MODE = "guide"
MODES = ("guide", "simulation", "background", "direct")    # modes.MODES (not imported: this module stays stdlib only)

_LOCK = threading.RLock()
_STATE: dict[str, dict] = {}         # chat id -> {"on": bool, "mode": str}
_PATH: list[Path | None] = [None]


def bind(settings) -> None:
    """Loads the file of this data folder once (the state already in memory wins: it is newer)."""
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    if not data_dir:
        return
    path = Path(data_dir) / FILE_NAME
    with _LOCK:
        if _PATH[0] == path:
            return
        _PATH[0] = path
        for chat, entry in _read(path).items():
            _STATE.setdefault(chat, entry)


def _read(path: Path) -> dict[str, dict]:
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        chats = saved.get("chats") if isinstance(saved, dict) else None
    except (OSError, ValueError):
        return {}                                     # none yet, or unreadable: every chip off, guide (the default)
    found: dict[str, dict] = {}
    for chat, entry in (chats or {}).items() if isinstance(chats, dict) else ():
        if isinstance(chat, str) and chat and isinstance(entry, dict):
            mode = entry.get("mode") if entry.get("mode") in MODES else DEFAULT_MODE
            found[chat] = {"on": entry.get("on") is True, "mode": mode}
    return found


def _save() -> None:
    path = _PATH[0]
    if path is None:
        return
    from engine.storage.temporary_chat.registry import is_temporary

    kept = {chat: entry for chat, entry in _STATE.items()
            if (entry["on"] or entry["mode"] != DEFAULT_MODE) and not is_temporary(chat)}
    for chat in list(kept)[:max(0, len(kept) - MAX_CHATS)]:
        kept.pop(chat)
        _STATE.pop(chat, None)
    from engine.core.atomic_write import atomic_write

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps({"version": VERSION, "chats": kept}, indent=1, sort_keys=True))
        os.chmod(path, 0o600)                         # the owner's own choices: private
    except OSError as exc:                            # a full disk: the choice holds until the restart
        logging.getLogger(__name__).warning("The Desktop chips were not saved: %s", exc)


def on(chat_id: str) -> bool:
    entry = _STATE.get(chat_id)
    return bool(entry and entry["on"])


def mode(chat_id: str) -> str:
    entry = _STATE.get(chat_id)
    return entry["mode"] if entry else DEFAULT_MODE


def _set(chat_id: str, **fields) -> None:
    with _LOCK:
        entry = {**_STATE.pop(chat_id, {"on": False, "mode": DEFAULT_MODE}), **fields}
        _STATE[chat_id] = entry                       # last changed last: the oldest age out first
        _save()


def set_on(chat_id: str, value: bool) -> None:
    _set(chat_id, on=bool(value))


def set_mode(chat_id: str, value: str) -> None:
    if value not in MODES:
        raise ValueError(f"unknown desktop mode {value!r}")
    _set(chat_id, mode=value)


def forget_all() -> None:
    with _LOCK:
        _STATE.clear()
        _PATH[0] = None
