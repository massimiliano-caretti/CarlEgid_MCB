"""
The memories as readable files, both ways (RG-5, memory.memory_files; off by default).

    <data>/accounts/<user folder>/memory_files/     a user account's (engine/storage/media_accounts.py)
    <data>/CARLEGID_SYSTEM/memory_files/            the guest's (no account)

One Markdown file per memory, named after it (<name>.md), with a front matter of its name, type, description and dates,
then the memory itself; MEMORY.md is the index, one [[name]] link per memory (the links an editor such as Obsidian
follows; a [[name]] written in a memory is kept as it is). The database stays the search index: the files are its
readable, editable face.

    CarlEgid writes   a memory saved, edited, merged, restored -> its file (only when what it says changed: a file the
                      user just edited is never rewritten for a date); a memory deleted in the panel or by a tool ->
                      its file removed, only when the file is still as CarlEgid wrote it
    the user writes   a file edited by hand -> the memory takes its type, description and text and is embedded again
                      (the history records "edited, by you"; its origin kept); a new .md file -> a new memory (name
                      from the file, origin "imported": SR26-31);
                      a file deleted by hand -> NOT a deletion: a "Delete this memory too?" card in the memory panel,
                      asked once (Delete = the memory goes, its history keeps it; Dismiss or expiry = the file comes
                      back); a file put back meanwhile withdraws the question; a file renamed by hand (its front matter
                      still names the memory) stays the memory's file, the memory keeps its name

The watcher is lazy: no thread, no inotify, nothing at start-up. A sync runs when the memories are used (the search of
a turn's recall, the memory panel's list), at most once per memory.memory_files_debounce_s per user, and once more that
long after a change of the database (several saves in a row = one write). Each sync compares the folder's file stats
with the last ones it recorded (.carlegid_memory_files.json) and the memories' update times with the files': only what
changed is read, parsed or written. The first sync of a user writes every memory (the migration: automatic, idempotent
through that record; the database is not changed, so a previous version reads it as before).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from engine.memory.long_term_memory.helpers import normalize_type, slugify

if TYPE_CHECKING:
    from engine.core.service_views import MemoryKnowledge
    from engine.memory.long_term_memory.memory import LongTermMemory
    from engine.memory.proposals import ProposalStore

logger = logging.getLogger("engine.memory.long_term_memory.files")

FOLDER = "memory_files"
INDEX_NAME = "MEMORY.md"
STATE_NAME = ".carlegid_memory_files.json"
KIND_FILE_DELETED = "memory_file_deleted"           # the proposal (card) asking whether a memory goes with its file
DEFAULT_DEBOUNCE_S = 1.0
LINK = re.compile(r"\[\[([^\[\]|#\n]+)(?:[|#][^\[\]\n]*)?\]\]")
_FRONT_KEYS = ("name", "type", "description", "created", "updated")
_ROW_FIELDS = "id, name, type, description, content, created_at, updated_at"


class FileDeletionError(Exception):
    """A deletion card that cannot be confirmed (not found, not pending)."""


# --------------------------------------------------------------------------------------------------------------------
# The file format
# --------------------------------------------------------------------------------------------------------------------

def folder_of(data_dir: Path, user_id: str | None) -> Path:
    """The user's memory files: the account's folder, CarlEgid's own for the guest."""
    from engine.storage import media_home

    return media_home.account_home(data_dir, user_id) / FOLDER


def _one_line(text: Any) -> str:
    return " ".join(str(text or "").split())


def file_text(memory: dict[str, Any]) -> str:
    """The file of a memory: front matter (name, type, description, dates), a blank line, the memory."""
    return (f"---\nname: {memory['name']}\ntype: {memory['type']}\ndescription: {_one_line(memory['description'])}\n"
            f"created: {memory.get('created_at') or ''}\nupdated: {memory.get('updated_at') or ''}\n---\n\n"
            f"{str(memory['content'] or '').strip()}\n")


def _unquoted(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse(text: str, stem: str) -> dict[str, str] | None:
    """
    {name, type, description, content} of a memory file. Lenient: no front matter = the whole text is the memory and
    its first line the description; a missing name is the file's. None: nothing in it (an empty file).
    """
    text = text.replace("\r\n", "\n").lstrip("﻿")
    front: dict[str, str] = {}
    body = text
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1 and text[end + 4:end + 5] in ("", "\n"):
            for line in text[4:end].splitlines():
                key, sep, value = line.partition(":")
                if sep and key.strip().lower() in _FRONT_KEYS:
                    front[key.strip().lower()] = _unquoted(value)
            body = text[end + 5:]
    content = body.strip()
    description = _one_line(front.get("description")) or _one_line(content.split("\n", 1)[0].lstrip("# "))[:200]
    if not content and not description:
        return None
    return {"name": slugify(front.get("name") or stem), "type": normalize_type(front.get("type")),
            "description": description, "content": content or description}


def linked_names(text: str) -> list[str]:
    """The [[name]] links of a text, in order, once each ([[name|label]] and [[name#part]] name the memory too)."""
    seen: dict[str, None] = {}
    for match in LINK.finditer(text or ""):
        seen.setdefault(slugify(match.group(1).strip()), None)
    return list(seen)


def index_text(entries: list[tuple[str, dict[str, Any]]]) -> str:
    """MEMORY.md: one [[file name]] link per memory with its type and description (written by CarlEgid)."""
    lines = [f"- [[{Path(filename).stem}]] — [{memory['type']}] {_one_line(memory['description'])}"
             for filename, memory in entries]
    return ("# Long-term memory\n\n"
            "Written by CarlEgid: edit or add the memory files, not this index.\n\n" + "\n".join(lines) + "\n")


def _same(fields: dict[str, str], memory: dict[str, Any]) -> bool:
    return (fields["type"] == memory["type"] and fields["description"] == _one_line(memory["description"])
            and fields["content"] == str(memory["content"] or "").strip())


def _sha(data: bytes) -> str:
    return hashlib.sha1(data, usedforsecurity=False).hexdigest()


def _write_atomic(path: Path, text: str) -> tuple[os.stat_result, str]:
    """An editor or a crash never sees half a file (a torn file would be read as a hand edit)."""
    data = text.encode("utf-8")
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(data)
    temporary.replace(path)
    return path.stat(), _sha(data)


# --------------------------------------------------------------------------------------------------------------------
# One sync
# --------------------------------------------------------------------------------------------------------------------

@dataclass
class _Import:
    filename: str
    memory_id: str | None
    fields: dict[str, str]
    sha: str
    mtime_ns: int
    size: int


@dataclass
class Report:
    """What one sync did (counts; logged when not empty, returned to callers and tests)."""

    written: int = 0
    removed: int = 0
    edited: int = 0
    created: int = 0
    asked: int = 0
    restored: int = 0
    imports: list[_Import] = field(default_factory=list, repr=False)

    def __bool__(self) -> bool:
        return any((self.written, self.removed, self.edited, self.created, self.asked, self.restored))


class MemoryFiles:
    """The two-way files of LongTermMemory (module docstring). Built only when memory.memory_files is on."""

    def __init__(self, memory: "LongTermMemory", data_dir: Path, debounce_s: float = DEFAULT_DEBOUNCE_S,
                 proposals: Callable[[], "ProposalStore | None"] | None = None):
        self._memory = memory
        self._data_dir = Path(data_dir)
        self.debounce_s = max(0.0, float(debounce_s))
        self._proposals = proposals
        self._checked: dict[str | None, float] = {}
        self._running: dict[str | None, asyncio.Future] = {}
        self._scheduled: dict[str | None, asyncio.AbstractEventLoop] = {}

    # ------------------------------------------------------------------ triggers
    def changed(self, user_id: str | None) -> None:
        """A memory of the user changed in the database: one sync that long after (inside the event loop only)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return                                    # a script: the next sync of a turn writes it
        if self._scheduled.get(user_id) is loop:
            return
        self._scheduled[user_id] = loop
        loop.call_later(self.debounce_s, self._start, user_id)

    def _start(self, user_id: str | None) -> None:
        self._scheduled.pop(user_id, None)
        task = asyncio.ensure_future(self.sync(user_id, force=True))
        task.add_done_callback(lambda done: done.cancelled() or done.exception())   # never "never retrieved"

    async def sync(self, user_id: str | None, force: bool = False) -> Report | None:
        """
        Brings files and memories of the user together (module docstring). A sync already running is awaited; else
        nothing when the last one is younger than the debounce (force: always). Never raises: a failed sync is logged
        and the memories are used as they are.
        """
        loop = asyncio.get_running_loop()
        running = self._running.get(user_id)
        if running is not None and not running.done() and running.get_loop() is loop:
            return await asyncio.shield(running)
        if not force and time.monotonic() - self._checked.get(user_id, -1e18) < self.debounce_s:
            return None
        task = asyncio.ensure_future(self._sync(user_id))
        self._running[user_id] = task
        return await asyncio.shield(task)

    async def _sync(self, user_id: str | None) -> Report | None:
        try:
            report = await asyncio.to_thread(self.scan, user_id)
            if report.imports:
                await self._apply(user_id, report)
            if report:
                logger.info("Memory files of %s: %s", user_id or "guest", report)
            return report
        except Exception as exc:                      # the files are a help: the memories keep working without them
            logger.warning("Memory files sync failed for %s: %s", user_id or "guest", exc)
            return None
        finally:
            self._checked[user_id] = time.monotonic()

    # ------------------------------------------------------------------ the folder against the database (a thread)
    def scan(self, user_id: str | None) -> Report:
        """Writes what the database changed, finds what the user changed (applied by _apply: it needs embeddings)."""
        folder = folder_of(self._data_dir, user_id)
        folder.mkdir(parents=True, exist_ok=True)
        state = _load_state(folder)
        files: dict[str, dict] = state["files"]
        report = Report()
        db = self._memory.database
        rows = {row["id"]: dict(row) for row in db.query(
            f"SELECT {_ROW_FIELDS} FROM memories WHERE user_id IS ? ORDER BY created_at, rowid", (user_id,))}
        stamps = {memory_id: _digest(row) for memory_id, row in rows.items()}   # what each file would say
        names: dict[str, str] | None = None             # memory name -> id, made only when a new file needs it
        on_disk: dict[str, os.stat_result] = {}
        with os.scandir(folder) as entries:
            for item in entries:
                if item.name.endswith(".md") and item.name != INDEX_NAME and not item.name.startswith(".") \
                        and item.is_file(follow_symlinks=False):
                    on_disk[item.name] = item.stat(follow_symlinks=False)
        # 1. the files the user changed or added
        for filename, stat in on_disk.items():
            entry = files.get(filename)
            if entry is not None and entry.get("asked"):
                self._withdraw(entry)                   # put back while the question waited
            if entry is not None and entry.get("mtime_ns") == stat.st_mtime_ns and entry.get("size") == stat.st_size:
                continue
            data = (folder / filename).read_bytes()
            sha = _sha(data)
            if entry is not None and entry.get("sha") == sha:
                entry.update(mtime_ns=stat.st_mtime_ns, size=stat.st_size)
                continue
            fields = parse(data.decode("utf-8", errors="replace"), Path(filename).stem)
            if fields is None:
                continue                                # an empty file: left alone until it says something
            memory_id = entry.get("id") if entry is not None else None
            if memory_id is None:
                if names is None:
                    names = {row["name"]: memory_id for memory_id, row in rows.items()}
                memory_id = names.get(fields["name"]) or names.get(slugify(Path(filename).stem))
                if memory_id is not None and any(entry.get("id") == memory_id and name in on_disk
                                                 for name, entry in files.items()):
                    memory_id = None                    # a copy of a memory that has its own file: a new memory
                    fields["name"] = slugify(Path(filename).stem)
            report.imports.append(_Import(filename, memory_id, fields, sha, stat.st_mtime_ns, stat.st_size))
        importing = {item.filename for item in report.imports}
        renamed = {item.memory_id for item in report.imports if item.memory_id}   # read from a file this time
        # 2. the files gone: deleted memories, deleted by hand (asked once), answers to the question
        restore: set[str] = set()
        for filename, entry in list(files.items()):
            if filename in on_disk:
                if entry.get("id") not in stamps and filename not in importing:
                    (folder / filename).unlink(missing_ok=True)   # its memory was deleted, the file is as written
                    files.pop(filename)
                    report.removed += 1
                continue
            if entry.get("id") not in stamps or entry.get("id") in renamed:
                if entry.get("asked"):
                    self._withdraw(entry)
                files.pop(filename)                     # memory and file both gone, or the file renamed by hand
            elif entry.get("asked"):
                status = self._status(entry["asked"])
                if status not in ("pending", "confirmed"):
                    entry.pop("asked")
                    restore.add(filename)              # kept: the file comes back
            elif self._ask(user_id, filename, entry["id"], entry):
                report.asked += 1
            else:
                restore.add(filename)                  # nobody to ask: never deleted without asking
        # 3. what the database changed (a new memory, a newer update, a file to put back)
        file_of = {entry["id"]: name for name, entry in files.items() if entry.get("id")}
        stale = [memory_id for memory_id, stamp in stamps.items() if memory_id not in renamed and (
            memory_id not in file_of or (
            file_of[memory_id] not in importing and not files[file_of[memory_id]].get("asked")
            and (file_of[memory_id] in restore or file_of[memory_id] not in on_disk
                 or files[file_of[memory_id]].get("digest") != stamp)))]
        taken = set(files) | set(on_disk)
        for memory_id in stale:
            row, filename = rows[memory_id], file_of.get(memory_id)
            if filename is None:
                filename = f"{slugify(row['name'])}.md"
                if filename in importing:
                    continue                           # the user's file of that name is this memory, being read
                counter = 2
                while filename in taken:               # another memory's file, or an empty file of the user
                    filename, counter = f"{slugify(row['name'])}-{counter}.md", counter + 1
                taken.add(filename)
            path, entry = folder / filename, files.get(filename)
            if entry is not None and filename in on_disk and filename not in restore:
                current = parse(path.read_text(encoding="utf-8", errors="replace"), path.stem)
                if current is not None and _same(current, row):          # it already says it: left as it is
                    entry["digest"] = stamps[memory_id]
                    continue
            stat, sha = _write_atomic(path, file_text(row))
            files[filename] = {"id": memory_id, "mtime_ns": stat.st_mtime_ns, "size": stat.st_size, "sha": sha,
                               "digest": stamps[memory_id]}
            report.restored += filename in restore
            report.written += filename not in restore
        _write_index(folder, files, rows)
        _save_state(folder, state)
        return report

    # ------------------------------------------------------------------ the hand edits (embeddings: async)
    async def _apply(self, user_id: str | None, report: Report) -> None:
        from engine.memory.long_term_memory.helpers import ORIGIN_IMPORTED
        from engine.memory.long_term_memory.history import ACTOR_USER

        recorded: dict[str, dict] = {}
        for item in report.imports:
            fields = item.fields
            current = self._memory.get(item.memory_id) if item.memory_id else None
            if current is not None and current["user_id"] == user_id:
                if not _same(fields, current):
                    current = await self._memory.update_and_reembed(
                        current["id"], actor=ACTOR_USER, action="edited", content=fields["content"],
                        description=fields["description"], type=fields["type"]) or current
                    report.edited += 1
            else:                                      # a new file: a new memory, never merged into another one
                name = fields["name"]
                if self._memory.get_by_name(name, user_id) is not None:
                    name = self._memory._unique_name(name, user_id)
                current = await self._memory.save(fields["content"], fields["description"], fields["type"],
                                                  name=name, user_id=user_id, semantic_dedup=False,
                                                  actor=ACTOR_USER, origin=ORIGIN_IMPORTED)   # a file put there
                report.created += 1
            recorded[item.filename] = {"id": current["id"], "mtime_ns": item.mtime_ns, "size": item.size,
                                       "sha": item.sha, "digest": _digest(current)}
        await asyncio.to_thread(self._record, user_id, recorded)

    def _record(self, user_id: str | None, recorded: dict[str, dict]) -> None:
        folder = folder_of(self._data_dir, user_id)
        state = _load_state(folder)
        files = state["files"]
        for filename, entry in recorded.items():
            for other in [name for name, old in files.items() if old.get("id") == entry["id"] and name != filename]:
                files.pop(other)                       # one file per memory: the one the user wrote
            files[filename] = entry
        rows = {row["id"]: dict(row) for row in self._memory.database.query(
            "SELECT id, type, description FROM memories WHERE user_id IS ? ORDER BY created_at, rowid", (user_id,))}
        _write_index(folder, files, rows)                # the files the user added or renamed in the index too
        _save_state(folder, state)

    # ------------------------------------------------------------------ the deletion question
    def _store(self) -> "ProposalStore | None":
        try:
            return self._proposals() if self._proposals is not None else None
        except Exception:
            return None

    def _ask(self, user_id: str | None, filename: str, memory_id: str, entry: dict) -> bool:
        store = self._store()
        memory = self._memory.get(memory_id)
        if store is None or memory is None:
            return False
        proposal = store.create(KIND_FILE_DELETED, user_id, None, f"{memory['name']}: {memory['description']}",
                                memory_id=memory_id, file_name=filename)
        entry["asked"] = proposal["id"]
        return True

    def _status(self, proposal_id: str) -> str | None:
        store = self._store()
        proposal = store.get(proposal_id) if store is not None else None
        return proposal.get("status") if proposal else None

    def _withdraw(self, entry: dict) -> None:
        from engine.memory.proposals import WITHDRAWN

        store = self._store()
        if store is not None:
            store.resolve(entry["asked"], WITHDRAWN)
        entry.pop("asked", None)


# --------------------------------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------------------------------

def _digest(memory: dict[str, Any]) -> str:
    return _sha("\0".join(str(memory[key] or "") for key in ("name", "type", "description", "content")).encode("utf-8"))


def _write_index(folder: Path, files: dict[str, dict], rows: dict[str, dict]) -> None:
    """MEMORY.md, rewritten only when it changes; the memories in their order of creation."""
    listed = {entry["id"]: name for name, entry in files.items() if entry.get("id") in rows}
    text = index_text([(listed[memory_id], row) for memory_id, row in rows.items() if memory_id in listed])
    path = folder / INDEX_NAME
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    _write_atomic(path, text)


def _load_state(folder: Path) -> dict:
    try:
        state = json.loads((folder / STATE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    if not isinstance(state, dict) or not isinstance(state.get("files"), dict):
        state = {"version": 1, "files": {}}
    return state


def _save_state(folder: Path, state: dict) -> None:
    path = folder / STATE_NAME
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)


# --------------------------------------------------------------------------------------------------------------------
# The card's answer (engine/api/routes/knowledge/proposals.py) and the account's deletion
# --------------------------------------------------------------------------------------------------------------------

def is_file_deletion(proposal: dict | None) -> bool:
    return bool(proposal) and proposal.get("kind") == KIND_FILE_DELETED


def confirm_file_deletion(services: MemoryKnowledge, proposal_id: str, user_id: str | None) -> dict:
    """Delete: the memory goes (its history keeps it: Restore brings it and its file back)."""
    from engine.core.i18n import msg
    from engine.memory.long_term_memory.history import ACTOR_USER
    from engine.memory.proposals import CONFIRMED, proposal_store

    store = proposal_store(services)
    proposal = store.get(proposal_id)
    if proposal is None or proposal.get("user_id") != user_id:
        raise FileDeletionError(msg("Proposal not found"))
    resolved = store.resolve(proposal_id, CONFIRMED)
    if resolved is None:
        raise FileDeletionError(msg("This proposal is no longer available."))
    services.long_term_memory.delete(str(proposal.get("memory_id") or ""), user_id, actor=ACTOR_USER)
    return resolved


def install(services: MemoryKnowledge) -> MemoryFiles:
    """memory.memory_files on: the engine's long-term memory gets its files (nothing is read or written until used)."""
    from engine.memory.proposals import proposal_store

    memory_settings = services.settings.memory
    files = MemoryFiles(services.long_term_memory, services.settings.paths.data_dir,
                        float(getattr(memory_settings, "memory_files_debounce_s", DEFAULT_DEBOUNCE_S)),
                        proposals=lambda: proposal_store(services))
    services.long_term_memory.files = files
    return files


def remove_account(data_dir: Path, user_id: str) -> None:
    """Deleting an account deletes its memory files with its memories."""
    import shutil

    shutil.rmtree(folder_of(data_dir, user_id), ignore_errors=True)


__all__ = ["FOLDER", "INDEX_NAME", "KIND_FILE_DELETED", "STATE_NAME", "FileDeletionError", "MemoryFiles", "Report",
           "confirm_file_deletion", "file_text", "folder_of", "index_text", "install", "is_file_deletion", "linked_names",
           "parse", "remove_account"]
