"""
The legacy profiles of THIS installation that the code needs before it reads a card, never written in the code.

CarlEgid has no persons: only the Entity, named CarlEgid. With storage.legacy_persons off (the default) nothing below
is read: the default cards are the Entity's (ENTITY: id "main_person", name "CarlEgid", no body, no studies) and the
placeholder second profile's, whatever the environment, the local settings or the data folder hold; FOUND is "entity".
storage.legacy_persons: true (the rollback to the legacy profiles) reads them exactly as before:

A legacy profile (name, surname, id, studies) belongs to its user, not to CarlEgid: it lives in its card,
data/accounts/<user>/<Name>_<date>/person.json (Synthetic_Person/ until 2026-12: engine/core/accounts_folder.py).
The first installations, though, wrote two person ids into their folders, logs, talk records and settings (the
legacy layout, engine/core/persons.py: the default ids, the second profile's old settings section named by its id).
Those ids and the default cards are READ, at import, from local sources only, in this order:

    1. CARLEGID_LEGACY_PERSONS     a JSON file {"main": <card>, "friend": <card>}
    2. the local settings          config/settings.local.yaml (never exported), section `legacy_persons:` with the
                                   same two cards: for an installation of the legacy layout that has no card yet
    3. the cards under <data>/accounts   the oldest card by birth is the main default, the oldest other
                                   one (its own user's first) the second profile: born first, they stay first for good
    4. neutral placeholders        a fresh installation with no profile yet: ids "main_person" / "friend_person",
                                   generic cards

    MAIN_ID / FRIEND_ID        the default ids
    MAIN_CARD / FRIEND_CARD    the default cards (the keys of persons.DEFAULTS; no birth, no owner)
    MAIN_NAME / FRIEND_NAME    their first names
    FOUND                      where they came from: "entity" (the switch off), "env", "local", "cards" or
                               "placeholder"
    ENABLED                    storage.legacy_persons as read at import (enabled_in)
    migrate_settings(raw)      one configuration file's mapping with the second profile's legacy section under
                               `friend:`
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from engine.core import accounts_folder, yaml_fast

PROJECT_ROOT = Path(__file__).resolve().parents[2]   # as engine/core/settings/config_files.py (not imported: it
                                                    # imports this module, and the settings package would cycle)

ENV = "CARLEGID_LEGACY_PERSONS"
LOCAL_SECTION = "legacy_persons"                 # settings.local.yaml: {main: <card>, friend: <card>}
SWITCH = ("storage", "legacy_persons")           # storage.legacy_persons: the legacy profiles read (rollback), off
CARD_KEYS = ("id", "role", "first_name", "last_name", "gender", "formerly", "height_cm", "human_age", "build",
             "background", "profile")                 # profile: a legacy written profile (a mapping kept as read)
PLACEHOLDERS = {
    "main": {"id": "main_person", "role": "main", "first_name": "CarlEgid", "last_name": "", "gender": "feminine",
             "formerly": []},
    "friend": {"id": "friend_person", "role": "friend", "first_name": "Friend", "last_name": "", "gender": "feminine",
               "formerly": []},
}
# the Entity's card: its name, no body, no studies, no voice; its grammatical gender stays the one of before (own_gender
# reads it; the owner's choice of how CarlEgid speaks of itself is assistant_identity.json, gender_choice.py)
ENTITY = PLACEHOLDERS["main"]


def enabled_in(versioned: object, local: object = None) -> bool:
    """storage.legacy_persons of one configuration (the local overlay wins): True only when set to true."""
    section, key = SWITCH
    for raw in (local, versioned):
        storage = raw.get(section) if isinstance(raw, dict) else None
        if isinstance(storage, dict) and key in storage:
            return storage[key] is True
    return False


def _card(card: object, role: str) -> dict | None:
    """The default card of `role` from a person.json-like mapping (None without an id)."""
    if not isinstance(card, dict) or not str(card.get("id") or "").strip():
        return None
    found = {key: card[key] for key in CARD_KEYS if key in card}
    found["role"] = role
    return found


def _pair(value: object) -> tuple[dict, dict] | None:
    if not isinstance(value, dict):
        return None
    main, friend = _card(value.get("main"), "main"), _card(value.get("friend"), "friend")
    return (main, friend) if main and friend else None


def _yaml(path: Path) -> dict:
    try:
        found = yaml_fast.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _local() -> tuple[dict, Path, bool]:
    """(the local section, the data folder, storage.legacy_persons) of the configuration the engine reads
    (CARLEGID_CONFIG or the default)."""
    config = Path(os.environ.get("CARLEGID_CONFIG") or PROJECT_ROOT / "config" / "settings.yaml")
    overlay = os.environ.get("CARLEGID_LOCAL_CONFIG")
    local_path = Path(os.path.expanduser(overlay)) if overlay else config.with_name(f"{config.stem}.local{config.suffix}")
    versioned, local = _yaml(config), _yaml(local_path)
    data = ((local.get("paths") or {}).get("data_dir") or (versioned.get("paths") or {}).get("data_dir") or "data")
    data_dir = Path(os.path.expanduser(str(data)))
    return (local.get(LOCAL_SECTION) or {}, data_dir if data_dir.is_absolute() else (PROJECT_ROOT / data_dir).resolve(),
            enabled_in(versioned, local))


def _from_cards(data: Path) -> tuple[dict, dict] | None:
    """The two oldest cards of the data folder: the first born is the main default, then its user's next one."""
    cards = []
    root = accounts_folder.root(data)             # read at import, maybe before the start renamed the old folder
    for path in [*root.glob("*/person.json"), *root.glob("*/*/person.json")]:
        try:
            card = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(card, dict) and str(card.get("id") or "").strip():
            # born the same day (a new installation's two default profiles, its owner's first one): a main card
            # first, then the earlier made, never the folder's name alone (the second profile became the main default)
            cards.append((str(card.get("born") or "9999"), card.get("role") != "main", str(card.get("created_at") or ""),
                          path.parent.name, card))
    if len(cards) < 2:
        return None
    cards.sort(key=lambda item: item[:4])
    main = cards[0][-1]
    others = [item[-1] for item in cards[1:] if item[-1].get("id") != main.get("id")]
    if not others:
        return None
    friend = next((card for card in others if card.get("owner") == main.get("owner")), others[0])
    return _card(main, "main"), _card(friend, "friend")


def _resolve() -> tuple[dict, dict, str]:
    local, data, enabled = _local()
    if not enabled:                              # the Entity: no card, setting or variable of a person is read
        return dict(ENTITY), dict(PLACEHOLDERS["friend"]), "entity"
    path = os.environ.get(ENV)
    if path:
        try:
            pair = _pair(json.loads(Path(path).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pair = None
        if pair:
            return (*pair, "env")
    pair = _pair(local)
    if pair:
        return (*pair, "local")
    pair = _from_cards(data)
    if pair:
        return (*pair, "cards")
    return dict(PLACEHOLDERS["main"]), dict(PLACEHOLDERS["friend"]), "placeholder"


MAIN_CARD, FRIEND_CARD, FOUND = _resolve()
ENABLED = FOUND != "entity"
MAIN_ID, FRIEND_ID = str(MAIN_CARD["id"]), str(FRIEND_CARD["id"])
MAIN_NAME, FRIEND_NAME = str(MAIN_CARD.get("first_name") or MAIN_ID), str(FRIEND_CARD.get("first_name") or FRIEND_ID)
FRIEND_SECTION = FRIEND_ID                       # the second profile's legacy settings section: its id
FRIEND_KEYS = {f"{FRIEND_ID}_calls": "friend_calls", f"{FRIEND_ID}_turns": "friend_turns"}   # its legacy keys


def migrate_settings(raw: dict | None) -> dict:
    """
    One configuration file's mapping (settings.yaml or its local overlay, BEFORE they are merged) with the second
    profile's legacy section folded into `friend:` and its legacy keys renamed; the `legacy_persons` section (read
    above) removed. Within one file the new name wins; the overlay still wins over the defaults, each migrated on its
    own. Only with storage.legacy_persons on (engine/core/settings/config_files.py); off, the retired sections are
    dropped instead (engine/core/settings/retired.py).
    """
    if not isinstance(raw, dict):
        return {}
    out = {key: value for key, value in raw.items() if key != LOCAL_SECTION}
    if FRIEND_SECTION == "friend" or FRIEND_SECTION not in out:
        return out
    legacy = out.pop(FRIEND_SECTION) or {}
    current = out.get("friend") or {}
    if not isinstance(legacy, dict) or not isinstance(current, dict):
        out["friend"] = current or legacy
        return out
    renamed = {FRIEND_KEYS.get(key, key): value for key, value in legacy.items()}
    renamed.update({FRIEND_KEYS.get(key, key): value for key, value in current.items()})
    out["friend"] = renamed
    return out


__all__ = ["ENABLED", "ENTITY", "ENV", "FOUND", "FRIEND_CARD", "FRIEND_ID", "FRIEND_KEYS", "FRIEND_NAME", "FRIEND_SECTION", "MAIN_CARD",
           "MAIN_ID", "MAIN_NAME", "PLACEHOLDERS", "SWITCH", "enabled_in", "migrate_settings"]
