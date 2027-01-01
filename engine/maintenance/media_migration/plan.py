"""
Where each file goes (inside its owner's media folder, engine/storage/media_home.py):

    workspace / files    <home>/media/workspace|files/<chat id>/<its path>      (as the engine now writes them)
    artifacts            <home>/media/artifacts/<artifact id>/<its path>
    voices               <home>/media/voices/<user id or folder>/<its path>
    avatar               <home>/media/avatar/<its path>                          (an earlier version's companion pictures)
    cache                CarlEgid's media/cache/<cache name>/<its path> (the slice viewer's: its chat's home)
    cameras, garmin...   <home>/media/<the feature's folder>[/<user or chat>]/<its path>   (sources.PLACES)
    proposals, test_runs <home>/media/proposals|test_runs/<its path>
    comfyui              <home>/media/comfyui/<input|output>/<its path>
    stray                <home>/media/stray/<its path below data/>               listed only: its feature reads it
    unattributed         CarlEgid's media/unattributed/<kind>/<key>/<its path>

Never over another file: a destination taken by the same content makes the move a "duplicate" (the source goes to
the Trash after its content is checked once more); taken by another content, the next free name (name__2.ext...).
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path

from engine.core import persons
from engine.maintenance.media_migration.attribution import UNATTRIBUTED, Attribution
from engine.maintenance.media_migration.evidence import sha256
from engine.maintenance.media_migration.sources import PLACES, Source
from engine.storage import media_home

MOVE, DUPLICATE, LISTED = "move", "duplicate", "listed"


@dataclass(frozen=True)
class Entry:
    old: str
    new: str
    kind: str
    owner: str                   # "person:<id>", "account:<user id>", "system", "unattributed"
    home: str                    # the destination home, relative to the data folder
    source: str                  # the attribution's evidence
    size: int
    sha256: str
    action: str

    def as_dict(self) -> dict:
        return asdict(self)


def home_of(data_dir: Path, owner: tuple[str, str]) -> Path:
    if owner[0] == "account":
        from engine.storage import media_accounts

        return media_accounts.home(data_dir, owner[1]) or media_home.system_home(data_dir)
    if owner[0] == "person":
        found = media_home.person_home(data_dir, owner[1])
        if found is not None:
            return found
    return media_home.system_home(data_dir)


def _relative(source: Source) -> Path:
    kind, key, rest = source.kind, source.key, source.relative
    return {
        "workspace": Path("workspace") / key / rest, "files": Path("files") / key / rest,
        "artifacts": Path("artifacts") / key / rest, "voices": Path("voices") / key / rest,
        "avatar": Path("avatar") / rest, "cache": Path("cache") / key / rest,
        "comfyui": Path("comfyui") / key / rest,
        "stray": Path("stray") / rest, "proposals": Path("proposals") / rest, "test_runs": Path("test_runs") / rest,
        **{place_kind: Path(below) / (key if keyed else "") / rest for place_kind, below, keyed in PLACES.values()},
    }[kind]


def _system_only(source: Source) -> bool:
    """A regenerable cache of CarlEgid's (not the slice viewer's, which holds a chat's images)."""
    return source.kind == "cache" and source.key != "medimaging"


def destination(source: Source, attribution: Attribution, data_dir: Path) -> Path:
    data_dir = Path(data_dir)
    if attribution.owner == UNATTRIBUTED:
        system = media_home.system_home(data_dir)
        return media_home.media_of(system) / "unattributed" / source.kind / (source.key or "_") / source.relative
    home = media_home.system_home(data_dir) if _system_only(source) else home_of(data_dir, attribution.owner)
    return media_home.media_of(home) / _relative(source)


def _free(target: Path, taken: set[str]) -> Path:
    candidate, number = target, 2
    while os.path.lexists(candidate) or str(candidate) in taken:
        candidate = target.with_name(f"{target.stem}__{number}{target.suffix}")
        number += 1
    return candidate


def entry(source: Source, attribution: Attribution, digest: str, data_dir: Path, taken: dict[str, str]) -> Entry:
    """One planned move; `taken`: destination -> sha256 of the moves planned so far (updated)."""
    data_dir = Path(data_dir)
    target = destination(source, attribution, data_dir)
    action = LISTED if source.kind == "stray" else MOVE
    planned = taken.get(str(target))
    if planned == digest or (planned is None and target.is_file() and sha256(target) == digest):
        action = DUPLICATE if action == MOVE else action
    elif os.path.lexists(target) or planned is not None:
        target = _free(target, set(taken))
    taken[str(target)] = digest
    owner = attribution.owner
    label = f"{owner[0]}:{owner[1]}" if owner[0] in ("person", "account") else owner[0]
    home = home_of(data_dir, owner) if owner != UNATTRIBUTED else media_home.system_home(data_dir)
    if _system_only(source):
        home = media_home.system_home(data_dir)
    return Entry(str(source.path), str(target), source.kind, label, str(home.relative_to(data_dir)), attribution.source,
                 source.path.stat().st_size, digest, action)


def person_label(data_dir: Path, owner: str) -> str:
    """A readable name of an owner for the list (the profile's name from its person.json, the account's folder)."""
    if owner.startswith("account:"):
        from engine.storage import media_accounts

        found = media_accounts.home(Path(data_dir), owner.split(":", 1)[1])
        return f"account {found.name if found else owner.split(':', 1)[1]}"
    if owner.startswith("person:"):
        person_id = owner.split(":", 1)[1]
        folder = persons.folders(Path(data_dir)).get(person_id)
        return persons.identity(folder, person_id).full_name if folder else person_id
    return {"system": "CarlEgid (system)", "unattributed": "unattributed (CarlEgid's media/unattributed)"}.get(owner, owner)


__all__ = ["DUPLICATE", "Entry", "LISTED", "MOVE", "destination", "entry", "home_of", "person_label"]
