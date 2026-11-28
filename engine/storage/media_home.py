"""
Where every file of a person, and of CarlEgid itself, is kept (the owner, 2026-11-25: no more folders around that may
hold images, sounds, documents...; each one in the folder of the synthetic person who makes it).

    <person folder>/media/          a synthetic person's: what she makes or is given
    <user folder>/media/            a user account's own: his voice, his watch, his cameras... (media_accounts.py)
    <data>/CARLEGID_SYSTEM/media/   CarlEgid's own: its chats with the users, the checks, the framework's tools

    media/workspace/<chat id>/         the chat's working folder (scripts/, outputs/, downloads/; was <data>/workspace/<id>)
    media/files/<chat id>/             the chat's files, the composer's uploads among them (was <data>/files/<id>)
    media/cache/<name>/                what a route makes from a chat's file (3D, MIDI, photo previews; was <data>/cache)
    media/artifacts/<artifact id>/     an artifact's files (was <data>/artifacts/<id>)
    media/avatar/heads/                the animated photograph's faces, frames and 3D heads (avatar_instance.py)
    media/voices/<user id>/            the voices a user saved with consent (cloned_voice.py)
    media/unattributed/                (CarlEgid's only) what the migration could not give to anyone

Whose a piece of work is (owner_home): CarlEgid's in its own chat space or when nobody speaks (a check, a system tool,
a script); else the person the turn or her task speaks as (persons.speaking, the chat space of a person), when she
has a folder of her own (a person still at the legacy places: CarlEgid's). A chat's folder stays where it was first
made (chat_home): one already on disk, else the configured lookup (the chat's space, or the person of its account),
else whoever works now. Unconfigured, or for another data folder than the configured one (a store built alone in a
unit test), nothing is redirected: every caller keeps its folder of before. A temporary chat keeps its own folder
(engine/storage/temporary_chat). Units kept whole (an artifact, a user's voices) stay at their place of before until
the migration moves them (engine/maintenance/media_migration); a moved file is found by its old path
(engine/storage/media_moves.py).
"""

from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Callable, Iterator

from engine.core import persons
from engine.core.ids import is_valid_id

MEDIA = "media"
SYSTEM = "carlegid"                       # what the lookup answers for CarlEgid's own chats
PARTS = ("workspace", "files")            # the chat folders that live in the media folder (checkpoints stay apart)
MAX_REMEMBERED = 4096

_lock = threading.Lock()
_data_dir: Path | None = None
_lookup: Callable[[str], str | None] | None = None
_chats: dict[str, Path] = {}
_IN_HAND: ContextVar[str | None] = ContextVar("carlegid_media_chat", default=None)


def configure(data_dir: Path | str | None, lookup: Callable[[str], str | None] | None = None) -> None:
    """The data folder of this process (None = unconfigured: nothing redirected) and, once the stores exist, the
    lookup of a chat's owner (chat id -> SYSTEM, a person id, or None when unknown)."""
    global _data_dir, _lookup
    with _lock:
        _data_dir = Path(data_dir) if data_dir is not None else None
        _lookup = lookup
        _chats.clear()


def use_lookup(lookup: Callable[[str], str | None] | None) -> None:
    global _lookup
    with _lock:
        _lookup = lookup
        _chats.clear()


def data_dir() -> Path | None:
    return _data_dir


def active() -> bool:
    return _data_dir is not None


def governs(data_dir: Path | str | None) -> bool:
    """media_home is configured for THIS data folder (a store or a context of another one, a test's own folder,
    keeps its places of before)."""
    if _data_dir is None or data_dir is None:
        return False
    return os.path.abspath(data_dir) == os.path.abspath(_data_dir)


# -- the homes --------------------------------------------------------------------------------------------------------

def system_home(data_dir: Path | str) -> Path:
    return Path(data_dir) / persons.SYSTEM_ROOT


def person_home(data_dir: Path | str, person_id: str | None) -> Path | None:
    """Her folder when she has one of her own (the legacy places have none)."""
    folder = persons.folders(Path(data_dir)).get(person_id) if person_id else None
    return folder if folder is not None and not persons.layout(folder, person_id).legacy else None


def homes(data_dir: Path | str) -> list[Path]:
    """Every home: each person's folder, each user account's (media_accounts.py), then CarlEgid's."""
    from engine.storage import media_accounts

    return [*persons.folders(Path(data_dir)).values(), *media_accounts.homes(data_dir), system_home(data_dir)]


def account_home(data_dir: Path | str, user_id: str | None) -> Path:
    """The home of a user's own things (media_accounts.py); CarlEgid's for the guest."""
    from engine.storage import media_accounts

    return media_accounts.home(data_dir, user_id) or system_home(data_dir)


def media_of(home: Path) -> Path:
    return Path(home) / MEDIA


def chat_bases(data_dir: Path | str, part: str) -> list[Path]:
    """Every <home>/media/<part> ("workspace", "files"): folders whose first part below is a chat id (the access
    checks), as <data>/workspace and <data>/files were."""
    if part not in PARTS:
        raise ValueError(f"not a chat media part: {part!r}")
    return [media_of(home) / part for home in homes(data_dir)]


def owner_home(data_dir: Path | str) -> Path:
    """The home of the work running now (module docstring)."""
    from engine.storage.chat_spaces import CHAT_SPACE
    from engine.storage.space_routing import is_system

    space = CHAT_SPACE.get()
    if is_system(space):
        return system_home(data_dir)
    who = persons.speaking()
    if who is None and str(space or "").startswith("person:"):
        who = str(space).split(":", 1)[1]
    return person_home(data_dir, who) or system_home(data_dir)


def owner_media(data_dir: Path | str | None = None) -> Path:
    """The media folder of the work running now (configured data folder by default)."""
    return media_of(owner_home(data_dir if data_dir is not None else _required()))


def _required() -> Path:
    if _data_dir is None:
        raise RuntimeError("media_home is not configured")
    return _data_dir


# -- a chat's own folders --------------------------------------------------------------------------------------------

def _on_disk(data_dir: Path, conversation_id: str) -> Path | None:
    for home in homes(data_dir):
        if any((media_of(home) / part / conversation_id).is_dir() for part in PARTS):
            return home
    return None


def _looked_up(data_dir: Path, conversation_id: str) -> Path | None:
    if _lookup is None:
        return None
    try:
        who = _lookup(conversation_id)
    except Exception:                                 # a store not ready, a closed database: the work's owner
        return None
    if who == SYSTEM:
        return system_home(data_dir)
    return person_home(data_dir, who) if who else None


def chat_home(conversation_id: str, data_dir: Path | str | None = None) -> Path:
    """The home a chat's folders are in (module docstring); remembered for the process once its folder or its
    owner is known."""
    base = Path(data_dir) if data_dir is not None else _required()
    with _lock:
        found = _chats.get(conversation_id)
    if found is not None:
        return found
    found = _on_disk(base, conversation_id) or _looked_up(base, conversation_id)
    if found is None:                                 # not known yet: whoever works now (its folder, once made, says)
        return owner_home(base)
    with _lock:
        if len(_chats) >= MAX_REMEMBERED:
            _chats.clear()
        _chats[conversation_id] = found
    return found


def chat_dir(conversation_id: str, part: str, data_dir: Path | str | None = None) -> Path:
    """<home>/media/<part>/<chat id> (not created). ValueError for an id that is not one."""
    if part not in PARTS:
        raise ValueError(f"not a chat media part: {part!r}")
    if not is_valid_id(conversation_id):
        raise ValueError(f"not a chat id: {conversation_id!r}")
    return media_of(chat_home(conversation_id, data_dir)) / part / conversation_id


def chat_dirs(conversation_id: str, part: str, data_dir: Path | str | None = None) -> list[Path]:
    """Every folder of that part a chat may have: in any home, and the legacy one (removal, reading old records)."""
    base = Path(data_dir) if data_dir is not None else _required()
    if not is_valid_id(conversation_id):
        return []
    legacy = base / ("workspace" if part == "workspace" else "files") / conversation_id
    return [*(media_of(home) / part / conversation_id for home in homes(base)), legacy]


def cache_dir(conversation_id: str | None, name: str, data_dir: Path | str | None = None) -> Path:
    """<home of the chat, or of the work now>/media/cache/<name>."""
    base = Path(data_dir) if data_dir is not None else _required()
    home = chat_home(conversation_id, base) if conversation_id and is_valid_id(conversation_id) else owner_home(base)
    return media_of(home) / "cache" / name


@contextmanager
def working_on(conversation_id: str | None) -> Iterator[None]:
    """A block that makes the files of a chat's unit (an artifact being created): unit_folder() files them in that
    chat's home, whoever works now."""
    token = _IN_HAND.set(conversation_id or None)
    try:
        yield
    finally:
        _IN_HAND.reset(token)


def unit_folder(kind: str, unit_id: str, legacy_root: Path, conversation_id: str | None = None) -> Path:
    """
    The folder of one unit kept whole (an artifact: its blobs and manifest side by side): <home>/media/<kind>/<id>.
    One already on disk wins (in any home, else at legacy_root/<id>, the place of before, until the migration moves
    it: never split between two places); a new one goes to the home of its chat, else of the work running now.
    Unconfigured: legacy_root/<id>, as before.
    """
    legacy = Path(legacy_root) / unit_id
    if _data_dir is None or not governs(Path(legacy_root).parent):
        return legacy
    for home in homes(_data_dir):
        found = media_of(home) / kind / unit_id
        if found.is_dir():
            return found
    if os.path.lexists(legacy):
        return legacy
    conversation_id = conversation_id or _IN_HAND.get()
    home = chat_home(conversation_id) if conversation_id and is_valid_id(conversation_id) else owner_home(_data_dir)
    return media_of(home) / kind / unit_id


def remove_chat(conversation_id: str, data_dir: Path | str | None = None) -> None:
    """A deleted chat: its files and working folder in every home and at the legacy places, never anything else."""
    import shutil

    base = Path(data_dir) if data_dir is not None else _data_dir
    if base is None or not governs(base) or not is_valid_id(conversation_id):
        return
    for part in PARTS:
        for folder in chat_dirs(conversation_id, part, base):
            if not folder.is_symlink():
                shutil.rmtree(folder, ignore_errors=True)
    forget(conversation_id)


def forget(conversation_id: str) -> None:
    with _lock:
        _chats.pop(conversation_id, None)


__all__ = ["MEDIA", "PARTS", "SYSTEM", "account_home", "active", "cache_dir", "governs", "chat_bases", "chat_dir", "chat_dirs",
           "chat_home", "configure", "data_dir", "forget", "homes", "media_of", "owner_home", "owner_media",
           "person_home", "remove_chat", "system_home", "unit_folder", "use_lookup", "working_on"]
