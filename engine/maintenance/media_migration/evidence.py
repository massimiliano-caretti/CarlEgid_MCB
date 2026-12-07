"""
What says whose a file is, read from COPIES (every chat database copied by SQLite's backup API from a read-only
connection into a scratch folder first: a live file is never opened for writing, never by a bare Database()):

    chats       chat id -> owner: a legacy profile's conversations file is the profile's, CarlEgid's file per user
                is CarlEgid's, a chat of the framework's own file (the default space) is the main profile of its
                account
    mentions    a file path or file name -> the chats that name it (the files table, the messages: tool results and
                answers that delivered it, attachments)
    artifacts   artifact id -> its chat and its user (the framework's artifacts table)
    persons     each legacy profile's names (its person.json, read at run time) and the sha256 of its identity
                pictures
    hashes      sha256 -> the chats whose folders hold a file with that content (a ComfyUI copy of a download)
    metadata    a PNG's prompt metadata (ComfyUI's "prompt" / "workflow" text chunks): its words and its LoadImage files
    history     ComfyUI's /history when it answers (read only): the words of each produced file's prompt

An owner is ("person", <person id>), ("account", <user id>) or ("system", "").
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import struct
import tempfile
import urllib.parse
import urllib.request
import zlib
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from engine.core import persons

SYSTEM = ("system", "")
SUFFIX_WORDS = r"\.(?:png|jpe?g|webp|gif|svg|wav|mp3|ogg|flac|mp4|webm|mov|pdf|docx|glb|mid|midi|ly|npz|xlsx|pptx)\b"
FULL_PATHS = re.compile(r"(/[^\s\"'<>()\[\]{},;|`]+" + SUFFIX_WORDS + ")", re.IGNORECASE)   # linear: no backtracking
FILE_NAMES = re.compile(r"([\w.-]+" + SUFFIX_WORDS + ")", re.IGNORECASE)
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")


def space_files(data_dir: Path) -> list[Path]:
    """The framework's file, then every conversations file of a person or of CarlEgid that exists."""
    data_dir = Path(data_dir)
    found = [data_dir / "chat_history.sqlite3"]
    for root in (persons.persons_root(data_dir), data_dir / persons.SYSTEM_ROOT):
        if root.is_dir():
            found += sorted(path for path in root.rglob("conversations/conversations.sqlite3") if path.is_file())
    return [path for path in found if path.is_file()]


def copy_sqlite(source: Path, target: Path) -> None:
    """A SQLite file copied by the backup API from a read-only connection (a running engine's file included), the
    copy checked (integrity_check)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    uri = f"file:{urllib.parse.quote(str(source))}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
    with closing(sqlite3.connect(target)) as check:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError(f"the copy of {source} failed its integrity check")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass
class Evidence:
    data_dir: Path
    chats: dict[str, tuple[str, str]] = field(default_factory=dict)
    mentions: dict[str, set[str]] = field(default_factory=dict)
    artifacts: dict[str, tuple[str, str]] = field(default_factory=dict)       # id -> (chat id, user id)
    names: dict[str, tuple[str, ...]] = field(default_factory=dict)           # person id -> its names
    identity: dict[str, str] = field(default_factory=dict)                    # sha256 -> person id
    hashes: dict[str, set[str]] = field(default_factory=dict)                 # sha256 -> chat ids
    history: dict[str, str] = field(default_factory=dict)                     # file name -> prompt words
    main_of_user: dict[str, str] = field(default_factory=dict)                # user id -> the account's main profile id
    admin: str = ""                                                            # the framework owner's account
    home_hashes: dict[str, set[tuple[str, str]]] = field(default_factory=dict)  # sha256 -> owners whose media hold it
    accounts: dict[str, dict] = field(default_factory=dict)                   # user id -> {username, display_name, role}
    chat_users: dict[str, str] = field(default_factory=dict)                  # chat id -> its account

    def reference_person(self) -> str | None:
        """The framework owner's reference person (the animated photograph's), None when unknown."""
        return self.main_of_user.get(self.admin) if self.admin else None

    def owner_of_chat(self, chat: str) -> tuple[str, str] | None:
        return self.chats.get(chat)

    def account(self, user: str | None) -> tuple[str, str] | None:
        """("account", id) of a known account ("owner": the framework owner's), else None."""
        user = self.admin if user == "owner" else user
        return ("account", user) if user and user in self.accounts else None

    def holder_named(self, words: str, user: str) -> bool:
        """The words name the account holder (his username's or display name's parts, three letters or more)."""
        found = self.accounts.get(user) or {}
        names = {part for value in (found.get("username"), found.get("display_name"))
                 for part in re.split(r"[\s._-]+", str(value or "")) if len(part) >= 3}
        text = str(words or "").lower()
        return any(re.search(rf"(?<![a-z]){re.escape(name.lower())}(?![a-z])", text) for name in names)

    def person_named(self, words: str) -> str | None:
        """The one person whose name the words hold (a whole word); None for none or several."""
        text = str(words or "").lower()
        found = {person_id for person_id, names in self.names.items()
                 if any(re.search(rf"(?<![a-z]){re.escape(name.lower())}(?![a-z])", text) for name in names if name)}
        return found.pop() if len(found) == 1 else None


# -- the chat databases, copied ----------------------------------------------------------------------------------------

def _owner_of_file(data_dir: Path, database: Path) -> tuple[str, str] | None:
    """Whose conversations file this is: a person's, CarlEgid's, or None for the framework's own."""
    for person_id, folder in persons.folders(data_dir).items():
        if database == persons.layout(folder, person_id).conversations_file:
            return ("person", person_id)
    if database.is_relative_to((data_dir / persons.SYSTEM_ROOT)):
        return SYSTEM
    return None


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _mention(evidence: Evidence, text: str, chat: str) -> None:
    text = str(text or "")
    for pattern in (FULL_PATHS, FILE_NAMES):
        for match in pattern.finditer(text):
            evidence.mentions.setdefault(match.group(1), set()).add(chat)


def read_databases(evidence: Evidence, scratch: Path) -> list[str]:
    """Every chat database copied to `scratch` and read; the files that could not be read (said in the report)."""
    data_dir, problems, framework_chats = evidence.data_dir, [], []
    for index, database in enumerate(space_files(data_dir)):
        copy = scratch / f"{index:03d}_{database.name}"
        try:
            copy_sqlite(database, copy)
        except (sqlite3.Error, RuntimeError, OSError) as exc:
            problems.append(f"{database}: {type(exc).__name__}")
            continue
        owner = _owner_of_file(data_dir, database)
        with closing(sqlite3.connect(copy)) as connection:
            connection.row_factory = sqlite3.Row
            tables = _tables(connection)
            if "users" in tables:
                columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
                for row in connection.execute("SELECT * FROM users"):
                    evidence.accounts.setdefault(row["id"], {key: row[key] for key in ("username", "display_name",
                                                                                     "role") if key in columns})
                    main = persons.main_of(data_dir, row["id"])
                    if main is not None:
                        evidence.main_of_user[row["id"]] = main.id
                    if "role" in columns and row["role"] == "admin" and not evidence.admin:
                        evidence.admin = row["id"]
            if "chat_spaces" in tables:
                for row in connection.execute("SELECT conversation_id, space FROM chat_spaces"):
                    kind, _, key = str(row["space"]).partition(":")
                    evidence.chats.setdefault(row["conversation_id"], SYSTEM if kind == "carlegid" else ("person", key))
            if "artifacts" in tables:
                for row in connection.execute("SELECT id, conversation_id, user_id FROM artifacts"):
                    evidence.artifacts[row["id"]] = (row["conversation_id"] or "", row["user_id"] or "")
            if "conversations" in tables:
                for row in connection.execute("SELECT id, user_id FROM conversations"):
                    if row["user_id"]:
                        evidence.chat_users.setdefault(row["id"], row["user_id"])
                    if owner is not None:
                        evidence.chats.setdefault(row["id"], owner)
                    else:
                        framework_chats.append((row["id"], row["user_id"] or ""))
            if "files" in tables:
                for row in connection.execute("SELECT conversation_id, path, name FROM files"):
                    for key in (str(row["path"] or ""), str(row["name"] or ""), Path(str(row["path"] or "")).name):
                        if key:
                            evidence.mentions.setdefault(key, set()).add(row["conversation_id"])
            if "messages" in tables:
                for row in connection.execute("SELECT conversation_id, content, attachments, tool_calls FROM messages"):
                    for column in ("content", "attachments", "tool_calls"):
                        _mention(evidence, row[column], row["conversation_id"])
        copy.unlink(missing_ok=True)
    for chat, user in framework_chats:                     # the default space: the main profile of its account
        main = evidence.main_of_user.get(user) or persons.MAIN
        evidence.chats.setdefault(chat, ("person", main) if main in persons.folders(data_dir) else SYSTEM)
    return problems


# -- the persons -------------------------------------------------------------------------------------------------------

def read_persons(evidence: Evidence) -> None:
    for person_id, folder in persons.folders(evidence.data_dir).items():
        who = persons.identity(folder, person_id)
        evidence.names[person_id] = tuple(dict.fromkeys(name for name in (who.full_name, who.first_name, *who.formerly)
                                                        if name and len(name) >= 3))
        for part in ("identity",):
            for root, _children, files in os.walk(folder / part):
                for name in files:
                    if name.lower().endswith(IMAGE_SUFFIXES):
                        try:
                            evidence.identity[sha256(Path(root) / name)] = person_id
                        except OSError:
                            continue


def hash_chat_folders(evidence: Evidence, folders: list[tuple[str, Path]]) -> None:
    """sha256 of every image, sound and video in the chats' folders (old and new places) -> their chats."""
    for chat, folder in folders:
        for root, _children, files in os.walk(folder):
            for name in files:
                if Path(name).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".mp3", ".mp4", ".webm", ".wav"):
                    try:
                        evidence.hashes.setdefault(sha256(Path(root) / name), set()).add(chat)
                    except OSError:
                        continue


def hash_homes(evidence: Evidence) -> None:
    """sha256 of every file already in a home's media folder -> that home's owner (a copy already filed)."""
    from engine.storage import media_home

    from engine.storage import media_accounts

    data_dir = evidence.data_dir
    owners = [(("person", person_id), folder) for person_id, folder in persons.folders(data_dir).items()]
    by_suffix = {media_accounts.home(data_dir, user): user for user in evidence.accounts}
    owners += [(("account", by_suffix[home]), home) for home in media_accounts.homes(data_dir) if home in by_suffix]
    for owner, home in [*owners, (SYSTEM, media_home.system_home(data_dir))]:
        for root, _children, files in os.walk(media_home.media_of(home)):
            for name in files:
                try:
                    evidence.home_hashes.setdefault(sha256(Path(root) / name), set()).add(owner)
                except OSError:
                    continue


# -- the pictures' own words -------------------------------------------------------------------------------------------

def png_text(path: Path) -> dict[str, str]:
    """The tEXt / zTXt / iTXt chunks of a PNG ({} for anything else)."""
    found: dict[str, str] = {}
    try:
        with open(path, "rb") as handle:
            if handle.read(8) != b"\x89PNG\r\n\x1a\n":
                return {}
            while True:
                head = handle.read(8)
                if len(head) < 8:
                    break
                length, kind = struct.unpack(">I4s", head)
                body = handle.read(length)
                handle.read(4)
                if kind == b"tEXt" and b"\x00" in body:
                    key, value = body.split(b"\x00", 1)
                    found[key.decode("latin-1")] = value.decode("latin-1", "replace")
                elif kind == b"zTXt" and b"\x00" in body:
                    key, value = body.split(b"\x00", 1)
                    found[key.decode("latin-1")] = zlib.decompress(value[1:]).decode("utf-8", "replace")
                elif kind == b"iTXt" and b"\x00" in body:
                    key, rest = body.split(b"\x00", 1)
                    compressed, rest = rest[0], rest[2:]
                    _language, _, rest = rest.partition(b"\x00")
                    _translated, _, value = rest.partition(b"\x00")
                    found[key.decode("latin-1")] = (zlib.decompress(value) if compressed else value).decode("utf-8", "replace")
                elif kind == b"IEND" or length > 64 * 1024 * 1024:
                    break
    except (OSError, zlib.error, struct.error):
        return {}
    return found


def prompt_of(path: Path) -> tuple[str, list[str]]:
    """(the words of a ComfyUI picture's prompt: its texts and prefixes, the files its LoadImage nodes read)."""
    chunks = png_text(path)
    words, loads = [], []
    try:
        prompt = json.loads(chunks.get("prompt") or "{}")
    except ValueError:
        prompt = {}
    for node in prompt.values() if isinstance(prompt, dict) else []:
        inputs = node.get("inputs") if isinstance(node, dict) else None
        if not isinstance(inputs, dict):
            continue
        for key, value in inputs.items():
            if isinstance(value, str) and key in ("text", "prompt", "filename_prefix", "tags", "lyrics"):
                words.append(value)
        if str(node.get("class_type", "")).startswith("LoadImage") and isinstance(inputs.get("image"), str):
            loads.append(inputs["image"])
    return " ".join(words), loads


def comfy_history(base_url: str) -> dict[str, str]:
    """file name -> its prompt's words, from a ComfyUI that answers on this computer (read only), else {}."""
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/history", timeout=5) as answer:   # noqa: S310 - local
            history = json.loads(answer.read())
    except (OSError, ValueError):
        return {}
    found: dict[str, str] = {}
    for item in history.values() if isinstance(history, dict) else []:
        prompt = item.get("prompt") if isinstance(item, dict) else None
        graph = prompt[2] if isinstance(prompt, list) and len(prompt) > 2 and isinstance(prompt[2], dict) else {}
        words = " ".join(str(value) for node in graph.values() if isinstance(node, dict)
                         for key, value in (node.get("inputs") or {}).items()
                         if isinstance(value, str) and key in ("text", "prompt", "filename_prefix", "tags"))
        for output in (item.get("outputs") or {}).values():
            for files in output.values() if isinstance(output, dict) else []:
                for ref in files if isinstance(files, list) else []:
                    if isinstance(ref, dict) and ref.get("filename"):
                        found[str(ref["filename"])] = words
    return found


def gather(data_dir: Path, chat_folders: list[tuple[str, Path]], comfy_url: str = "",
           scratch: Path | None = None) -> tuple[Evidence, list[str]]:
    """Every piece of evidence; the database copies in a folder made under `scratch` (else the system's), removed."""
    evidence = Evidence(Path(data_dir))
    read_persons(evidence)
    if scratch is not None:
        Path(scratch).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="carlegid_media_migration_", dir=scratch) as copies:
        problems = read_databases(evidence, Path(copies))
    hash_chat_folders(evidence, chat_folders)
    hash_homes(evidence)
    if comfy_url:
        evidence.history = comfy_history(comfy_url)
    return evidence, problems


__all__ = ["Evidence", "SYSTEM", "comfy_history", "gather", "png_text", "prompt_of", "sha256"]
