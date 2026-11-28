"""
The Gallery (UNS-12, interface/js/components/gallery_page.js): one newest-first list of what a user has in CarlEgid,
read where it already lives, never copied:

  chat       conversations          the user's own chats in every chat space (storage.chat_spaces), as the chat list
                                    shows them: never a temporary chat, never an artifact's own chat, archived ones
                                    flagged; the date is the last activity
  image / video / audio / file      the files table: uploads and what CarlEgid made, attached to the user's own
                                    (non-temporary) chats; files of no chat are the system's, listed to the owner only
  artifact   artifacts              the user's own artifacts (the Artifacts page's "mine")
  document   knowledge_files        the documents of the user's own indexed folders (the Documents section; mail and
                                    browsing mirrors are not documents)

page() answers one page with keyset pagination: every source reads at most `limit + 1` rows older than the cursor
through its own index (conversations(user_id, updated_at), artifacts(user_id, updated_at), files(kind, created_at,
id)), the rows are merged by (date, id) and the cursor of the last one shown is the next page's start. The counts per
kind are computed for the first page only. Read-only: nothing here writes.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Callable

from engine.storage import space_routing
from engine.storage.conversation_store.rows import like_literal

FILE_KINDS = ("image", "video", "audio", "file")
# files.kind as the file store writes it (engine/storage/file_store.py guess_kind; NULL in rows of long ago)
STORED_KINDS = {"image": ("image",), "video": ("video",), "audio": ("audio",), "file": ("file", "text", None)}
KINDS = ("chat", *FILE_KINDS, "artifact", "document")
DEFAULT_LIMIT = 60
MAX_LIMIT = 200
MAX_QUERY_CHARS = 100
SEPARATOR = "|"                              # cursor = "<date>|<id>" (ids never hold it)
# The base name of a stored path in SQL: the path without its folder part (rtrim drops every trailing non-"/" char)
BASENAME = "replace({col}, rtrim({col}, replace({col}, '/', '')), '')"


class GalleryError(ValueError):
    """A request the gallery cannot answer (a bad cursor, kind or date): HTTP 400."""


# --------------------------------------------------------------------------- #
# The request
# --------------------------------------------------------------------------- #

def instant(value: str | None) -> str | None:
    """An ISO date or date-time as the stored form (UTC, seconds, "+00:00"); a date alone is that UTC midnight."""
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        raise GalleryError(f"not a date: {str(value)[:40]}") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def kinds_of(value: str | None) -> tuple[str, ...]:
    """'image,video' -> ('image', 'video'); empty = every kind."""
    wanted = tuple(dict.fromkeys(part.strip() for part in str(value or "").split(",") if part.strip()))
    unknown = [kind for kind in wanted if kind not in KINDS]
    if unknown:
        raise GalleryError(f"unknown kind: {unknown[0][:20]}")
    return wanted or KINDS


def cursor_of(value: str | None) -> tuple[str, str] | None:
    if not value:
        return None
    at, separator, item_id = str(value).partition(SEPARATOR)
    if not separator or not item_id:
        raise GalleryError("bad cursor")
    try:
        datetime.fromisoformat(at)                 # kept as sent: it is compared with the stored text
    except ValueError:
        raise GalleryError("bad cursor") from None
    return at, item_id


class Window:
    """The WHERE part every source shares: the name searched, the period [start, end), the rows before the cursor."""

    def __init__(self, query: str, start: str | None, end: str | None, cursor: tuple[str, str] | None):
        self.pattern = f"%{like_literal(query)}%" if query else ""
        self.start, self.end, self.cursor = start, end, cursor

    def clauses(self, at: str, ident: str, name: str, convert: Callable[[str], Any] = str) -> tuple[list[str], list[Any]]:
        """convert: a date as the column `at` stores it (the documents keep whole seconds since 1970)."""
        clauses: list[str] = []
        params: list[Any] = []
        if self.pattern:
            clauses.append(f"{name} LIKE ? ESCAPE '\\'")
            params.append(self.pattern)
        if self.start:
            clauses.append(f"{at} >= ?")
            params.append(convert(self.start))
        if self.end:
            clauses.append(f"{at} < ?")
            params.append(convert(self.end))
        if self.cursor:
            moment = convert(self.cursor[0])
            clauses.append(f"({at} < ? OR ({at} = ? AND {ident} < ?))")
            params += [moment, moment, self.cursor[1]]
        return clauses, params


# --------------------------------------------------------------------------- #
# The sources (each: rows of one kind family, newest first, at most `limit`)
# --------------------------------------------------------------------------- #

def _rows(database, sql: str, params: list[Any]) -> list[dict[str, Any]]:
    try:
        return [dict(row) for row in database.query(sql, tuple(params))]
    except sqlite3.OperationalError as exc:          # a store not made yet in this space (no such table / column)
        if "no such" in str(exc):
            return []
        raise


def _has_table(database, name: str) -> bool:
    return bool(database.query("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)))


def _chats(database, user_id, window: Window, limit: int, counting: bool) -> list[dict[str, Any]]:
    clauses = ["c.temporary = 0", "c.user_id IS ?", "EXISTS (SELECT 1 FROM messages m0 WHERE m0.conversation_id = c.id)"]
    params: list[Any] = [user_id]
    if _has_table(database, "artifact_chats"):
        clauses.append("NOT EXISTS (SELECT 1 FROM artifact_chats ac WHERE ac.conversation_id = c.id)")
    more, extra = window.clauses("c.updated_at", "c.id", "c.title")
    where = " AND ".join(clauses + more)
    if counting:
        return _rows(database, f"SELECT 'chat' AS kind, COUNT(*) AS n FROM conversations c WHERE {where}", params + extra)
    return _rows(database, f"""SELECT 'chat' AS kind, c.id, c.title AS name, c.updated_at AS at, c.id AS chat_id,
                                      c.archived, c.pinned, c.project_id
                               FROM conversations c WHERE {where} ORDER BY c.updated_at DESC, c.id DESC LIMIT ?""",
                 params + extra + [limit])


def _files(database, user_id, owner: bool, kinds: tuple[str, ...], window: Window, limit: int,
           counting: bool) -> list[dict[str, Any]]:
    """The files of the user's chats: one query per stored kind (files.kind IS ?), each walking the index
    files(kind, created_at, id) newest first and stopping after `limit` rows, however many files of other kinds or
    of other users there are; the counts in one pass."""
    chat = "c.temporary = 0 AND c.user_id IS ?"
    if _has_table(database, "artifact_chats"):
        chat += " AND NOT EXISTS (SELECT 1 FROM artifact_chats ac WHERE ac.conversation_id = c.id)"
    visible = f"((c.id IS NOT NULL AND {chat})" + (" OR f.conversation_id IS NULL)" if owner else ")")
    more, extra = window.clauses("f.created_at", "f.id", "f.name")
    source = "files f LEFT JOIN conversations c ON c.id = f.conversation_id"
    if counting:
        bucket = "CASE WHEN f.kind IN ('image', 'video', 'audio') THEN f.kind ELSE 'file' END"
        where = " AND ".join([visible, *more])
        return [row for row in _rows(database, f"SELECT {bucket} AS kind, COUNT(*) AS n FROM {source} WHERE {where} "
                                               "GROUP BY 1", [user_id, *extra]) if row["kind"] in kinds]
    found: list[dict[str, Any]] = []
    for kind in kinds:
        for stored in STORED_KINDS[kind]:
            where = " AND ".join(["f.kind IS ?", visible, *more])
            found += _rows(database, f"""SELECT '{kind}' AS kind, f.id, f.name, f.created_at AS at,
                                                f.conversation_id AS chat_id, c.title AS chat_title, f.mime, f.origin
                                         FROM {source} WHERE {where} ORDER BY f.created_at DESC, f.id DESC LIMIT ?""",
                           [stored, user_id, *extra, limit])
    return found


def _artifacts(database, user_id, window: Window, limit: int, counting: bool) -> list[dict[str, Any]]:
    more, extra = window.clauses("a.updated_at", "a.id", "a.title")
    where = " AND ".join(["a.user_id IS ?", *more])
    if counting:
        return _rows(database, f"SELECT 'artifact' AS kind, COUNT(*) AS n FROM artifacts a WHERE {where}",
                     [user_id, *extra])
    return _rows(database, f"""SELECT 'artifact' AS kind, a.id, a.title AS name, a.updated_at AS at,
                                      a.kind AS detail, a.icon, a.conversation_id AS chat_id
                               FROM artifacts a WHERE {where} ORDER BY a.updated_at DESC, a.id DESC LIMIT ?""",
                 [user_id, *extra, limit])


def _seconds(moment: str) -> int:
    return int(datetime.fromisoformat(moment).timestamp())


def _documents(database, user_id, window: Window, limit: int, counting: bool) -> list[dict[str, Any]]:
    """Sorted by the file's modification time in whole seconds (the stored form of every other date), the name and
    the ISO date computed for the page's rows only."""
    seconds = "CAST(f.mtime AS INTEGER)"
    more, extra = window.clauses(seconds, "f.id", BASENAME.format(col="f.path"), _seconds)
    where = " AND ".join(["s.user_id IS ?", "COALESCE(s.kind, 'folder') = 'folder'", *more])
    source = "knowledge_files f JOIN knowledge_sources s ON s.id = f.source_id"
    if counting:
        return _rows(database, f"SELECT 'document' AS kind, COUNT(*) AS n FROM {source} WHERE {where}",
                     [user_id, *extra])
    return _rows(database, f"""SELECT 'document' AS kind, d.id, {BASENAME.format(col='d.path')} AS name,
                                      strftime('%Y-%m-%dT%H:%M:%S', d.at, 'unixepoch') || '+00:00' AS at, d.path, d.size
                               FROM (SELECT f.id, f.path, f.size, {seconds} AS at FROM {source} WHERE {where}
                                     ORDER BY at DESC, f.id DESC LIMIT ?) d""",
                 [user_id, *extra, limit])


def _collect(database, user_id, owner: bool, kinds: tuple[str, ...], window: Window, limit: int,
             counting: bool) -> list[dict[str, Any]]:
    """Every source asked for, chats and files in every chat space; the artifacts and documents (framework tables)
    once."""
    files = tuple(kind for kind in kinds if kind in FILE_KINDS)

    def per_space(_space: str) -> list[dict[str, Any]]:
        found = _chats(database, user_id, window, limit, counting) if "chat" in kinds else []
        return found + (_files(database, user_id, owner, files, window, limit, counting) if files else [])

    rows = [row for _space, found in space_routing.each(database, per_space) for row in found] \
        if "chat" in kinds or files else []
    target = database.default if space_routing.routed(database) else database
    if "artifact" in kinds:
        rows += _artifacts(target, user_id, window, limit, counting)
    if "document" in kinds:
        rows += _documents(target, user_id, window, limit, counting)
    return rows


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #

def _item(row: dict[str, Any]) -> dict[str, Any]:
    kind = row["kind"]
    item = {"kind": kind, "id": row["id"], "name": row.get("name") or "", "at": row.get("at") or "",
            "chat_id": row.get("chat_id"), "chat_title": row.get("chat_title"), "mime": row.get("mime"),
            "origin": row.get("origin"), "detail": row.get("detail"), "url": "", "thumb": ""}
    if kind in FILE_KINDS:
        item["url"] = f"/api/files/{row['id']}"
        if kind == "image":
            item["thumb"] = f"/api/files/{row['id']}?preview=true"
    elif kind == "chat":
        item.update(archived=bool(row.get("archived")), pinned=bool(row.get("pinned")),
                    project_id=row.get("project_id"))
    elif kind == "document":
        item["path"], item["size"] = row.get("path"), row.get("size")
    elif kind == "artifact":
        item["icon"] = row.get("icon") or ""
    return item


def page(database, user_id: str | None, *, owner: bool = False, kinds: str | None = None, query: str = "",
         date_from: str | None = None, date_to: str | None = None, cursor: str | None = None,
         limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """One page of the gallery: {items, next (the cursor of the following page or None), counts (first page only:
    per kind, with the name and period applied, every kind counted)}."""
    wanted = kinds_of(kinds)
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    text = " ".join(str(query or "").split())[:MAX_QUERY_CHARS]
    start, end = instant(date_from), instant(date_to)
    window = Window(text, start, end, cursor_of(cursor))
    rows = _collect(database, user_id, owner, wanted, window, limit + 1, False)
    rows.sort(key=lambda row: (row.get("at") or "", row["id"]), reverse=True)
    shown = rows[:limit]
    after = f"{shown[-1]['at']}{SEPARATOR}{shown[-1]['id']}" if len(rows) > limit and shown else None
    counts = None
    if window.cursor is None:
        counts = dict.fromkeys(KINDS, 0)
        for row in _collect(database, user_id, owner, KINDS, Window(text, start, end, None), 0, True):
            counts[row["kind"]] = counts.get(row["kind"], 0) + int(row["n"] or 0)
    return {"items": [_item(row) for row in shown], "next": after, "counts": counts}


__all__ = ["DEFAULT_LIMIT", "FILE_KINDS", "GalleryError", "KINDS", "MAX_LIMIT", "cursor_of", "instant", "kinds_of",
           "page"]
