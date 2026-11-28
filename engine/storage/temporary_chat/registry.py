"""
Which chats are temporary, for the code that has only a chat id (file stores, working folders, restore points).

The conversation store marks a chat when it creates or reads a temporary one; a chat whose folder exists under
TEMPORARY_CHAT is temporary too (after a restart, before its row was read). configure() is called once by the services
with the data folder; unconfigured (a store built alone in a unit test) nothing is redirected.
"""

from __future__ import annotations

import threading
from pathlib import Path

from engine.core.ids import is_valid_id
from engine.storage.temporary_chat import layout as layouts

_lock = threading.Lock()
_known: set[str] = set()
_data_dir: Path | None = None


def configure(data_dir: Path | str) -> None:
    """The data folder whose TEMPORARY_CHAT holds the temporary chats of this process."""
    global _data_dir
    with _lock:
        _data_dir = Path(data_dir)
        _known.clear()


def data_dir() -> Path | None:
    return _data_dir


def mark(conversation_id: str | None, temporary: bool = True) -> None:
    """The chat is temporary (nothing done when `temporary` is False: the callers pass the chat's flag)."""
    if conversation_id and temporary:
        with _lock:
            _known.add(str(conversation_id))


def refuse_switch(conversation: dict | None, temporary) -> None:
    """A chat is temporary or ordinary from its creation on (its folders are where they are): ValueError otherwise."""
    if conversation is not None and bool(temporary) != bool(conversation.get("temporary")):
        raise ValueError("a chat cannot be switched between temporary and ordinary")


def forget(conversation_id: str | None) -> None:
    with _lock:
        _known.discard(str(conversation_id or ""))


def is_temporary(conversation_id: str | None) -> bool:
    if not conversation_id or _data_dir is None:
        return False
    if conversation_id in _known:
        return True
    return is_valid_id(conversation_id) and (layouts.container(_data_dir) / conversation_id).is_dir()


def layout_of(conversation_id: str | None) -> layouts.Layout | None:
    """The chat's TEMPORARY_CHAT layout, or None for a chat that is not temporary."""
    if not is_temporary(conversation_id):
        return None
    return layouts.of(_data_dir, str(conversation_id))


def chat_folder(base: Path, conversation_id: str, part: str) -> Path:
    """
    The ONE resolver of a chat's own folder: the `part` of its TEMPORARY_CHAT layout ("files", "workspace",
    "checkpoints", "prompt_state") for a temporary one; for an ordinary one its files and working folder are in the
    media folder of the person (or of CarlEgid) whose chat it is (engine/storage/media_home.py), anything else
    base/<id> as before (and everything when media_home is not configured).
    """
    found = layout_of(conversation_id)
    if found is not None:
        return getattr(found, f"{part}_dir")
    from engine.storage import media_home
    if part in media_home.PARTS and media_home.governs(Path(base).parent):   # base: <data>/workspace or <data>/files
        return media_home.chat_dir(conversation_id, part)
    from engine.core.ids import safe_child
    return safe_child(base, conversation_id)


def cache_folder(data_dir: Path, conversation_id: str | None, name: str) -> Path:
    """
    A cache that a route fills for a chat's file (a 3D home's GLB, a MIDI rendering, a photo preview): the chat's
    tmp/cache/<name> for a temporary one (gone with it), <media folder of the chat's home>/cache/<name> for an ordinary
    one (data/cache/<name> when media_home is not configured).
    """
    found = layout_of(conversation_id)
    if found is not None:
        return found.tmp_dir / "cache" / name
    from engine.storage import media_home
    if media_home.governs(data_dir):                      # the media folder of the chat's person (or CarlEgid's)
        return media_home.cache_dir(conversation_id, name, data_dir)
    return Path(data_dir) / "cache" / name
