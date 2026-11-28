"""
The media of the features that keep their files in a folder of their own under data/ (the owner, 2026-11-25: every
image, sound, document... in the folder of the person, or of CarlEgid, who makes it). Each feature names its folder
of before (<data>/<feature path>, the legacy one) and the same path below a home's media folder (media_home.py):

    new(relative, legacy, conversation_id=None, home=None)   where a NEW file goes: <home>/media/<relative>, the home
        given, else of the chat, else of the work running now (media_home.owner_home)
    every(relative, legacy)        every folder a reader looks in: each home's media/<relative>, then the legacy one
    find(relative, legacy, name)   the first folder of every() that holds `name`, None when none does
    user_home(user_id)             the home of a user's own things: his account's folder (media_accounts.py), else
                                   CarlEgid's; owner_home() the framework owner's (no turn running: his watch)

    CAMERAS, GARMIN, RECORDINGS, MEMORY_PHOTOS, APPEARANCE, ELECTRONICS, MEDIMAGING, PIPER, PRESENCE_VOICE   the
                                   features' paths

Unconfigured, or for another data folder (a unit test's store), new() and every() answer the legacy folder alone: every
caller keeps its place of before. The files of before stay where they are until the migration moves them
(engine/maintenance/media_migration); a recorded path of one is found by media_moves.current.
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.core.ids import is_valid_id
from engine.storage import media_home

# the features' folders below a home's media folder (the migration's planner names the same ones)
CAMERAS = "camera_archive"            # <camera>/<day>/<time>_<kind>.<ext>    (was data/cameras/archive/media)
GARMIN = "garmin"                     # the watches' FIT copies               (was data/garmin/files)
RECORDINGS = "meeting_recordings"     # <chat>/<recording>/ chunks, transcript (was data/recordings)
MEMORY_PHOTOS = "memory_photos"       # <user | guest>/<memory id>.jpg / .json (was data/memory_photos)
APPEARANCE = "appearance"             # <user>.<png|jpg|webp|gif> wallpaper    (was data/appearance/pictures)
ELECTRONICS = "electronics"           # <user>/<project>/v<n>_<file>           (was data/electronics/projects)
MEDIMAGING = "cache/medimaging"       # the slice viewer's voxels              (was data/cache/medimaging)
PIPER = "cache/piper_aligned"         # CarlEgid's patched Piper voices        (was data/cache/piper_aligned)
PRESENCE_VOICE = "presence_voice"     # <user | owner>.json the voice-tone readings (was data/presence/voice)


def _governs(legacy: Path) -> bool:
    base = media_home.data_dir()
    if base is None:
        return False
    return Path(os.path.abspath(legacy)).is_relative_to(Path(os.path.abspath(base)))


def new(relative: str | Path, legacy: Path | str, conversation_id: str | None = None,
        home: Path | None = None) -> Path:
    """The folder a new file goes to (module docstring); not created."""
    legacy = Path(legacy)
    if not _governs(legacy):
        return legacy
    if home is None:
        if conversation_id and is_valid_id(conversation_id):
            home = media_home.chat_home(conversation_id)
        else:
            home = media_home.owner_home(media_home.data_dir())
    return media_home.media_of(home) / relative


def every(relative: str | Path, legacy: Path | str) -> list[Path]:
    """Every folder that may hold the feature's files: each home's, then the legacy one."""
    legacy = Path(legacy)
    if not _governs(legacy):
        return [legacy]
    return [*(media_home.media_of(home) / relative for home in media_home.homes(media_home.data_dir())), legacy]


def find(relative: str | Path, legacy: Path | str, name: str | Path) -> Path | None:
    for folder in every(relative, legacy):
        if os.path.lexists(folder / name):
            return folder
    return None


def user_home(user_id: str | None) -> Path | None:
    """The home of a user's own things (his wallpaper, his voice, his watch): his account's folder
    (engine/storage/media_accounts.py), CarlEgid's for the guest; None when media_home is not configured."""
    base = media_home.data_dir()
    return media_home.account_home(base, user_id) if base is not None else None


def user_file(relative: str | Path, legacy: Path | str, name: str, user_id: str | None) -> Path:
    """One file of a user's own (his voice-tone readings): where it already is, else in his account's media (the
    framework owner's for no account)."""
    found = find(relative, legacy, name)
    if found is not None:
        return found / name
    return new(relative, legacy, home=user_or_owner(user_id)) / name


def user_or_owner(user_id: str | None) -> Path | None:
    """His account's home, the framework owner's when no account is given (a job, the local computer)."""
    return user_home(user_id) if user_id else owner_home()


def owner_home() -> Path | None:
    """The framework owner's account home (his watch and cameras when nobody's turn runs), else CarlEgid's."""
    from engine.storage import media_accounts

    return user_home(media_accounts.owner_id())


__all__ = ["APPEARANCE", "CAMERAS", "ELECTRONICS", "GARMIN", "MEDIMAGING", "MEMORY_PHOTOS", "PIPER", "PRESENCE_VOICE",
           "RECORDINGS",
           "every", "find", "new", "owner_home", "user_file", "user_home", "user_or_owner"]
