"""
A profile folder as an earlier layout left it in a data folder (engine/core/persons.py only finds such folders, it
never writes one): <data>/accounts/<user folder>/<First>_<Last>_<born>/person.json and its empty parts.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from engine.core import accounts_folder
from engine.core.persons import IDENTITY_FILE, Person

PARTS = ("identity", "mind", "memories", "conversations", "relationships", "works", "body", "health/records",
         "medical_record", "logs")


def write_card(data_dir: Path, person: Person, user_folder: str = "") -> Path:
    """The profile's folder (under its account's folder when given, else directly under accounts/) with its card."""
    root = accounts_folder.root(data_dir)
    folder = (root / user_folder if user_folder else root) / f"{person.first_name}_{person.last_name}_{person.born}"
    if (folder / IDENTITY_FILE).exists():
        raise FileExistsError(f"{folder} already holds a card")
    for part in PARTS:
        (folder / part).mkdir(parents=True, exist_ok=True)
    card = {**dataclasses.asdict(person), "formerly": list(person.formerly)}
    (folder / IDENTITY_FILE).write_text(json.dumps(card, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return folder


__all__ = ["write_card"]
