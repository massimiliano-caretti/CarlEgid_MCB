"""
The legacy person profiles (person.json cards) and the one place that knows where everything of a profile is kept.

CarlEgid has no persons: only the Entity, named CarlEgid, whose data are the data folder itself (the legacy layout
below: <data>/memory, <data>/chat_history.sqlite3, <data>/assistant_identity.json). With storage.legacy_persons off
(the default, legacy() False) configure() binds the Entity and reads no card: name() is "CarlEgid", person() has no
body or studies, known_names() / everyone() hold the Entity only, main_of() is None, person_dir() is always the
legacy place, and nothing is created or moved in the data folder. storage.legacy_persons: true (the rollback) reads
the profiles as described below. The names of this module stay as thin shims for their callers.

The profiles of the earlier layout: the MAIN one (the user's reference profile) and the friend. Their names are the users' data (person.json),
never the code's (engine/core/legacy_ids.py keeps the ids of the first installation). A person is ONE folder that
holds everything that is hers, so a person is saved, moved or restored by copying that folder. Persons belong to
users (the owner, 2026-11-06): each user's persons are in a folder of his own, named by user_folder_name (his username and the start of his id):

    <data>/accounts/<username>_<id start>/<First>_<Last>_<YYYY-MM-DD of birth>/
        person.json        who she is: id, role, name, surname, birth, gender, former names
        identity/          her self image (self_image/), her grammatical gender (gender.json)
        mind/              her self: the personality store (personality.sqlite3) with every theory of her mind
        memories/          her long-term memories (one Markdown file each, MEMORY.md, INSTRUCTIONS.md, users/)
        conversations/     her conversations with the people she talks to (conversations.sqlite3)
        relationships/     her side of the talks with another profile (talks_with_<id>.sqlite3)
        works/             what she made: music, poems, drawings (the gallery)
        works_archive/     the works dropped from her bounded gallery, each with its record (never deleted)
        body/              the devices of her real body (devices.json)
        health/            her clinical record (records/: one checkup each, Medical_Synthetic_Person)
        logs/              what her process wrote (a friend's <id>.log, stderr.log)

The accounts' folder is named in engine/core/accounts_folder.py (Synthetic_Person until 2026-12, renamed at the start;
persons_root() follows it). A person not yet under her user's folder (an installation of before 2026-11-06, the first
persons before any account) is directly under it: folders() reads both levels. Before that folder exists (the layout
of before 2026-11-05, and every test that builds a bare data folder) the same names resolve to the LEGACY places
(<data>/personality/..., <data>/memory, <data>/<friend id>/...); nothing here moves them. Every module asks layout()
for a person's path; tests/unit/core/test_persons.py fails on a person path built anywhere else.
"""

from __future__ import annotations

from contextvars import ContextVar

import dataclasses
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Callable
from engine.core import accounts_folder, legacy_ids
from engine.core.service_views import SettingsView

ROOT = accounts_folder.NAME              # <data>/accounts (engine/core/accounts_folder.py)
IDENTITY_FILE = "person.json"
# the DEFAULT ids (a fresh installation, the legacy layout); configure() binds MAIN / FRIEND to the framework owner's
# reference person and her friend by their ROLES (engine/core/person_roles.py), so `persons.MAIN` follows his choice
DEFAULT_MAIN, DEFAULT_FRIEND = legacy_ids.MAIN_ID, legacy_ids.FRIEND_ID
MAIN, FRIEND = DEFAULT_MAIN, DEFAULT_FRIEND
# storage.legacy_persons: as read at import (legacy_ids), then as configure() is told by the engine's settings
_LEGACY = legacy_ids.ENABLED
# the default cards: this installation's own (engine/core/legacy_ids.py reads them from local data), generic ones on
# a fresh installation; a person's name, body and studies are her user's, never the code's
DEFAULTS = {MAIN: dict(legacy_ids.MAIN_CARD), FRIEND: dict(legacy_ids.FRIEND_CARD)}


@dataclasses.dataclass(frozen=True)
class Person:
    id: str
    role: str
    first_name: str
    last_name: str
    born: str = ""                       # YYYY-MM-DD, the day of her first recorded event
    gender: str = "feminine"
    formerly: tuple[str, ...] = ()
    height_cm: int = 0                   # her body, as her owner tells it (2026-11-11)
    build: str = ""                      # her figure, in words
    # The owner, 2026-11-06 (a person created from the interface): the age she feels as a human, which is not her age
    # since birth (born, created_at: the day and moment she was made); her temperament at birth (traits.CHOICES), her
    # language, the words that wake her. 0 / "" / () = not chosen (the persons of before)
    human_age: int = 0
    created_at: str = ""                 # ISO date and time of her creation (the moment, not only the day)
    temperament: tuple[str, ...] = ()
    language: str = ""
    wake_word: str = ""
    owner: str = ""                      # the user account she belongs to (the owner, 2026-11-06); "" = none yet
    # Her reading voice (the owner, 2026-11-09: the main person speaks with a feminine Chatterbox voice): a ready voice name
    # ("paola", "sara") or "saved:<name>", a voice saved with consent by her user; "" = the default reading voice
    voice: str = ""
    background: tuple[str, ...] = ()     # her studies and skills, as her owner tells them (her card)
    # a friend's written profile (friend_personality/persona.py: her prompts, introductions, work, loves); None = none,
    # and then not written back; left out of equality and hashing (a mapping)
    profile: dict | None = dataclasses.field(default=None, compare=False)

    @property
    def name(self) -> str:
        return self.first_name

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def appearance(self) -> str:
        """Her body in words ("170 cm tall, with <her figure>"; "" when none is known)."""
        parts = ([f"{self.height_cm} cm tall"] if self.height_cm else []) + ([f"with {self.build}"] if self.build else [])
        return ", ".join(parts)

    @property
    def folder_name(self) -> str:
        return f"{self.first_name}_{self.last_name}_{self.born or date.today().isoformat()}"

    @property
    def body(self) -> str:
        """Who she is in the body she pictures: "a woman of 40, 170 cm tall, with <her figure>" (gender, human age,
        appearance; "" when none of them is known)."""
        who = {"feminine": "a woman", "masculine": "a man"}.get(self.gender, "a person")
        age = f" of {self.human_age}" if self.human_age else ""
        looks = self.appearance
        if not (age or looks):
            return ""
        return f"{who}{age}" + ((", " if age else " ") + looks if looks else "")   # the main person's line of before: word for word

    def to_dict(self) -> dict:
        found = {**dataclasses.asdict(self), "formerly": list(self.formerly), "temperament": list(self.temperament),
                 "background": list(self.background)}
        if self.profile is None:
            found.pop("profile")
        return found

    @classmethod
    def from_dict(cls, data: dict) -> Person:
        known = {field.name for field in dataclasses.fields(cls)}
        values = {key: value for key, value in data.items() if key in known}
        values["formerly"] = tuple(values.get("formerly") or ())
        values["temperament"] = tuple(values.get("temperament") or ())
        values["background"] = tuple(values.get("background") or ())
        return cls(**values)


# the Entity (legacy_ids.ENTITY): its name, no body, no studies, no voice; the reference id of the legacy layout
ENTITY = Person.from_dict({**legacy_ids.ENTITY, "id": DEFAULT_MAIN})


def legacy() -> bool:
    """storage.legacy_persons: the legacy profiles are read (True), else only the Entity."""
    return _LEGACY


def default(person_id: str) -> Person:
    return Person.from_dict(DEFAULTS.get(person_id) or {"id": person_id, "role": "friend", "first_name": person_id,
                                                        "last_name": ""})


def persons_root(data_dir: Path) -> Path:
    """<data>/accounts, or its old name while only that is there (accounts_folder.root: the rollback reading)."""
    return accounts_folder.root(data_dir)


USER_ID_CHARS = 8                       # the account id's start in its folder's name: unique, readable


def user_folder_name(username: str, user_id: str) -> str:
    """The folder of a user's persons under accounts/: "<username>_<id start>" (e.g. alex.example_00000000).
    The id makes it unique and stable (a display name never enters it; a renamed account keeps its folder: persons
    are found by their person.json, never by the folder's name); the username keeps it readable."""
    readable = re.sub(r"[^A-Za-z0-9._-]+", "_", str(username or "").strip()).strip("._-")[:40] or "user"
    return f"{readable}_{re.sub(r'[^A-Za-z0-9]', '', str(user_id or ''))[:USER_ID_CHARS] or 'none'}"


# folders() is asked many times a turn (person_dir, of_runtime, the API): the folders are listed every time (a few
# directory reads: a person added, moved or removed is seen at once), each person.json is read again only when it
# changed (path, mtime, size): its id is what is kept
_IDS: dict[str, tuple[int, int, str]] = {}


def _candidates(root: Path) -> list[Path]:
    """The person folders under root, at the user level (<root>/<user>/<person>) first, then at the level of before
    (<root>/<person>)."""
    try:
        top = sorted(entry for entry in root.iterdir() if entry.is_dir())
    except OSError:
        return []
    users, before = [], []
    for entry in top:
        if (entry / IDENTITY_FILE).is_file():
            before.append(entry)                           # a person still at the level of before
            continue
        try:
            users += sorted(child for child in entry.iterdir() if (child / IDENTITY_FILE).is_file())
        except OSError:
            continue
    return users + before


def _id_of(folder: Path) -> str | None:
    identity = folder / IDENTITY_FILE
    try:
        stat = identity.stat()
        kept = _IDS.get(str(identity))
        if kept is not None and kept[:2] == (stat.st_mtime_ns, stat.st_size):
            return kept[2]
        person_id = str(json.loads(identity.read_text(encoding="utf-8"))["id"])
    except (ValueError, KeyError, OSError):
        return None
    _IDS[str(identity)] = (stat.st_mtime_ns, stat.st_size, person_id)
    return person_id


def folders(data_dir: Path) -> dict[str, Path]:
    """id -> folder of every person whose folder holds a person.json (none before the move): under her user's folder
    (<data>/accounts/<user>/<First_Last_date>) or, before move-to-users, directly under accounts/; a
    person at both levels (a move interrupted) is the one under her user."""
    found: dict[str, Path] = {}
    for folder in _candidates(persons_root(data_dir)):
        person_id = _id_of(folder)
        if person_id is not None:
            found.setdefault(person_id, folder)
    return found


def person_dir(data_dir: Path, person_id: str, configured: str | Path = "") -> Path:
    """The folder of a person: hers under accounts/ once moved, else the legacy one (the main person's legacy
    folder is the data folder itself, her friend's <data>/<her id> or friend.data_dir). Only the legacy one with
    storage.legacy_persons off."""
    moved = folders(data_dir).get(person_id) if _LEGACY else None
    if moved is not None:
        return moved
    if str(configured or "").strip():
        return Path(configured).expanduser()
    return Path(data_dir) if person_id == DEFAULT_MAIN else Path(data_dir) / person_id


def identity(folder: Path, person_id: str) -> Person:
    """Who lives in `folder` (her person.json; the defaults before the move)."""
    path = Path(folder) / IDENTITY_FILE
    if path.is_file():
        try:
            return Person.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (ValueError, TypeError, OSError):
            pass
    return default(person_id)


@dataclasses.dataclass(frozen=True)
class Layout:
    """Where each part of one person is (see the module docstring); `legacy` = the places of before the move."""
    root: Path
    person_id: str
    legacy: bool

    def _pick(self, new: str, old: str) -> Path:
        return self.root / (old if self.legacy else new)

    @property
    def identity_file(self) -> Path:
        return self.root / IDENTITY_FILE

    @property
    def mind_dir(self) -> Path:
        return self._pick("mind", "personality")

    @property
    def mind_store(self) -> Path:
        return self.mind_dir / "personality.sqlite3"

    @property
    def self_image_dir(self) -> Path:
        return self._pick("identity/self_image", "personality/self_image")

    @property
    def gender_file(self) -> Path:
        return self._pick("identity/gender.json", "assistant_identity.json")

    @property
    def works_dir(self) -> Path:
        return self._pick("works", "personality/gallery")

    @property
    def works_archive_dir(self) -> Path:
        """The works dropped from her bounded gallery: their files and <id>.json record (art_media.archive)."""
        return self._pick("works_archive", "personality/gallery_archive")

    @property
    def questionnaire_file(self) -> Path:
        return self._pick("mind/dependency_questionnaire.json", "personality/dependency_questionnaire.json")

    @property
    def memories_dir(self) -> Path:
        return self._pick("memories", "memory")

    @property
    def conversations_file(self) -> Path:
        """Her conversations (legacy: inside the framework's chat_history.sqlite3, the same file)."""
        return self._pick("conversations/conversations.sqlite3", "chat_history.sqlite3")

    @property
    def relationships_dir(self) -> Path:
        return self._pick("relationships", "personality" if self.person_id == DEFAULT_MAIN else ".")

    def talks_with(self, other_id: str) -> Path:
        if not self.legacy:
            return self.root / "relationships" / f"talks_with_{other_id}.sqlite3"
        return self.root / (f"personality/{DEFAULT_FRIEND}_talks.sqlite3" if self.person_id == DEFAULT_MAIN else "talks.sqlite3")

    @property
    def body_dir(self) -> Path:
        return self._pick("body", "medical")

    @property
    def devices_file(self) -> Path:
        return self.body_dir / "devices.json"

    @property
    def records_dir(self) -> Path:
        return self.root / "health" / "records" if not self.legacy else self.root / "medical" / "records"

    @property
    def medical_record_dir(self) -> Path:
        """Her "Fascicolo Clinico" (the owner, 2026-11-06): one dated certificate per checkup, and their history."""
        return self.root / "medical_record" if not self.legacy else self.root / "medical" / "medical_record"

    @property
    def logs_dir(self) -> Path:
        return self._pick("logs", ".")

def layout(folder: Path, person_id: str) -> Layout:
    folder = Path(folder)
    return Layout(folder, person_id, legacy=not (folder / IDENTITY_FILE).is_file())


def of(paths, person_id: str | None = None) -> Layout:
    """The layout of the person a PathSettings serves (paths.person_id, or `person_id`)."""
    who = person_id or getattr(paths, "person_id", MAIN)
    folder = getattr(paths, "person_dir", None) if who == getattr(paths, "person_id", MAIN) else None
    return layout(Path(folder) if folder else person_dir(paths.data_dir, who), who)


def of_runtime(runtime) -> Layout:
    """The layout of the person a personality runtime serves (runtime.person; a bare one: the main person's legacy)."""
    found = getattr(runtime, "person", None)
    return found if isinstance(found, Layout) else layout(Path(getattr(runtime, "data_dir", None) or "."), MAIN)


SYSTEM_ROOT = "CARLEGID_SYSTEM"         # CarlEgid's own chats per user: the system, not a profile


def system_conversations_file(data_dir: Path, username: str, user_id: str) -> Path:
    """CarlEgid's chats with one user (his chat space, engine/storage/chat_spaces.py): <data>/CARLEGID_SYSTEM/<user
    folder>/conversations/conversations.sqlite3, the folder named as under accounts/; a renamed account keeps
    the folder its id already has."""
    root, wanted = Path(data_dir) / SYSTEM_ROOT, user_folder_name(username, user_id)
    try:
        kept = sorted(entry for entry in root.iterdir() if entry.is_dir()
                      and entry.name.rsplit("_", 1)[-1] == wanted.rsplit("_", 1)[-1])
    except OSError:
        kept = []
    return (kept[0] if kept else root / wanted) / "conversations" / "conversations.sqlite3"


def conversations_of(data_dir: Path) -> Path:
    """The main person's conversations file (her task store too): hers once moved, the framework's file before."""
    return layout(person_dir(Path(data_dir), MAIN), MAIN).conversations_file


def create(data_dir: Path, person: Person, user_folder: str = "") -> Path:
    """A new person's folder with her person.json and the empty parts (never overwrites one that exists): under her
    user's folder (user_folder_name) when given, else directly under accounts/ (an installation's first persons,
    before any account)."""
    folder = persons_root(data_dir) / user_folder / person.folder_name if user_folder else \
        persons_root(data_dir) / person.folder_name
    if (folder / IDENTITY_FILE).exists():
        raise FileExistsError(f"{folder} already holds a person")
    for part in ("identity", "mind", "memories", "conversations", "relationships", "works", "body", "health/records",
                 "medical_record", "logs"):
        (folder / part).mkdir(parents=True, exist_ok=True)
    (folder / IDENTITY_FILE).write_text(json.dumps(person.to_dict(), ensure_ascii=False, indent=1) + "\n",
                                        encoding="utf-8")
    return folder


# The main person's name for the texts that name her (prompts, the interface, her friend's words): set once at start
# from her person.json (configure); her default before.
_NAMES: dict[str, str] = {}
_PEOPLE: dict[str, Person] = {}


def configure(data_dir: Path, owner: str | None = None, bind: bool = True, legacy: bool | None = None) -> None:
    """`legacy`: storage.legacy_persons (None = as it is). Off: the Entity, nothing read in the data folder. On: every
    person's name and card, read from her person.json; with `bind`, MAIN / FRIEND become the framework owner's
    reference person and her friend by their roles (person_roles.resolve; `owner` = the admin account)."""
    global MAIN, FRIEND, _LEGACY
    if legacy is not None:
        _LEGACY = bool(legacy)
    if not _LEGACY:
        if bind:
            MAIN, FRIEND = DEFAULT_MAIN, DEFAULT_FRIEND
        _NAMES.clear()
        _PEOPLE.clear()
        return
    if bind:
        from engine.core import person_roles

        MAIN, FRIEND = person_roles.resolve(Path(data_dir), owner, FRIEND)
    for person_id in dict.fromkeys((MAIN, FRIEND, *folders(data_dir))):
        who = identity(person_dir(data_dir, person_id), person_id)
        _NAMES[person_id], _PEOPLE[person_id] = who.name, who


def everyone() -> list[Person]:
    """Every profile of the framework, of every user (as configured at start; the default profiles
    before): who must never be taken for someone of a user's own life (engine/memory/person_memories.py). The
    Entity only with storage.legacy_persons off."""
    if not _LEGACY:
        return [ENTITY]
    return [_PEOPLE.get(person_id) or default(person_id) for person_id in dict.fromkeys((MAIN, FRIEND, *_PEOPLE))]


def known_names() -> tuple[str, ...]:
    """The first names of every person of the framework (configured, the defaults before): a name in any case.
    ("CarlEgid",) with storage.legacy_persons off."""
    if not _LEGACY:
        return (ENTITY.name,)
    found = {**{person_id: default(person_id).name for person_id in (MAIN, FRIEND)}, **_NAMES}
    return tuple(dict.fromkeys(name for name in found.values() if name))


def person(person_id: str | None = None) -> Person:
    """Who a person is, from her person.json as configured at start (her defaults before); the reference one by
    default (MAIN read at call time: it follows the roles)."""
    person_id = person_id or MAIN
    if not _LEGACY and person_id == MAIN:
        return ENTITY
    return _PEOPLE.get(person_id) or default(person_id)


def main_of(data_dir: Path, owner: str | None) -> Person | None:
    """The reference (main) person of a user account (None for no account, one without a person yet, or with
    storage.legacy_persons off)."""
    if not owner or not _LEGACY:
        return None
    for person_id, folder in folders(data_dir).items():
        who = identity(folder, person_id)
        if who.owner == owner and who.role == "main":
            return who
    return None


# the person who speaks in THIS turn (the account's own reference person: live 2026-11-06, another account's person
# answered as the owner's): set by the chat runner for its turn task (a ContextVar: each turn its own)
_SPEAKER: ContextVar[str | None] = ContextVar("carlegid_speaker", default=None)


def serving_self(services: SettingsView) -> Any:
    """The self serving this turn: services.personality, which nothing sets any more (None)."""
    return getattr(services, "personality", None)


def speak_as(person_id: str | None) -> None:
    _SPEAKER.set(person_id or None)


def speaker() -> str:
    """The person speaking in this turn (MAIN outside a turn, or for an account without a person of its own)."""
    return _SPEAKER.get() or MAIN


def speaking() -> str | None:
    """The person a turn or her own task speaks as, None when none was set (CarlEgid's own work: a check, a system
    tool, a turn of CarlEgid's chat space): what speaker() reads before falling back to MAIN."""
    return _SPEAKER.get()


def reference() -> str:
    """The reference person a friendship is of: the person speaking, else MAIN."""
    return _SPEAKER.get() or MAIN


def speaker_of(data_dir: Path, user_id: str | None) -> str:
    """The id of the account's reference person when she is configured here (else MAIN)."""
    found = main_of(data_dir, user_id)
    return found.id if found is not None and found.id in _PEOPLE else MAIN


def name(person_id: str | None = None) -> str:
    person_id = person_id or MAIN                       # read at call time: the reference person by her role
    if not _LEGACY and person_id == MAIN:
        return ENTITY.name
    return _NAMES.get(person_id) or default(person_id).name


NAME_FIELD = "{name}"


def named(text: str, person_id: str | None = None) -> str:
    """`text` with every {name} as the person's name now (a template of a text that names her; by default the person
    speaking in this turn, MAIN outside a turn)."""
    return text.replace(NAME_FIELD, name(person_id or speaker()))


def named_constants(module: str, templates: dict) -> Callable[[str], Any]:
    """A module __getattr__ (PEP 562) serving each template (a text with {name}, or a dict of them) as a constant
    named at use time: a module keeps its old constant names importable, with the configured name in them."""
    def __getattr__(attribute: str):
        found = templates.get(attribute)
        if found is None:
            raise AttributeError(f"module {module!r} has no attribute {attribute!r}")
        return {key: named(value) for key, value in found.items()} if isinstance(found, dict) else named(found)
    return __getattr__


__all__ = ["DEFAULTS", "DEFAULT_FRIEND", "DEFAULT_MAIN", "ENTITY", "FRIEND", "IDENTITY_FILE", "MAIN", "ROOT", "Layout",
           "Person", "USER_ID_CHARS", "configure", "conversations_of", "create", "default", "everyone", "folders",
           "identity", "known_names", "layout", "legacy", "main_of", "name", "named", "named_constants", "of",
           "of_runtime", "person", "person_dir", "persons_root", "reference", "serving_self", "speak_as", "speaker",
           "speaker_of", "speaking", "user_folder_name"]
