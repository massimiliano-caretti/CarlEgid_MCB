"""
Where a user's saved voices are (the samples cloned with a declaration of consent, their transcripts and engine
caches; the owner, 2026-11-25: his own voice is his account's, a person's voice is hers):

    folder(data_dir, user)          where a NEW voice of the user goes: <his account's folder>/media/voices/<user id>
                                    (engine/storage/media_accounts.py); a guest's: CarlEgid's media/voices
    folders(data_dir, user)         every folder that may hold his voices, in the order they are looked at: his
                                    account's, then each person's media/voices/<user id> (a voice named after a
                                    person and moved to her), then the place of before (<data>/voices/<user id>,
                                    until the migration moves it)
    folder_of(data_dir, user, name) the folder that holds the voice `name` (the first of folders()), else folder()
    names(data_dir, user)           every saved voice's name (the first folder holding a name wins)

A saved voice is one unit (its sample, its consent record, its engine clips side by side, all named after it): it
is never split, but two voices of a user may be in two homes. media_home not configured (a unit test's bare data
folder): the place of before alone.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from engine.core import persons
from engine.core.ids import safe_child
from engine.storage import media_home

FOLDER = "voices"


def legacy(data_dir: Path | str, user_id: str | None) -> Path:
    folder = Path(data_dir) / FOLDER
    return safe_child(folder, user_id) if user_id else folder


def _below(home: Path, user_id: str | None) -> Path:
    folder = media_home.media_of(home) / FOLDER
    return safe_child(folder, user_id) if user_id else folder


def current(data_dir: Path | str, user_id: str | None) -> Path:
    """The new place of a user's voices: his account's (whether or not it exists)."""
    return _below(media_home.account_home(Path(data_dir), user_id), user_id)


def folder(data_dir: Path | str, user_id: str | None) -> Path:
    """Where a new voice of the user goes (module docstring); not created."""
    if not media_home.governs(data_dir):
        return legacy(data_dir, user_id)
    return current(data_dir, user_id)


def folders(data_dir: Path | str, user_id: str | None) -> list[Path]:
    """Every folder that may hold the user's voices (module docstring)."""
    if not media_home.governs(data_dir):
        return [legacy(data_dir, user_id)]
    found = [current(data_dir, user_id)]
    found += [_below(home, user_id) for home in persons.folders(Path(data_dir)).values()]
    found.append(legacy(data_dir, user_id))
    return list(dict.fromkeys(found))


def folder_of(data_dir: Path | str, user_id: str | None, name: str) -> Path:
    for candidate in folders(data_dir, user_id):
        if name and (candidate / f"{name}.wav").is_file():
            return candidate
    return folder(data_dir, user_id)


def names(data_dir: Path | str, user_id: str | None) -> dict[str, Path]:
    """name -> its folder, for every saved voice of the user."""
    found: dict[str, Path] = {}
    for candidate in folders(data_dir, user_id):
        for sample in sorted(candidate.glob("*.wav")) if candidate.is_dir() else ():
            if "." not in sample.stem:                     # a voice's sample, not an engine's clip of it
                found.setdefault(sample.stem, candidate)
    return found


def remove_user(data_dir: Path | str, user_id: str) -> None:
    """A deleted account: its voices folder in every home (the legacy one is removed by its caller)."""
    for home in media_home.homes(Path(data_dir)):
        target = safe_child(media_home.media_of(home) / FOLDER, user_id)
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target, ignore_errors=True)


__all__ = ["FOLDER", "current", "folder", "folder_of", "folders", "legacy", "names", "remove_user"]
