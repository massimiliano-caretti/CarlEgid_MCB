"""
The move of chats and memories between chat-space files (engine/storage/chat_spaces.py), with the engine stopped.

  prepare()   the engine's own open: the framework's file migrated (numbered steps), each target space's file made
              or migrated with the default space's schema (ChatSpaces.open), then closed;
  execute()   ONE transaction on the framework's file with every source and target file attached: per table, in the
              order of the foreign keys, the moving rows copied with the same values (message seq, ids: what the
              other tables and the full-text indexes name stays right), then deleted from the source, the counts
              compared; the registry (chat_spaces) written in the same transaction. The files are switched to a
              rollback journal for the move (a write-ahead log is atomic per file only: with a rollback journal a
              transaction over attached files is atomic across them) and back to WAL after.

A chat or a memory already in its target is not in the plan any more (plan.py reads the default space): a second
run moves nothing.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from engine.maintenance.chat_space_move import schema_map
from engine.maintenance.chat_space_move.plan import Plan
from engine.storage import space_ids


@dataclass
class Result:
    moved: dict[str, dict[str, int]] = field(default_factory=dict)     # "source -> target" -> table -> rows
    registered: int = 0
    files: dict[str, str] = field(default_factory=dict)                # space -> file


def open_spaces(data_dir: Path, default_space: str):
    """The engine's router on these files (what the engine opens at start, with storage.chat_spaces on)."""
    from engine.core import persons
    from engine.storage.chat_spaces import ChatSpaces
    from engine.storage.database import Database

    person_id = space_ids.parse(default_space)[1]
    person_file = persons.layout(persons.person_dir(Path(data_dir), person_id), person_id).conversations_file
    database = Database(Path(data_dir) / "chat_history.sqlite3", person_file)
    return ChatSpaces(database, Path(data_dir), default_space)


def prepare(data_dir: Path, plan: Plan) -> dict[str, Path]:
    """Every target space's file ready (module docstring); returns space -> file (the default one included)."""
    spaces = open_spaces(data_dir, plan.default_space)
    try:
        found = {plan.default_space: spaces.default.person_file}
        for space in plan.targets():
            database = spaces.open(space)
            if database is spaces.default:
                raise RuntimeError(f"chat space {space} has no file of its own here: nothing can move to it")
            found[space] = database.person_file
        return found
    finally:
        spaces.close()


def _journal(connection: sqlite3.Connection, schemas: list[str], mode: str) -> None:
    for schema in schemas:
        got = connection.execute(f"PRAGMA {schema}.journal_mode = {mode}").fetchone()[0]
        if str(got).lower() != mode.lower():
            raise RuntimeError(f"{schema}: journal mode {got}, not {mode} (another connection is open?)")


def _fill(connection: sqlite3.Connection, table: str, ids: list[str]) -> None:
    connection.execute(f"DELETE FROM {table}")
    connection.executemany(f"INSERT INTO {table} (id) VALUES (?)", [(item,) for item in ids])


def _move_tables(connection: sqlite3.Connection, source: str, target: str) -> dict[str, int]:
    """The rows of temp.move_chats / temp.move_memories from schema `source` to `target` (counts per table)."""
    mapping = schema_map.build(connection, source)
    there = set(schema_map.tables(connection, target))
    counts: dict[str, int] = {}
    for table in mapping.order:
        where = mapping.predicate(table, source)
        n = connection.execute(f'SELECT count(*) FROM {source}."{table}" WHERE {where}').fetchone()[0]
        if not n:
            continue
        if table not in there:
            raise RuntimeError(f"{table}: {n} rows to move and no such table in the target")
        names = schema_map.columns(connection, source, table)
        missing = set(names) - set(schema_map.columns(connection, target, table))
        if missing:
            raise RuntimeError(f"{table}: the target lacks the columns {sorted(missing)}")
        cols = ", ".join(f'"{name}"' for name in names)
        try:
            connection.execute(f'INSERT INTO {target}."{table}" ({cols}) SELECT {cols} FROM {source}."{table}" '
                               f"WHERE {where}")
        except sqlite3.IntegrityError as exc:
            raise RuntimeError(f"{table}: a moving row already exists in the target ({exc})") from exc
        counts[table] = n
    for table in reversed(mapping.order):
        if table not in counts:
            continue
        deleted = connection.execute(f'DELETE FROM {source}."{table}" WHERE {mapping.predicate(table, source)}').rowcount
        if deleted != counts[table]:
            raise RuntimeError(f"{table}: {counts[table]} rows copied, {deleted} deleted")
    return counts


def execute(framework: Path, plan: Plan, files: dict[str, Path]) -> Result:
    """The move (module docstring); `files`: space -> file, from prepare()."""
    result = Result(files={space: str(path) for space, path in files.items()})
    pairs: dict[tuple[str, str], tuple[list[str], list[str]]] = {}
    for chat, target in plan.chats.items():
        pairs.setdefault((plan.default_space, target), ([], []))[0].append(chat)
    for memory, target in plan.memories.items():
        pairs.setdefault((plan.default_space, target), ([], []))[1].append(memory)
    if not pairs:
        return result
    aliases = {space: f"s{index}" for index, space in enumerate(sorted({s for pair in pairs for s in pair}))}
    with closing(sqlite3.connect(framework, isolation_level=None)) as connection:
        _journal(connection, ["main"], "DELETE")
        for space, alias in aliases.items():
            connection.execute(f"ATTACH DATABASE ? AS {alias}", (str(files[space]),))
        schemas = ["main", *aliases.values()]
        _journal(connection, list(aliases.values()), "DELETE")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("CREATE TEMP TABLE move_chats (id TEXT PRIMARY KEY)")
        connection.execute("CREATE TEMP TABLE move_memories (id TEXT PRIMARY KEY)")
        before = {schema: len(connection.execute(f"PRAGMA {schema}.foreign_key_check").fetchall()) for schema in schemas}
        connection.execute("BEGIN IMMEDIATE")
        try:
            for (source, target), (chats, memories) in sorted(pairs.items()):
                _fill(connection, "temp.move_chats", chats)
                _fill(connection, "temp.move_memories", memories)
                result.moved[f"{source} -> {target}"] = _move_tables(connection, aliases[source], aliases[target])
                for chat in chats:
                    if target == plan.default_space:
                        connection.execute("DELETE FROM main.chat_spaces WHERE conversation_id = ?", (chat,))
                    else:
                        space_ids.parse(target)
                        connection.execute("INSERT OR REPLACE INTO main.chat_spaces (conversation_id, space) "
                                           "VALUES (?, ?)", (chat, target))
                    result.registered += 1
            for schema in schemas:
                after = len(connection.execute(f"PRAGMA {schema}.foreign_key_check").fetchall())
                if after > before[schema]:
                    raise RuntimeError(f"{schema}: {after - before[schema]} foreign keys broken by the move")
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        finally:
            _journal(connection, schemas, "WAL")
    return result


__all__ = ["Result", "execute", "open_spaces", "prepare"]
