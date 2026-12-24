"""
A user account's own media home (the owner, 2026-11-25): what is the user's own (his saved voice, his watch's files,
his cameras, his voice-tone readings, his wallpaper, his meeting recordings, his bench copies) goes to his account;
what a legacy profile made, to that profile; the rest, to CarlEgid.

    <data>/accounts/<user folder>/          the account's folder: an earlier layout's profiles below it (persons.py)
    <data>/accounts/<user folder>/media/    the account's own media (never a profile: no person.json)

The folder's name is engine/core/accounts_folder.py's (another name until 2026-12, renamed at the engine's start;
read under the old name while only that one is there): accounts_folder.root follows it.

    home(data_dir, user_id, username="")   the account's folder: the one on disk whose name ends with the id's start
                                           (a renamed account keeps it), else named by accounts_folder.user_folder_name
                                           (from the username the store gives)
    homes(data_dir)                        every account folder on disk (a folder of accounts/ with no
                                           person.json of its own)
    owner_id()                             the framework owner's account (the admin): his watch and his cameras
                                           when nobody's turn is running (the automatic import, a watch)
    use_store(users)                       the accounts' names and roles (the user store), set at the engine's start
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

from engine.core import accounts_folder
from engine.core.persons import IDENTITY_FILE

_lock = threading.Lock()
_store: Any = None


def use_store(users: Any) -> None:
    global _store
    with _lock:
        _store = users


def _suffix(user_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(user_id or ""))[:accounts_folder.USER_ID_CHARS]


def _username(user_id: str) -> str:
    try:
        found = _store.get(user_id) if _store is not None else None
    except Exception:                                  # a closed database, a store not ready: the id names it
        found = None
    return str((found or {}).get("username") or "")


def homes(data_dir: Path | str) -> list[Path]:
    root = accounts_folder.root(Path(data_dir))
    try:
        entries = sorted(entry for entry in root.iterdir() if entry.is_dir() and not entry.is_symlink())
    except OSError:
        return []
    return [entry for entry in entries if not (entry / IDENTITY_FILE).is_file()]


def home(data_dir: Path | str, user_id: str | None, username: str = "") -> Path | None:
    """The account's folder (module docstring); None without an account (the guest)."""
    suffix = _suffix(user_id or "")
    if not suffix:
        return None
    for entry in homes(data_dir):
        if entry.name.rsplit("_", 1)[-1] == suffix:
            return entry
    name = username or _username(str(user_id)) or str(user_id)
    return accounts_folder.root(Path(data_dir)) / accounts_folder.user_folder_name(name, str(user_id))


def owner_id() -> str | None:
    try:
        users = _store.list_users() if _store is not None else []
    except Exception:
        return None
    return next((str(user["id"]) for user in users if user.get("role") == "admin"), None)


__all__ = ["home", "homes", "owner_id", "use_store"]
