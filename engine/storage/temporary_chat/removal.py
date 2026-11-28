"""
The storage side of the end of a temporary chat (the owner's explicit design: the ONE place where CarlEgid deletes
without a trash). engine/api/chat_deletion.remove_temporary runs the ordinary deletion path, then these: every row of
any table that names the chat (conversation_id / source_conversation_id, in every chat space) and its folder.

Never anything outside <data>/TEMPORARY_CHAT: a chat folder that is a symbolic link, or that resolves outside the
container, or a container that is itself a link or not inside the data folder, is refused and left as it is.

    delete_rows(database, chat)  every row naming the chat
    remove_folder(data, chat)    its folder (True when removed or already absent; only its manifest stays while that
                                 still names paths outside to remove: the sweep tries them again, wipe.retry)
    abandoned / orphans          the chats untouched for N hours, the folders whose chat is gone
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from engine.core.ids import is_valid_id
from engine.core.service_views import ConversationStorage
from engine.storage import space_routing
from engine.storage.temporary_chat import layout as layouts

logger = logging.getLogger(__name__)

CHAT_COLUMNS = ("conversation_id", "source_conversation_id")
FTS5 = re.compile(r"\busing\s+fts5\s*\(", re.I)            # a full-text table (not an fts5vocab view of one)


def _inside(path: str, folder: str) -> bool:
    return path.startswith(folder.rstrip(os.sep) + os.sep)


def safe_target(data_dir: Path | str, conversation_id: str) -> Path | None:
    """The chat's folder when removing it can touch nothing outside TEMPORARY_CHAT; None (refused) otherwise."""
    if not is_valid_id(conversation_id):
        return None
    data = os.path.realpath(data_dir)
    base = layouts.container(data_dir)
    if base.is_symlink() or not _inside(os.path.realpath(base), data):
        return None
    target = base / conversation_id
    if target.is_symlink() or not _inside(os.path.realpath(target), os.path.realpath(base)):
        return None
    return target


def remove_folder(data_dir: Path | str, conversation_id: str) -> bool:
    target = safe_target(data_dir, conversation_id)
    if target is None:
        logger.warning("Temporary chat folder not removed: it is a link or outside TEMPORARY_CHAT (%s)", conversation_id)
        return False
    if not target.exists():
        return True
    from engine.storage.temporary_chat import manifest
    if manifest.pending(target):                  # paths outside still to remove: only its manifest stays (wipe.retry)
        for child in target.iterdir():
            if child.name == manifest.FOLDER:
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        return False
    # rmtree never follows a link inside the tree (it removes the link itself), so nothing outside goes
    shutil.rmtree(target, ignore_errors=True)
    return not target.exists()


def delete_rows(database: Any, conversation_id: str) -> int:
    """
    Every row naming the chat in every table of every database of every chat space (main and attached files); first the
    rows keyed by the chat's own rows (a run's state and events by its run id, a canvas's versions...: a foreign key,
    or a run_id column where a migrated file lacks the key), then the rows naming the chat. The number removed. The
    deletes overwrite the freed bytes (secure_delete) and each full-text index is optimized afterwards: an FTS5 index
    keeps the words of deleted rows in its segments until they are merged.
    """
    def in_this_space() -> int:
        removed = 0
        with database.transaction() as conn:
            tables = _tables(conn)
            conn.execute("PRAGMA secure_delete = ON")
            for (schema, table), info in tables.items():
                for column, parent, key in _children(info, tables):
                    removed += conn.execute(
                        f'DELETE FROM "{schema}"."{table}" WHERE "{column}" IN (SELECT "{key}" FROM "{parent[0]}".'
                        f'"{parent[1]}" WHERE conversation_id = ?)', (conversation_id,)).rowcount
            for (schema, table), info in tables.items():
                for column in CHAT_COLUMNS:
                    if column in info["columns"]:
                        removed += conn.execute(f'DELETE FROM "{schema}"."{table}" WHERE "{column}" = ?',
                                                (conversation_id,)).rowcount
            for (schema, table), info in tables.items():
                if info["fts5"]:
                    conn.execute(f'INSERT INTO "{schema}"."{table}"("{table}") VALUES (\'optimize\')')
            conn.execute("PRAGMA secure_delete = OFF")
        return removed
    return sum(space_routing.gather(database, in_this_space))


def _tables(conn) -> dict[tuple[str, str], dict]:
    """(schema, table) -> its columns, foreign keys (column, parent table, parent column) and whether it is FTS5."""
    found: dict[tuple[str, str], dict] = {}
    for schema in [row[1] for row in conn.execute("PRAGMA database_list").fetchall() if row[1] != "temp"]:
        for name, sql in conn.execute(f'SELECT name, sql FROM "{schema}".sqlite_master WHERE type = \'table\' '
                                      "AND name NOT LIKE 'sqlite_%'").fetchall():
            found[(schema, name)] = {
                "columns": {row[1] for row in conn.execute(f'PRAGMA "{schema}".table_info("{name}")').fetchall()},
                "keys": [(row[3], str(row[2]), row[4] or "id") for row in
                         conn.execute(f'PRAGMA "{schema}".foreign_key_list("{name}")').fetchall()],
                "fts5": bool(FTS5.search(str(sql or "")))}
    return found


def _children(info: dict, tables: dict) -> list[tuple[str, tuple[str, str], str]]:
    """(column, parent (schema, table), parent column) for each key of a table that leads to a chat's row."""
    parents = {name: key for key, value in tables.items() for name in [key[1]] if "conversation_id" in value["columns"]}
    links = [(column, parents[parent], key) for column, parent, key in info["keys"] if parent in parents]
    if "run_id" in info["columns"] and "task_runs" in parents and not any(c == "run_id" for c, _, _ in links) \
            and "conversation_id" not in info["columns"]:
        links.append(("run_id", parents["task_runs"], "id"))      # a migrated file without the foreign key
    return links


def abandoned(database: Any, hours: float) -> list[tuple[str, str]]:
    """(space, chat id) of the temporary chats untouched for `hours`."""
    limit = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    found = space_routing.each(database, lambda _space: [row["id"] for row in database.query(
        "SELECT id FROM conversations WHERE temporary = 1 AND updated_at < ?", (limit,))])
    return [(space, cid) for space, ids in found for cid in ids]


def orphans(services: ConversationStorage) -> list[str]:
    """Chat folders under TEMPORARY_CHAT whose chat no longer exists in any space (a crash during a removal)."""
    base = layouts.container(services.settings.paths.data_dir)
    if not base.is_dir() or base.is_symlink():
        return []
    names = [entry.name for entry in base.iterdir() if is_valid_id(entry.name)]
    return [name for name in names if not space_routing.known(services.database, name)]
