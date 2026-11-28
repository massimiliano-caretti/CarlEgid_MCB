"""
Roles, not ids (the owner, 2026-11-06, phase 4 of persons per user): each user account has exactly ONE reference
person (role "main" in her person.json: the one who talks with him) and any number of secondary ones (role "friend":
they keep living, nothing is deleted). The framework's own living self is the reference person of its OWNER (the admin
account: only alex.example), and her friend is one of his secondary persons; engine/core/persons.py binds
persons.MAIN / persons.FRIEND to them at start (configure), so every `persons.MAIN` of the code follows the owner's
choice. The ids of the first installation (engine/core/legacy_ids.py) stay the DEFAULT ids (a fresh installation, the legacy layout, back-compat imports).

    owner_of_framework(data_dir, owner)   the admin account given at start, else the owner written in the default
                                          reference person's card, else the one owner of every reference person
    resolve(data_dir, owner, friend)      (main id, friend id) for that owner; the defaults when he has none
    set_reference(data_dir, user, id)     that person becomes the user's reference, the previous one secondary:
                                          person.json written atomically, exactly one "main" per user

Changing the OWNER's reference takes effect at the next start of the engine (the living self, its stores and its
friend's process are opened at start): set_reference says so ("restart": True); another user's change never touches
the framework's self.
"""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
from pathlib import Path

from engine.core import legacy_ids

DEFAULT_MAIN, DEFAULT_FRIEND = legacy_ids.MAIN_ID, legacy_ids.FRIEND_ID
MAIN_ROLE, FRIEND_ROLE = "main", "friend"


def _cards(data_dir: Path) -> dict:
    from engine.core import persons

    return {person_id: (folder, persons.identity(folder, person_id))
            for person_id, folder in persons.folders(data_dir).items()}


def admin_account(database_file: Path) -> str:
    """The framework's owner: the first admin account of its database ("" with no database or no admin yet). Read
    only, at start (engine/app/main.py), before the services exist."""
    import sqlite3
    from contextlib import closing

    path = Path(database_file)
    if not path.is_file():
        return ""
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)) as db:
            row = db.execute("SELECT id FROM users WHERE role = 'admin' ORDER BY created_at, id LIMIT 1").fetchone()
    except sqlite3.Error:
        return ""
    return str(row[0]) if row else ""


def owner_of_framework(data_dir: Path, owner: str | None = None) -> str:
    """The account whose reference person is the framework's living self ("" when none is known)."""
    if owner:
        return str(owner)
    cards = _cards(data_dir)
    if DEFAULT_MAIN in cards and cards[DEFAULT_MAIN][1].owner:
        return cards[DEFAULT_MAIN][1].owner
    owners = {who.owner for _, who in cards.values() if who.role == MAIN_ROLE and who.owner}
    return owners.pop() if len(owners) == 1 else ""


def _order(who) -> tuple:
    return (who.created_at or who.born or "9999", who.id)


def resolve(data_dir: Path, owner: str | None = None, friend: str = DEFAULT_FRIEND) -> tuple[str, str]:
    """(the owner's reference person, her friend): the friend kept when still one of his secondary persons, else his
    oldest secondary one; the defaults where nothing is known (a fresh or legacy installation, a bare test folder)."""
    cards = _cards(data_dir)
    account = owner_of_framework(data_dir, owner)
    if not account:
        return DEFAULT_MAIN, DEFAULT_FRIEND
    mine = [who for _, who in cards.values() if who.owner == account]
    mains = sorted((who for who in mine if who.role == MAIN_ROLE), key=_order)
    if not mains:
        return DEFAULT_MAIN, DEFAULT_FRIEND
    main = mains[0].id
    secondary = sorted((who for who in mine if who.role != MAIN_ROLE and who.id != main), key=_order)
    if friend in {who.id for who in secondary}:
        return main, friend
    if secondary:
        return main, secondary[0].id
    # his friend may be a person with no owner yet (the first friend before 2026-11-06): kept as she was
    return main, friend if friend in cards and not cards[friend][1].owner else DEFAULT_FRIEND


def write_card(folder: Path, card) -> None:
    """person.json written atomically (a temp file in the same folder, then replace): never half a card."""
    target = Path(folder) / "person.json"
    handle, scratch = tempfile.mkstemp(dir=folder, prefix=".person.", suffix=".json")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(card.to_dict(), ensure_ascii=False, indent=1) + "\n")
        os.replace(scratch, target)
    except BaseException:
        Path(scratch).unlink(missing_ok=True)
        raise


def set_reference(data_dir: Path, user_id: str, person_id: str, framework_owner: str | None = None) -> dict:
    """`person_id` (one of `user_id`'s persons) becomes his reference person; his previous one becomes secondary and
    keeps living. Raises PermissionError for another user's person, KeyError for an unknown one."""
    from engine.core import persons

    cards = _cards(data_dir)
    if person_id not in cards:
        raise KeyError(person_id)
    if cards[person_id][1].owner != user_id:
        raise PermissionError("not one of your persons")
    previous = [pid for pid, (_, who) in cards.items() if who.owner == user_id and who.role == MAIN_ROLE]
    changed = []
    for pid, (folder, who) in cards.items():
        if who.owner != user_id:
            continue
        role = MAIN_ROLE if pid == person_id else (FRIEND_ROLE if who.role == MAIN_ROLE else who.role)
        if role != who.role:
            write_card(folder, dataclasses.replace(who, role=role))
            changed.append(pid)
    persons.configure(data_dir, framework_owner, bind=False)   # names and looks re-read; the roles bind at next start
    owner = owner_of_framework(data_dir, framework_owner)
    return {"reference": person_id, "previous": [pid for pid in previous if pid != person_id], "changed": changed,
            "restart": bool(changed) and user_id == owner}


__all__ = ["DEFAULT_FRIEND", "DEFAULT_MAIN", "FRIEND_ROLE", "MAIN_ROLE", "admin_account", "owner_of_framework", "resolve",
           "set_reference", "write_card"]
