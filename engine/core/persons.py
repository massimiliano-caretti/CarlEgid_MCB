"""
The synthetic persons living in the framework, and the one place that knows where everything of a person is kept.

CarlEgid is the framework; it hosts synthetic persons: the MAIN one (the user's reference person; the first one was
called CarlEgid like the framework until 2026-11-05) and her friend. Their names are the users' data (person.json),
never the code's (engine/core/legacy_ids.py keeps the ids of the first installation). A person is ONE folder that
holds everything that is hers, so a person is saved, moved or restored by copying that folder. Persons belong to
users (the owner, 2026-11-06): each user's persons are in a folder of his own, named by user_folder_name (his username and the start of his id):

    <data>/Synthetic_Person/<username>_<id start>/<First>_<Last>_<YYYY-MM-DD of birth>/
        person.json        who she is: id, role, name, surname, birth, gender, former names
        identity/          her self image (self_image/), her grammatical gender (gender.json)
        mind/              her self: the personality store (personality.sqlite3) with every theory of her mind
        memories/          her long-term memories (one Markdown file each, MEMORY.md, INSTRUCTIONS.md, users/)
        conversations/     her conversations with the people she talks to (conversations.sqlite3)
        relationships/     her side of the talks with another synthetic person (talks_with_<id>.sqlite3)
        works/             what she made: music, poems, drawings (the gallery)
        works_archive/     the works dropped from her bounded gallery, each with its record (never deleted)
        body/              the devices of her real body (devices.json)
        health/            her clinical record (records/: one checkup each, Medical_Synthetic_Person)
        logs/              what her process wrote (a friend's <id>.log, stderr.log)

A person not yet under her user's folder (an installation of before 2026-11-06, the first persons before any account)
is directly under Synthetic_Person: folders() reads both levels, persons_manager move-to-users moves them.
Before that folder exists (the layout of before 2026-11-05, and every test that builds a bare data folder) the same
names resolve to the LEGACY places (<data>/personality/..., <data>/memory, <data>/<friend id>/...), so nothing moves until
scripts/dev/move_synthetic_persons.py moves it. Every module asks layout() for a person's path; tests/unit/core/
test_persons.py fails on a person path built anywhere else.
"""

from __future__ import annotations

from contextvars import ContextVar

import dataclasses
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Callable
from engine.core import legacy_ids
from engine.core.service_views import SettingsView

ROOT = "Synthetic_Person"
IDENTITY_FILE = "person.json"
# the DEFAULT ids (a fresh installation, the legacy layout); configure() binds MAIN / FRIEND to the framework owner's
# reference person and her friend by their ROLES (engine/core/person_roles.py), so `persons.MAIN` follows his choice
DEFAULT_MAIN, DEFAULT_FRIEND = legacy_ids.MAIN_ID, legacy_ids.FRIEND_ID
MAIN, FRIEND = DEFAULT_MAIN, DEFAULT_FRIEND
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
    build: str = ""                      # "a figure"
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
        """Her body in words ("180 cm tall, with a figure"; "" when none is known)."""
        parts = ([f"{self.height_cm} cm tall"] if self.height_cm else []) + ([f"with {self.build}"] if self.build else [])
        return ", ".join(parts)

    @property
    def folder_name(self) -> str:
        return f"{self.first_name}_{self.last_name}_{self.born or date.today().isoformat()}"

    @property
    def body(self) -> str:
        """Who she is in the body she pictures: "a woman of 35, 180 cm tall, with a figure" (gender, human age,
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


def default(person_id: str) -> Person:
    return Person.from_dict(DEFAULTS.get(person_id) or {"id": person_id, "role": "friend", "first_name": person_id,
                                                        "last_name": ""})


def persons_root(data_dir: Path) -> Path:
    return Path(data_dir) / ROOT


USER_ID_CHARS = 8                       # the account id's start in its folder's name: unique, readable


def user_folder_name(username: str, user_id: str) -> str:
    """The folder of a user's persons under Synthetic_Person: "<username>_<id start>" (e.g. alex.example_00000000).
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
    (<data>/Synthetic_Person/<user>/<First_Last_date>) or, before move-to-users, directly under Synthetic_Person; a
    person at both levels (a move interrupted) is the one under her user."""
    found: dict[str, Path] = {}
    for folder in _candidates(persons_root(data_dir)):
        person_id = _id_of(folder)
        if person_id is not None:
            found.setdefault(person_id, folder)
    return found


def user_level(folder: Path, data_dir: Path) -> bool:
    """Her folder is under a user's folder (the plan of 2026-11-06), not directly under Synthetic_Person."""
    return Path(folder).parent != persons_root(data_dir)


def person_dir(data_dir: Path, person_id: str, configured: str | Path = "") -> Path:
    """The folder of a person: hers under Synthetic_Person once moved, else the legacy one (the main person's legacy
    folder is the data folder itself, her friend's <data>/<her id> or friend.data_dir)."""
    moved = folders(data_dir).get(person_id)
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


SYSTEM_ROOT = "CARLEGID_SYSTEM"         # CarlEgid's own chats per user: the system, not a synthetic person


def system_conversations_file(data_dir: Path, username: str, user_id: str) -> Path:
    """CarlEgid's chats with one user (his chat space, engine/storage/chat_spaces.py): <data>/CARLEGID_SYSTEM/<user
    folder>/conversations/conversations.sqlite3, the folder named as under Synthetic_Person; a renamed account keeps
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
    user's folder (user_folder_name) when given, else directly under Synthetic_Person (an installation's first persons,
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


def ensure_fresh(data_dir: Path) -> list[Path]:
    """A new installation (no person folder, none of the legacy stores): both persons' folders, born today. An
    installation of before keeps its legacy places until scripts/dev/move_synthetic_persons.py moves them."""
    data_dir = Path(data_dir)
    legacy = (data_dir / "personality", data_dir / "chat_history.sqlite3", data_dir / "memory", data_dir / FRIEND)
    if folders(data_dir) or any(path.exists() for path in legacy):
        return []
    today = date.today().isoformat()
    return [create(data_dir, dataclasses.replace(default(person_id), born=today))
            for person_id in (DEFAULT_MAIN, DEFAULT_FRIEND)]


# The main person's name for the texts that name her (prompts, the interface, her friend's words): set once at start
# from her person.json (configure); her default before.
_NAMES: dict[str, str] = {}
_LOOKS: dict[str, str] = {}
_PEOPLE: dict[str, Person] = {}
_BOUND = False                                         # the roles bound once in this process (configure, bind=True)


def bound() -> bool:
    """Whether this process bound MAIN / FRIEND to their roles already (a later call must not rebind a running self)."""
    return _BOUND


def configure(data_dir: Path, owner: str | None = None, bind: bool = True) -> None:
    """Every person's name, looks and card, read from her person.json; with `bind`, MAIN / FRIEND become the framework
    owner's reference person and her friend by their roles (person_roles.resolve; `owner` = the admin account)."""
    global MAIN, FRIEND, _BOUND
    if bind:
        from engine.core import person_roles

        MAIN, FRIEND = person_roles.resolve(Path(data_dir), owner, FRIEND)
        _BOUND = True
    for person_id in dict.fromkeys((MAIN, FRIEND, *folders(data_dir))):
        who = identity(person_dir(data_dir, person_id), person_id)
        _NAMES[person_id], _LOOKS[person_id], _PEOPLE[person_id] = who.name, who.appearance, who


def everyone() -> list[Person]:
    """Every synthetic person of the framework, of every user (as configured at start; the default persons
    before): who must never be taken for someone of a user's own life (engine/memory/person_memories.py)."""
    return [_PEOPLE.get(person_id) or default(person_id) for person_id in dict.fromkeys((MAIN, FRIEND, *_PEOPLE))]


def known_names() -> tuple[str, ...]:
    """The first names of every person of the framework (configured, the defaults before): a name in any case."""
    found = {**{person_id: default(person_id).name for person_id in (MAIN, FRIEND)}, **_NAMES}
    return tuple(dict.fromkeys(name for name in found.values() if name))


def person(person_id: str | None = None) -> Person:
    """Who a person is, from her person.json as configured at start (her defaults before); the reference one by
    default (MAIN read at call time: it follows the roles)."""
    person_id = person_id or MAIN
    return _PEOPLE.get(person_id) or default(person_id)


def main_of(data_dir: Path, owner: str | None) -> Person | None:
    """The reference (main) person of a user account (None for no account, or one without a person yet)."""
    if not owner:
        return None
    for person_id, folder in folders(data_dir).items():
        who = identity(folder, person_id)
        if who.owner == owner and who.role == "main":
            return who
    return None


# -- a new person, made from the interface (the owner, 2026-11-06) ---------------------------------------------------
GENDERS = ("feminine", "masculine", "neutral")
NAME_RULE = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ' -]{0,39}$")
MAX_HUMAN_AGE = 120


def slug(text: str) -> str:
    """The id of a name: lower case ASCII letters and digits ("Ève Noël" -> "eve_noel")."""
    import unicodedata

    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "_", plain).strip("_") or "person"


def new_person(data_dir: Path, first_name: str, last_name: str = "", gender: str = "feminine", human_age: int = 0,
               height_cm: int = 0, build: str = "", temperament: tuple[str, ...] | list[str] | None = None,
               language: str = "it", wake_word: str = "", now: Any = None,
               temperaments: tuple[tuple[str, ...], tuple[str, ...]] = ((), ()), owner: str = "") -> Person:
    """A new person checked and ready to be created (create()): her id from her name (never one in use), the moment
    of her creation as her birth, her role "main" when she is the first person of the framework, else "friend".
    `temperaments`: (every choice, the default choice) of the self's traits (traits.CHOICES, traits.DEFAULT_CHOICES:
    given by the caller, the core never imports the self). Raises ValueError with what is wrong (the interface shows
    it)."""
    from datetime import datetime

    every, default_choice = temperaments

    first, last = " ".join(str(first_name or "").split()), " ".join(str(last_name or "").split())
    if not first:
        raise ValueError("the name is required")
    for part in (first, last):
        if part and not NAME_RULE.match(part):
            raise ValueError(f"not a name: {part!r} (letters, spaces, apostrophes and hyphens, at most 40)")
    if gender not in GENDERS:
        raise ValueError(f"gender is one of {', '.join(GENDERS)}")
    age = int(human_age or 0)
    if not 0 <= age <= MAX_HUMAN_AGE:
        raise ValueError(f"the human age is between 0 and {MAX_HUMAN_AGE}")
    if not 0 <= int(height_cm or 0) <= 260:
        raise ValueError("the height is between 0 and 260 cm")
    chosen = tuple(temperament) if temperament is not None else tuple(default_choice)
    unknown = [item for item in chosen if item not in every]
    if unknown:
        raise ValueError(f"unknown temperament {unknown}: one of {', '.join(every)}")
    existing = folders(data_dir)
    mine = [person_id for person_id, folder in existing.items() if identity(folder, person_id).owner == owner]
    legacy = (Path(data_dir) / "personality", Path(data_dir) / "memory", Path(data_dir) / FRIEND)
    # the persons of before still in the old places: never an owner-less new main person over them (a user's own
    # first person is his, and never taken for theirs)
    if not owner and not existing and any(path.exists() for path in legacy):
        raise ValueError("the persons of this installation are not in their folders yet: move them first "
                         "(python -m engine.maintenance.persons_manager move --execute)")
    base, person_id, count = slug(first), slug(first), 2
    while person_id in existing:
        person_id, count = f"{base}_{count}", count + 1
    moment = now or datetime.now().astimezone()
    who = Person(person_id, "friend" if mine else "main", first, last, moment.date().isoformat(), gender,
                 height_cm=int(height_cm or 0), build=" ".join(str(build or "").split())[:80], human_age=age,
                 created_at=moment.isoformat(timespec="seconds"), temperament=chosen,
                 language=str(language or "it")[:5], wake_word=" ".join(str(wake_word or "").split())[:40]
                 or f"Ehi {first}", owner=str(owner or ""))
    if any(folder.name == who.folder_name for folder in existing.values()) or \
            (persons_root(data_dir) / who.folder_name).exists():
        raise ValueError(f"a folder {who.folder_name} exists already")
    return who


# the person who speaks in THIS turn (the account's own reference person: live 2026-11-06, another account's person
# answered as the owner's): set by the chat runner for its turn task (a ContextVar: each turn its own)
_SPEAKER: ContextVar[str | None] = ContextVar("carlegid_speaker", default=None)


_SELF: ContextVar[Any] = ContextVar("carlegid_serving_self", default=None)


def serve_with(runtime: Any) -> None:
    """The self serving this turn (household.serve_turn: an account's own person's; None = the owner's)."""
    _SELF.set(runtime)


def serving_self(services: SettingsView) -> Any:
    """The self serving this turn: the account's own person's, else the framework owner's (services.personality)."""
    return _SELF.get() or getattr(services, "personality", None)


def speak_as(person_id: str | None) -> None:
    _SPEAKER.set(person_id or None)


def speaker() -> str:
    """The person speaking in this turn (MAIN outside a turn, or for an account without a person of its own)."""
    return _SPEAKER.get() or MAIN


def speaking() -> str | None:
    """The person a turn or her own task speaks as, None when none was set (CarlEgid's own work: a check, a system
    tool, a turn of CarlEgid's chat space): what speaker() reads before falling back to MAIN."""
    return _SPEAKER.get()


# the secondary person a piece of code is about (phase 5, 2026-11-06: N friends live, not only the first one): in CarlEgid's
# process each friendship's tasks set it (a ContextVar: each task its own); in a friend's own process it comes from
# CARLEGID_FRIEND_ID, set by the one who started her; FRIEND (the first friend by role) otherwise
_FRIEND_SCOPE: ContextVar[str | None] = ContextVar("carlegid_friend", default=None)
FRIEND_ENV = "CARLEGID_FRIEND_ID"
REFERENCE_ENV = "CARLEGID_REFERENCE_ID"             # in a friend's process: the reference person she is the friend of


def friend_scope(person_id: str | None) -> None:
    _FRIEND_SCOPE.set(person_id or None)


def reference() -> str:
    """The reference person a friendship is of: the person speaking (each self's tasks speak as her), else in a friend's
    own process CARLEGID_REFERENCE_ID, else MAIN (phase 6: every user's person may have friends, not only the framework's own)."""
    import os

    return _SPEAKER.get() or os.environ.get(REFERENCE_ENV) or MAIN


def friend() -> str:
    """The friend in scope: this task's, this process's (CARLEGID_FRIEND_ID), else the first friend by role."""
    import os

    return _FRIEND_SCOPE.get() or os.environ.get(FRIEND_ENV) or FRIEND


def speaker_of(data_dir: Path, user_id: str | None) -> str:
    """The id of the account's reference person when she is configured here (else MAIN)."""
    found = main_of(data_dir, user_id)
    return found.id if found is not None and found.id in _PEOPLE else MAIN


def name(person_id: str | None = None) -> str:
    person_id = person_id or MAIN                       # read at call time: the reference person by her role
    return _NAMES.get(person_id) or default(person_id).name


def appearance(person_id: str | None = None) -> str:
    """Her body in words, from her person.json (the defaults before it is read)."""
    person_id = person_id or MAIN
    return _LOOKS[person_id] if person_id in _LOOKS else default(person_id).appearance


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


__all__ = ["DEFAULTS", "DEFAULT_FRIEND", "DEFAULT_MAIN", "FRIEND", "GENDERS", "IDENTITY_FILE", "MAIN", "ROOT", "Layout", "Person", "configure",
           "conversations_of", "create", "default", "ensure_fresh", "everyone", "folders", "identity", "known_names", "layout", "name", "named",
           "bound", "main_of", "serve_with", "serving_self", "reference", "speak_as", "speaker", "speaking", "speaker_of", "friend", "friend_scope", "FRIEND_ENV", "named_constants", "new_person", "of", "of_runtime", "person",
           "person_dir", "persons_root", "slug", "appearance", "USER_ID_CHARS", "user_folder_name", "user_level"]
