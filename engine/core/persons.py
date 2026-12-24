"""
The Entity, CarlEgid, and the profile folders an earlier layout may have left in the data folder (read only, to find
their files).

CarlEgid has only the Entity, named CarlEgid, whose data are the data folder itself (<data>/memory,
<data>/chat_history.sqlite3, <data>/assistant_identity.json): name() is "CarlEgid", known_names() / everyone() hold
the Entity only, person_dir() of the Entity is the data folder, and nothing here creates or moves a folder. The
rollback to the earlier profiles (storage.legacy_persons) is retired: the key still loads and nothing reads it.

An earlier layout kept a profile in ONE folder of a user account, with its card (person.json):

    <data>/accounts/<user folder>/<profile folder>/
        person.json        the card (id, role, names, date, grammatical gender)
        ...                the profile's stores (memories/, conversations/...)

Those folders are still found (folders(), identity(), layout()) so their files are not lost: the media homes
(engine/storage/media_home.py), the voices (engine/assistant/speech/voice_store.py) and the media migration
(engine/maintenance/media_migration) read them; nothing writes a card. A profile of before 2026-11-06 sits directly
under accounts/ (folders() reads both levels). The accounts' folder and an account folder's name belong to
engine/core/accounts_folder.py.
"""

from __future__ import annotations

import dataclasses
import json
from contextvars import ContextVar
from pathlib import Path

from engine.core import accounts_folder

IDENTITY_FILE = "person.json"
MAIN = "main_person"                    # the Entity's reference id (the id of the earlier layout's default profile)
NAME = "CarlEgid"


@dataclasses.dataclass(frozen=True)
class Person:
    """A card: the Entity's, or one an earlier layout left (only these fields are read)."""
    id: str
    role: str
    first_name: str
    last_name: str
    born: str = ""                       # YYYY-MM-DD, the day of the profile's first recorded event
    gender: str = "feminine"
    formerly: tuple[str, ...] = ()
    owner: str = ""                      # the user account the profile belonged to; "" = none

    @property
    def name(self) -> str:
        return self.first_name

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @classmethod
    def from_dict(cls, data: dict) -> Person:
        known = {field.name for field in dataclasses.fields(cls)}
        values = {key: value for key, value in data.items() if key in known}
        values["formerly"] = tuple(values.get("formerly") or ())
        return cls(**values)


# the Entity: its name, no body, no studies, no voice; its grammatical gender stays the one of before (own_gender reads
# it; the owner's choice of how CarlEgid speaks of itself is assistant_identity.json, gender_choice.py)
ENTITY = Person(MAIN, "main", NAME, "")


def name() -> str:
    """The Entity's name."""
    return ENTITY.name


def known_names() -> tuple[str, ...]:
    """Every name the Entity answers to: ("CarlEgid",)."""
    return (ENTITY.name,)


def everyone() -> list[Person]:
    """Who must never be taken for someone of a user's own life (engine/memory/person_memories.py): the Entity."""
    return [ENTITY]


# -- the folders an earlier layout left ------------------------------------------------------------------------------

# folders() is asked many times a turn (media_home): the folders are listed every time (a few directory reads), each
# person.json is read again only when it changed (path, mtime, size): its id is what is kept
_IDS: dict[str, tuple[int, int, str]] = {}


def _candidates(root: Path) -> list[Path]:
    """The profile folders under root, at the user level (<root>/<user>/<profile>) first, then at the level of before
    (<root>/<profile>)."""
    try:
        top = sorted(entry for entry in root.iterdir() if entry.is_dir())
    except OSError:
        return []
    users, before = [], []
    for entry in top:
        if (entry / IDENTITY_FILE).is_file():
            before.append(entry)                           # a profile still at the level of before
            continue
        try:
            users += sorted(child for child in entry.iterdir() if (child / IDENTITY_FILE).is_file())
        except OSError:
            continue
    return users + before


def _id_of(folder: Path) -> str | None:
    identity_file = folder / IDENTITY_FILE
    try:
        stat = identity_file.stat()
        kept = _IDS.get(str(identity_file))
        if kept is not None and kept[:2] == (stat.st_mtime_ns, stat.st_size):
            return kept[2]
        person_id = str(json.loads(identity_file.read_text(encoding="utf-8"))["id"])
    except (ValueError, KeyError, OSError):
        return None
    _IDS[str(identity_file)] = (stat.st_mtime_ns, stat.st_size, person_id)
    return person_id


def folders(data_dir: Path) -> dict[str, Path]:
    """id -> folder of every profile whose folder holds a person.json: under its account's folder
    (<data>/accounts/<user>/<First_Last_date>) or directly under accounts/; a profile at both levels (a move
    interrupted) is the one under its account."""
    found: dict[str, Path] = {}
    for folder in _candidates(accounts_folder.root(data_dir)):
        person_id = _id_of(folder)
        if person_id is not None:
            found.setdefault(person_id, folder)
    return found


def person_dir(data_dir: Path, person_id: str, configured: str | Path = "") -> Path:
    """Where the stores of `person_id` are: the configured folder, else the data folder itself for the Entity
    (another id: <data>/<its id>, the earlier layout's place)."""
    if str(configured or "").strip():
        return Path(configured).expanduser()
    return Path(data_dir) if person_id == MAIN else Path(data_dir) / person_id


def identity(folder: Path, person_id: str) -> Person:
    """The card of the profile in `folder` (its person.json; a bare card named by its id when it cannot be read)."""
    path = Path(folder) / IDENTITY_FILE
    if path.is_file():
        try:
            return Person.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (ValueError, TypeError, OSError):
            pass
    return ENTITY if person_id == MAIN else Person(person_id, "friend", person_id, "")


@dataclasses.dataclass(frozen=True)
class Layout:
    """Where the stores of a folder are: a profile folder's own places (with its person.json), else the data folder's
    (`legacy`: the Entity's places)."""
    root: Path
    person_id: str
    legacy: bool

    def _pick(self, new: str, old: str) -> Path:
        return self.root / (old if self.legacy else new)

    @property
    def identity_file(self) -> Path:
        return self.root / IDENTITY_FILE

    @property
    def memories_dir(self) -> Path:
        return self._pick("memories", "memory")

    @property
    def conversations_file(self) -> Path:
        """The conversations (the data folder's: chat_history.sqlite3, the database's own file)."""
        return self._pick("conversations/conversations.sqlite3", "chat_history.sqlite3")


def layout(folder: Path, person_id: str) -> Layout:
    folder = Path(folder)
    return Layout(folder, person_id, legacy=not (folder / IDENTITY_FILE).is_file())


def of(paths, person_id: str | None = None) -> Layout:
    """The layout of the folder a PathSettings serves (paths.person_dir, else the data folder for the Entity)."""
    who = person_id or getattr(paths, "person_id", MAIN)
    folder = getattr(paths, "person_dir", None) if who == getattr(paths, "person_id", MAIN) else None
    return layout(Path(folder) if folder else person_dir(paths.data_dir, who), who)


# -- the work of a turn ------------------------------------------------------------------------------------------------

# set for each chat turn (a ContextVar: each turn its own): media_home files the turn's work in the home of MAIN when
# an earlier layout left a profile folder of that id, CarlEgid's own home otherwise; None outside a turn (a check, a
# system tool: CarlEgid's own work)
_SPEAKER: ContextVar[str | None] = ContextVar("carlegid_speaker", default=None)


def speak_as(person_id: str | None) -> None:
    _SPEAKER.set(person_id or None)


def speaking() -> str | None:
    """The id a turn or task works as, None when none was set (CarlEgid's own work: a check, a system tool)."""
    return _SPEAKER.get()


__all__ = ["ENTITY", "IDENTITY_FILE", "Layout", "MAIN", "NAME", "Person", "everyone", "folders", "identity",
           "known_names", "layout", "name", "of", "person_dir", "speak_as", "speaking"]
