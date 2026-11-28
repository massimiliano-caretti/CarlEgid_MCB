"""
Chat spaces: a chat database per interlocutor (the owner, 2026-11-21; storage.chat_spaces, off by default).

Each synthetic person keeps her chats in her own folder, CarlEgid (the system) keeps his with each user in
data/CARLEGID_SYSTEM (space ids: engine/storage/space_ids.py). ChatSpaces is a router with Database's API that the
container passes where it passed the Database: every statement goes to the CURRENT space's Database, the one named
by the context variable CHAT_SPACE (None = the default space: the main person's file, every chat of before).

  - one Database per space, each on the framework's file with that space's file attached AS "person"
    (person_split.py), so the joins of a person table with a framework table keep working in every space;
  - ONE lock shared by all of them (one writer at a time on the framework's file, as with one Database);
  - a new space's file gets the default space's current schema (space_schema.py), and a schema change made later on
    any space (a store creating its tables on first use) is copied to the others at once (SplitConnection's hook);
  - `generation` is the sum of the spaces' (a switch of space never drops the caches), `space` the current space's
    id (a cache keyed by user must key by space too), each_space() visits every space for cross-chat code.

A space is set where a request or a job starts (outside any transaction: opening a space's older file migrates it),
never in the middle of a transaction of another space.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator

from engine.storage import space_ids, space_schema
from engine.storage.database import Database
from engine.storage.main_migrations import MAIN_STEPS

logger = logging.getLogger(__name__)

CHAT_SPACE: ContextVar[str | None] = ContextVar("chat_space", default=None)


@contextmanager
def chat_space(space: str | None) -> Iterator[None]:
    """Runs a block in a chat space (None = the default one); works with a plain Database too (it has one space)."""
    token = CHAT_SPACE.set(space)
    try:
        yield
    finally:
        try:
            CHAT_SPACE.reset(token)
        except ValueError:                         # closed in another context (a generator dropped elsewhere)
            CHAT_SPACE.set(None)


class ChatSpaces:
    """The router (module docstring): Database's API on the current chat space's Database."""

    def __init__(self, default: Database, data_dir: Path, default_space: str):
        self.default = default
        self.default_space = default.space = default_space
        self._data_dir = Path(data_dir)
        self._lock = default.lock
        self._open: dict[str, Database] = {default_space: default}
        self._by_file: dict[Path, Database] = {}
        self._schema_seen: dict[int, int] = {}
        self._copying = False
        # one file (no person file attached): a second space could not shadow her tables, so there is only one
        self.enabled = default.person_file is not None
        if self.enabled:
            self._by_file[default.person_file.resolve()] = default
            with self._lock:
                connection = default._connection
                if space_schema.space_version(connection) < len(MAIN_STEPS):
                    space_schema.set_space_version(connection, len(MAIN_STEPS))   # opened as a space elsewhere
                connection.schema_hook = lambda: self._schema_changed(default)

    # -- the current space ------------------------------------------------------------------------------------------
    @property
    def current(self) -> Database:
        space = CHAT_SPACE.get()
        if not space or space == self.default_space:
            return self.default
        found = self._open.get(space)
        return found if found is not None else self.open(space)

    @property
    def space(self) -> str:
        return self.current.space

    def open(self, space: str) -> Database:
        """The Database of a space, opened (and its file made or migrated) on first use; the default one for a space
        with no file of its own, or when there is only one file."""
        with self._lock:
            found = self._open.get(space)
            if found is not None:
                return found
            file = space_ids.space_file(space, self._data_dir, self._username) if self.enabled else None
            database = self._by_file.get(file.resolve()) if file is not None else self.default
            if database is None:
                database = self._make(space, file)
            self._open[space] = database
            return database

    def _make(self, space: str, file: Path) -> Database:
        if any(db._connection.in_transaction for db in self._distinct()):
            raise RuntimeError(f"chat space {space} opened inside another space's transaction")
        database = Database(self.default._file, file, lock=self._lock, prepare=False)
        try:
            space_schema.prepare(database._connection, self.default._connection, MAIN_STEPS)
        except BaseException:
            database.close()
            raise
        database.space = space
        database.message_fts = self.default.message_fts and "messages_fts" in space_schema.objects(database._connection)
        database._connection.schema_hook = lambda: self._schema_changed(database)
        self._schema_seen[id(database)] = space_schema.schema_version(database._connection)
        self._by_file[file.resolve()] = database
        logger.info("chat space %s opened (%s)", space, file)
        return database

    def _username(self, user_id: str) -> str:
        rows = self.default.query("SELECT username FROM users WHERE id = ?", (user_id,)) if user_id else []
        return rows[0]["username"] if rows else ""

    def _distinct(self) -> list[Database]:
        return list({id(db): db for db in self._open.values()}.values())

    def _schema_changed(self, source: Database) -> None:
        """A statement on `source` may have changed its file's schema: what the others lack is copied to them."""
        if self._copying:
            return
        others = [db for db in self._distinct() if db is not source]
        version = space_schema.schema_version(source._connection)
        if not others or self._schema_seen.get(id(source)) == version:
            self._schema_seen[id(source)] = version
            return
        self._copying = True
        try:
            for target in others:
                try:
                    space_schema.copy_schema(source._connection, target._connection)
                    self._schema_seen[id(target)] = space_schema.schema_version(target._connection)
                except sqlite3.Error as exc:
                    logger.warning("chat space %s: schema not copied from %s (%s)", target.space, source.space, exc)
            self._schema_seen[id(source)] = version
        finally:
            self._copying = False

    # -- the spaces cross-chat code visits --------------------------------------------------------------------------
    def spaces(self) -> list[str]:
        """The default space, then every registered or open one, each file once."""
        found, seen = [], set()
        candidates = [self.default_space, *(space_ids.registered_spaces(self.default) if self.enabled else ()),
                      *self._open]
        for space in dict.fromkeys(candidates):
            try:
                database = self.open(space)
            except (ValueError, OSError, sqlite3.Error) as exc:
                logger.warning("chat space %s skipped (%s)", space, exc)
                continue
            if id(database) not in seen:
                seen.add(id(database))
                found.append(space)
        return found

    def each_space(self) -> Iterator[str]:
        """Runs the loop's body once in every space (`for space in database.each_space(): ...`)."""
        for space in self.spaces():
            with chat_space(space):
                yield space

    def using(self, space: str | None):
        return chat_space(space)

    # -- Database's API ---------------------------------------------------------------------------------------------
    def transaction(self):
        return self.current.transaction()

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self.current.query(sql, params)

    def migrate(self, steps, store: str) -> int:
        """Another store's steps (the knowledge index): its tables are the framework's, migrated once."""
        return self.default.migrate(steps, store)

    def backup_to(self, target: Path) -> None:
        self.default.backup_to(target)

    def restore_from(self, source: sqlite3.Connection) -> None:
        """The framework's file and the default space replaced (a backup holds them; the other spaces' files are
        restored with their folders)."""
        self.default.restore_from(source)

    def checkpoint(self) -> tuple[int, int, int]:
        result = self.default.checkpoint()
        for database in self._distinct():
            if database is not self.default:
                database.checkpoint()
        return result

    def close(self) -> None:
        for database in self._distinct():
            database.close()

    @property
    def lock(self):
        return self._lock

    @property
    def generation(self) -> int:
        return sum(db.generation for db in self._distinct())

    @generation.setter
    def generation(self, value: int) -> None:             # what a restore does (tests set it by hand)
        self.default.generation += int(value) - self.generation

    @property
    def message_fts(self) -> bool:
        return self.current.message_fts

    @message_fts.setter
    def message_fts(self, value: bool) -> None:
        self.current.message_fts = value

    @property
    def person_file(self) -> Path | None:
        return self.current.person_file

    def __getattr__(self, name: str):
        """Anything else of Database (split_moved, _file, _connection in tests): the current space's."""
        if name.startswith("__") or name in ("default", "_open"):
            raise AttributeError(name)
        return getattr(self.current, name)


__all__ = ["CHAT_SPACE", "ChatSpaces", "chat_space"]
