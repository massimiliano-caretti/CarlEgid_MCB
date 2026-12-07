"""
Roles, not ids, of the legacy profiles: read only with storage.legacy_persons on (the rollback;
engine/core/persons.py configure). Each user account had exactly ONE reference profile (role "main" in its
person.json) and any number of secondary ones (role "friend"). The framework's own profile was the reference profile
of its OWNER (the admin account), the second one one of the owner's secondary profiles; persons.configure binds
persons.MAIN / persons.FRIEND to them at start. The ids of the first installation (engine/core/legacy_ids.py) stay the
DEFAULT ids (a fresh installation, the legacy layout, back-compat imports).

    owner_of_framework(data_dir, owner)   the admin account given at start, else the owner written in the default
                                          reference profile's card, else the one owner of every reference profile
    resolve(data_dir, owner, friend)      (main id, friend id) for that owner; the defaults when it has none
"""

from __future__ import annotations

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
    """The account whose reference person is the framework's own profile ("" when none is known)."""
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
    """(the owner's reference profile, the second one): the second kept when still one of the owner's secondary
    profiles, else the oldest secondary one; the defaults where nothing is known (a fresh or legacy installation, a
    bare test folder)."""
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
    # the second profile may have no owner yet (one made before 2026-11-06): kept as it was
    return main, friend if friend in cards and not cards[friend][1].owner else DEFAULT_FRIEND


__all__ = ["DEFAULT_FRIEND", "DEFAULT_MAIN", "FRIEND_ROLE", "MAIN_ROLE", "admin_account", "owner_of_framework", "resolve"]
