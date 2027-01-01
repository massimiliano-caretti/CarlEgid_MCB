"""
The folder of the user accounts in the data folder, named in this one place: <data>/accounts/ (NAME).

    <data>/accounts/<user folder>/          an account's folder (user_folder_name: his username, his id's start)
    <data>/accounts/<user folder>/media/    his own media (engine/storage/media_accounts.py, media_home.account_home)

A profile folder an earlier layout left below it (person.json) is only found, never written (engine/core/persons.py).

Until 2026-12 the folder had another name (LEGACY_NAME). migrate(data_dir) renames it once, at the
engine's start before anything reads it; it is idempotent, crash-safe, and never merges, overwrites or deletes:

    old folder real, accounts/ missing    1. a relative link LINK_TEMP -> accounts is made next to it
                                          2. the folder is renamed to accounts/ (os.replace: atomic, same filesystem)
                                          3. the link takes the old name (os.replace): LEGACY_NAME -> accounts,
                                             so the previous version, which knows only the old name, reads the same
                                             files after a rollback
                                          A start cut after step 2 finishes step 3 at the next start (the temporary
                                          link is the mark); one cut after step 1 drops the link and starts again.
    links refused by the filesystem       nothing is moved (Windows without the privilege, FAT, some network drives):
                                          the old folder stays and root() reads it while accounts/ is missing (the
                                          code fallback), so neither this version nor the previous one loses it
    the old name already a link           nothing to do (the rename is done)
    both real folders                     nothing moved or merged (a rollback wrote into the old one): accounts/ is
                                          used; conflict() names both, shown in Settings > Health
                                          (engine/maintenance/doctor_legacy_data.py accounts_folder_check)
    neither                               nothing (a new installation makes accounts/ when an account first saves)

Stdlib only.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

logger = logging.getLogger("carlegid")

NAME = "accounts"
LEGACY_NAME = "Synthetic_Person"
LINK_TEMP = f".{LEGACY_NAME}.link"       # the link of step 1, before it takes the old name (a dot: never listed)

MOVED, DONE, NOTHING, CONFLICT, KEPT = "moved", "done", "nothing", "conflict", "kept"
USER_ID_CHARS = 8                       # the account id's start in its folder's name: unique, readable


def user_folder_name(username: str, user_id: str) -> str:
    """An account's folder under accounts/: "<username>_<id start>" (e.g. alex.example_0f3c9a2e). The id makes it
    unique and stable (a display name never enters it; a renamed account keeps its folder, found by the id's start);
    the username keeps it readable."""
    readable = re.sub(r"[^A-Za-z0-9._-]+", "_", str(username or "").strip()).strip("._-")[:40] or "user"
    return f"{readable}_{re.sub(r'[^A-Za-z0-9]', '', str(user_id or ''))[:USER_ID_CHARS] or 'none'}"


def _real_dir(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def root(data_dir: Path | str) -> Path:
    """<data>/accounts; the old folder while accounts/ is missing and it is there (a filesystem with no links, or a
    data folder the engine has not started on yet)."""
    data = Path(data_dir)
    current = data / NAME
    if not os.path.lexists(current):
        legacy = data / LEGACY_NAME
        if legacy.is_dir():
            return legacy
    return current


def roots(data_dir: Path | str) -> list[Path]:
    """Every folder that holds account data: root(), and the old folder too while both are real folders (a scan
    that must miss nothing: the doctor's legacy row, the export's private-names check); the link is never listed."""
    both = conflict(data_dir)
    return [root(data_dir), both[0]] if both else [root(data_dir)]


def conflict(data_dir: Path | str) -> tuple[Path, Path] | None:
    """(the old folder, accounts/) when both are there and the old one is a real folder, not the link; else None."""
    data = Path(data_dir)
    legacy, current = data / LEGACY_NAME, data / NAME
    return (legacy, current) if _real_dir(legacy) and os.path.lexists(current) else None


def _link(data: Path) -> bool:
    """Step 1: the relative link LINK_TEMP -> accounts (dangling until step 2). False when links are refused."""
    try:
        os.symlink(NAME, data / LINK_TEMP, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        logger.info("Data folder: %s kept under its old name (this filesystem refuses links: %s); it is read there "
                    "while %s is missing", LEGACY_NAME, exc, NAME)
        return False
    return True


def migrate(data_dir: Path | str) -> str:
    """The rename of the module docstring; returns what it did (MOVED, DONE, NOTHING, CONFLICT or KEPT)."""
    data = Path(data_dir)
    current, legacy, temp = data / NAME, data / LEGACY_NAME, data / LINK_TEMP
    if temp.is_symlink():
        if _real_dir(current) and not os.path.lexists(legacy):     # cut after step 2: step 3
            os.replace(temp, legacy)
            logger.info("Data folder: %s renamed to %s (finished at this start; %s is now a link to it)",
                        LEGACY_NAME, NAME, LEGACY_NAME)
            return MOVED
        temp.unlink()                                              # cut after step 1: start again
    if legacy.is_symlink():
        return DONE
    if not legacy.is_dir():
        return NOTHING
    if os.path.lexists(current):
        logger.warning("Data folder: both %s and %s are there; %s is used, nothing was moved or merged (Settings > "
                       "Health)", legacy, current, current)
        return CONFLICT
    if not _link(data):
        return KEPT
    try:
        os.replace(legacy, current)                                # step 2
    except OSError:
        temp.unlink(missing_ok=True)
        logger.warning("Data folder: %s could not be renamed to %s; it is read under its old name", legacy, current,
                       exc_info=True)
        return KEPT
    try:
        os.replace(temp, legacy)                                   # step 3
    except OSError:
        logger.warning("Data folder: %s renamed to %s, its link under the old name not made yet (tried again at the "
                       "next start)", LEGACY_NAME, NAME, exc_info=True)
        return MOVED
    logger.info("Data folder: %s renamed to %s; %s is now a link to it (the previous version reads the same files)",
                LEGACY_NAME, NAME, LEGACY_NAME)
    return MOVED


__all__ = ["CONFLICT", "DONE", "KEPT", "LEGACY_NAME", "LINK_TEMP", "MOVED", "NAME", "NOTHING", "USER_ID_CHARS", "conflict",
           "migrate", "root", "roots", "user_folder_name"]
