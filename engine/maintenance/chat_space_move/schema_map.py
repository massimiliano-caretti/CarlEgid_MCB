"""
Which rows of a chat-space file go with a chat or with a long-term memory, read from the file's own schema (never a
fixed list: a table a later release adds is found the same way).

A table of the space's file is tied to one of two roots:

  conversations   by its own conversation_id, or through the row it names (a foreign key, or a column named like
                  one: run_id -> task_runs, message_id -> messages, item_id -> vc_items, document_id ->
                  canvas_documents...), the shortest way first;
  memories        the long-term memories, and what names a memory (memory_versions.memory_id).

source_conversation_id is where a memory was made, not who owns it: the plan (plan.py) decides which memories move.
A table tied to neither (a migration's work table) is reported and left where it is. Full-text indexes and their
shadow tables are never copied: the triggers of the target file fill its index and those of the source empty hers.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

ROOTS = {"conversations": "temp.move_chats", "memories": "temp.move_memories"}
FTS_SHADOWS = ("data", "idx", "content", "docsize", "config")
# a column naming another table's row without a declared foreign key: <column> -> (table, column)
NAMED = {"conversation_id": ("conversations", "id"), "memory_id": ("memories", "id"), "run_id": ("task_runs", "id"),
         "message_id": ("messages", "id"), "after_message_id": ("messages", "id"),
         "partial_message_id": ("messages", "id"), "request_message_id": ("messages", "id"),
         "document_id": ("canvas_documents", "id"), "item_id": ("vc_items", "id")}
NOT_OWNERSHIP = {"source_conversation_id", "user_id", "project_id"}
_ID = re.compile(r"^(\w+)_id$")


@dataclass
class TableLink:
    """How one table reaches its root: `column` IN (SELECT `parent_column` FROM `parent` ...), or the root itself."""
    table: str
    root: str
    column: str = ""
    parent: str = ""
    parent_column: str = ""
    parents: set[str] = field(default_factory=set)        # the tables its foreign keys name (insert them first)


@dataclass
class SchemaMap:
    links: dict[str, TableLink]
    unlinked: list[str]
    order: list[str]                                       # parents before children

    def predicate(self, table: str, schema: str) -> str:
        """The WHERE clause that selects the moving rows of `table` in `schema` (the root ids in the temp tables)."""
        link = self.links[table]
        if not link.column:
            return f"id IN (SELECT id FROM {ROOTS[link.root]})"
        inner = self.predicate(link.parent, schema)
        return f'"{link.column}" IN (SELECT "{link.parent_column}" FROM {schema}."{link.parent}" WHERE {inner})'


def _raw(connection: sqlite3.Connection, sql: str) -> list[tuple]:
    return sqlite3.Connection.execute(connection, sql).fetchall()


def tables(connection: sqlite3.Connection, schema: str) -> list[str]:
    """The ordinary tables of a schema (SQLite's own, full-text indexes and their shadow tables left out)."""
    rows = _raw(connection, f"SELECT name, sql FROM {schema}.sqlite_master WHERE type = 'table' AND sql IS NOT NULL "
                            "AND name NOT LIKE 'sqlite_%'")
    virtual = {name for name, sql in rows if str(sql).upper().startswith("CREATE VIRTUAL")}
    shadows = {f"{name}_{suffix}" for name in virtual for suffix in FTS_SHADOWS}
    return sorted(name for name, _ in rows if name not in virtual and name not in shadows)


def columns(connection: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [row[1] for row in _raw(connection, f'PRAGMA {schema}.table_info("{table}")')]


def _references(connection: sqlite3.Connection, schema: str, table: str, present: set[str]) -> list[tuple[str, str, str]]:
    """(column, parent, parent column) of a table: its foreign keys, then the columns named like one."""
    found = [(row[3], row[2], row[4] or "id") for row in _raw(connection, f'PRAGMA {schema}.foreign_key_list("{table}")')
             if row[2] in present]
    have = {column for column, _, _ in found}
    for column in columns(connection, schema, table):
        if column in have or column in NOT_OWNERSHIP:
            continue
        target = NAMED.get(column)
        if target is None and (match := _ID.match(column)):
            target = next(((name, "id") for name in (f"{match.group(1)}s", match.group(1)) if name in present), None)
        if target is not None and target[0] in present and target[0] != table:
            found.append((column, *target))
    return found


def build(connection: sqlite3.Connection, schema: str) -> SchemaMap:
    """The links of every table of `schema` (module docstring)."""
    present = set(tables(connection, schema))
    links = {root: TableLink(root, root) for root in ROOTS if root in present}
    references = {name: _references(connection, schema, name, present) for name in present}
    changed = True
    while changed:                                         # breadth by rounds: the shortest way to a root wins
        changed = False
        reached = dict(links)
        for name in sorted(present - set(links)):
            direct = [ref for ref in references[name] if ref[0] == "conversation_id" and ref[1] in reached]
            for column, parent, parent_column in direct or references[name]:
                if parent in reached:
                    links[name] = TableLink(name, reached[parent].root, column, parent, parent_column)
                    changed = True
                    break
    for name, link in links.items():
        link.parents = {parent for _, parent, _ in references[name] if parent in links and parent != name}
        if link.parent:
            link.parents.add(link.parent)
    return SchemaMap(links, sorted(present - set(links)), _ordered(links))


def _ordered(links: dict[str, TableLink]) -> list[str]:
    order: list[str] = []
    seen: set[str] = set()

    def visit(name: str, path: tuple[str, ...]) -> None:
        if name in seen or name in path:
            return
        for parent in sorted(links[name].parents):
            visit(parent, (*path, name))
        seen.add(name)
        order.append(name)

    for name in sorted(links):
        visit(name, ())
    return order


__all__ = ["ROOTS", "SchemaMap", "TableLink", "build", "columns", "tables"]
