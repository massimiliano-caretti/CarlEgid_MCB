"""
The doctor's row about the data of the legacy person profiles (Settings > Health, group "system").

CarlEgid has no persons: only the Entity, named CarlEgid, whose data are the data folder itself. With
storage.legacy_persons off (the default) the data an earlier layout left behind are never read; this row says
whether any is there, so the owner knows before deciding what to do with it. It looks for:

  accounts/**/person.json                           a legacy profile's card (the folder also holds the accounts'
                                                    media, engine/storage/media_accounts.py: not counted)
  accounts/**/conversations/*.sqlite3               a profile's own conversations file (the split layout)
  personality/                                      the retired personality store (the layout of before the move)
  <second profile id>/                              a legacy second profile's folder: one with talks.sqlite3 or
                                                    personality/personality.sqlite3 at its top
  CARLEGID_SYSTEM/*/conversations/*.sqlite3         the chat spaces' files
  chat_spaces, chat_sides                           rows of the chat-space tables of the database

(accounts/ is engine/core/accounts_folder.py's root: Synthetic_Person/ while only the old name is there, and both
while both are real folders.)

Read-only: nothing is opened for writing, moved or deleted. WARN when anything is found (INFO with
storage.legacy_persons on: then it is in use), OK otherwise.

accounts_folder_check is the row of the accounts' folder's rename (engine/core/accounts_folder.py): WARN when both
the old folder (Synthetic_Person) and accounts/ are real folders (nothing was moved or merged; accounts/ is used),
INFO when the old folder is still read under its old name (links refused, or the rename failed: tried again at
each start); no row otherwise.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from engine.core import accounts_folder
from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.maintenance.doctor import INFO, OK, WARN, check

GROUP = "system"
SYSTEM_ROOT = "CARLEGID_SYSTEM"
LEGACY_SELF = "personality"
TABLES = ("chat_spaces", "chat_sides")


def _count(paths) -> int:
    return sum(1 for path in paths if path.is_file())


def _friend_folders(data_dir: Path) -> list[str]:
    """Top-level folders shaped as a legacy second profile's (its talks file, or its personality store)."""
    try:
        entries = sorted(entry for entry in data_dir.iterdir() if entry.is_dir() and entry.name != LEGACY_SELF)
    except OSError:
        return []
    return [entry.name for entry in entries
            if (entry / "talks.sqlite3").is_file() or (entry / LEGACY_SELF / "personality.sqlite3").is_file()]


def _rows(database, table: str) -> int:
    try:
        found = database.query(f"SELECT COUNT(*) AS n FROM {table}")
    except (sqlite3.Error, AttributeError):
        return 0
    return int(found[0]["n"]) if found else 0


def found_items(data_dir: Path, database=None) -> list[str]:
    """What of the legacy profiles is in `data_dir` (and its database), one short item each; [] = nothing."""
    data_dir = Path(data_dir)
    items = []
    for persons in accounts_folder.roots(data_dir):     # the old folder too while both are real folders
        cards = _count([*persons.glob("*/person.json"), *persons.glob("*/*/person.json")])
        if cards:
            items.append(f"{persons.name}/**/person.json: {cards}")
        split = _count([*persons.glob("*/conversations/*.sqlite3"), *persons.glob("*/*/conversations/*.sqlite3")])
        if split:
            items.append(f"{persons.name}/**/conversations/*.sqlite3: {split}")
    if (data_dir / LEGACY_SELF).is_dir():
        items.append(f"{LEGACY_SELF}/")
    items += [f"{name}/" for name in _friend_folders(data_dir)]
    spaces = _count((data_dir / SYSTEM_ROOT).glob("*/conversations/*.sqlite3"))
    if spaces:
        items.append(f"{SYSTEM_ROOT}/*/conversations/*.sqlite3: {spaces}")
    if database is not None:
        items += [f"{table}: {count}" for table in TABLES if (count := _rows(database, table))]
    return items


def legacy_data_check(services: SettingsView) -> dict:
    settings = services.settings
    items = found_items(settings.paths.data_dir, getattr(services, "database", None))
    title = msg("Legacy person data")
    if not items:
        return check("legacy_person_data", GROUP, OK, title, msg("None in the data folder"))
    if getattr(getattr(settings, "storage", None), "legacy_persons", False):
        return check("legacy_person_data", GROUP, INFO, title,
                     msg("In use (storage.legacy_persons is on): {items}", items="; ".join(items)))
    return check("legacy_person_data", GROUP, WARN, title,
                 msg("Found and left untouched, never read while storage.legacy_persons is off: {items}",
                     items="; ".join(items)),
                 msg("Nothing to do now: CarlEgid does not use them. Keep them, or move them away yourself after a "
                     "backup"))


def accounts_folder_check(services: SettingsView) -> dict | None:
    """The accounts' folder's rename (module docstring); None when there is nothing to say."""
    data_dir = Path(services.settings.paths.data_dir)
    title = msg("Accounts folder")
    both = accounts_folder.conflict(data_dir)
    if both is not None:
        return check("accounts_folder", GROUP, WARN, title,
                     msg("Two folders hold account data: {old} and {new}. CarlEgid uses {new}; nothing was moved or "
                         "merged", old=str(both[0]), new=str(both[1])),
                     msg("Compare the two folders, move what you want to keep from {old} into {new}, then move {old} "
                         "away yourself after a backup", old=str(both[0]), new=str(both[1])))
    if accounts_folder.root(data_dir).name == accounts_folder.LEGACY_NAME:
        return check("accounts_folder", GROUP, INFO, title,
                     msg("Read under its old name {old}: it could not be renamed (this filesystem refuses links, or "
                         "the folder was in use); the rename is tried again at each start",
                         old=str(data_dir / accounts_folder.LEGACY_NAME)))
    return None


__all__ = ["accounts_folder_check", "found_items", "legacy_data_check"]
