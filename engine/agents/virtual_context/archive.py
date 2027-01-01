"""
Session archive of the virtual context: what left the context window of a chat, kept word for word.

Every item is something the window no longer shows in full:
  - a tool output masked by the block policy (or an older copy of a file superseded by a later read),
  - a message dropped by a block trim (user request, answer, tool call, tool output),
  - a step note or a turn note dropped at a compaction.
An item has a per-chat NUMBER (the handle the model sees: recall_context(17)), its metadata (turn, step, tool,
path, size) and is cut into chunks (code by function/class, text by paragraph) that the BM25 index and the
embeddings search. The tables are created on first use and go away with the chat (ON DELETE CASCADE).
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import PurePosixPath

from engine.core.ids import utc_now_iso

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS vc_items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    number          INTEGER NOT NULL,          -- handle shown to the model, per chat (1, 2, 3...)
    source_key      TEXT NOT NULL,             -- message id, step-note-<id>, turn-note-<message id>
    message_id      TEXT REFERENCES messages(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL,             -- tool | user | assistant | step_note | turn_note
    reason          TEXT NOT NULL,             -- masked | superseded | trimmed | note_dropped
    tool_name       TEXT,
    path            TEXT,
    arguments       TEXT,                      -- JSON of the tool call (tool outputs)
    turn            INTEGER,
    step            INTEGER,
    seq             REAL,
    tokens          INTEGER NOT NULL,
    searchable      INTEGER NOT NULL DEFAULT 1, -- 0: recall results and recall notes (copies of other items)
    text            TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (conversation_id, source_key),
    UNIQUE (conversation_id, number)
);
CREATE TABLE IF NOT EXISTS vc_chunks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id         INTEGER NOT NULL REFERENCES vc_items(id) ON DELETE CASCADE,
    conversation_id TEXT NOT NULL,
    position        INTEGER NOT NULL,
    label           TEXT NOT NULL DEFAULT '',
    text            TEXT NOT NULL,
    embedding       BLOB                       -- float32, NULL until computed (deferred, batched)
);
CREATE INDEX IF NOT EXISTS idx_vc_chunks_conversation ON vc_chunks(conversation_id, id);
CREATE INDEX IF NOT EXISTS idx_vc_chunks_item ON vc_chunks(item_id);
CREATE TABLE IF NOT EXISTS vc_blocks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    first_seq       REAL NOT NULL,
    last_seq        REAL NOT NULL,
    first_number    INTEGER,
    last_number     INTEGER,
    line            TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vc_blocks_conversation ON vc_blocks(conversation_id, id);
"""

CHARS_PER_TOKEN = 3.5
MAX_CACHED_NUMBERS = 20000               # (chat, source key) -> number cache: the database holds them all
CHUNK_TOKENS = 320                     # target size of a chunk
CHUNK_CHARS = int(CHUNK_TOKENS * CHARS_PER_TOKEN)
MIN_CHUNK_CHARS = 200                  # smaller code segments are merged with their neighbours
CODE_EXTENSIONS = {
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".ts", ".tsx", ".java", ".kt", ".go", ".rs", ".c", ".h", ".cc", ".cpp",
    ".hpp", ".cs", ".rb", ".php", ".swift", ".scala", ".lua", ".sh", ".bash", ".r", ".jl", ".dart", ".vue", ".svelte",
}
# Line-number prefix of read_file ("   12  code", "   12 (continued)  code")
NUMBERED_LINE = re.compile(r"^\s*\d+(?: \(continued\))?  ")
# Start of a top-level (or first-level) definition, in the common languages
DEFINITION = re.compile(
    r"^(?:\s{0,4})(?:@\w|(?:async\s+)?def\s|class\s|function[\s*]|export\s|(?:pub(?:\(\w+\))?\s+)?(?:async\s+)?fn\s|"
    r"func\s|impl\b|struct\s|enum\s|interface\s|trait\s|type\s+\w+\s*[=<{]|module\s|(?:public|private|protected)\s|"
    r"const\s+\w+\s*=\s*(?:async\s*)?\(|let\s+\w+\s*=\s*(?:async\s*)?\()")
SYMBOL_NAME = re.compile(r"(?:def|class|function|fn|func|struct|enum|interface|trait|type|impl|const|let)\s+\*?([A-Za-z_]\w*)")


@dataclass
class Chunk:
    label: str
    text: str


def estimate_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN)


# --------------------------------------------------------------------------- #
# Chunking
# --------------------------------------------------------------------------- #

def looks_like_code(text: str, path: str | None) -> bool:
    if path and PurePosixPath(path).suffix.lower() in CODE_EXTENSIONS:
        return True
    lines = [line for line in text.splitlines()[:80] if line.strip()]
    if not lines:
        return False
    stripped = [NUMBERED_LINE.sub("", line) for line in lines]
    definitions = sum(1 for line in stripped if DEFINITION.match(line))
    return definitions >= 2


def chunk_text(text: str, path: str | None = None) -> list[Chunk]:
    """Code: by function/class (small ones merged, big ones split by lines); text: by paragraph."""
    if not text.strip():
        return []
    if len(text) <= CHUNK_CHARS:
        return [Chunk(_label_of(text, path), text)]
    if looks_like_code(text, path):
        return _chunk_code(text, path)
    return _chunk_paragraphs(text)


def _label_of(text: str, path: str | None) -> str:
    for line in text.splitlines()[:40]:
        match = SYMBOL_NAME.search(NUMBERED_LINE.sub("", line))
        if match and DEFINITION.match(NUMBERED_LINE.sub("", line)):
            return f"{PurePosixPath(path).name + ': ' if path else ''}{match.group(1)}"
    return PurePosixPath(path).name if path else ""


def _chunk_code(text: str, path: str | None) -> list[Chunk]:
    lines = text.split("\n")
    segments: list[list[str]] = [[]]
    for line in lines:
        content = NUMBERED_LINE.sub("", line)
        if DEFINITION.match(content) and segments[-1] and not _is_decorated(segments[-1]):
            segments.append([])
        segments[-1].append(line)
    chunks: list[Chunk] = []
    pending: list[str] = []
    for segment in segments:
        body = "\n".join(segment)
        if pending and len("\n".join(pending)) + len(body) > CHUNK_CHARS:
            chunks += _split_lines("\n".join(pending), path)
            pending = []
        pending += segment
        if len("\n".join(pending)) >= MIN_CHUNK_CHARS and len("\n".join(pending)) >= CHUNK_CHARS // 2:
            chunks += _split_lines("\n".join(pending), path)
            pending = []
    if pending:
        chunks += _split_lines("\n".join(pending), path)
    return [c for c in chunks if c.text.strip()]


def _is_decorated(segment: list[str]) -> bool:
    """A decorator line opens the segment of the definition that follows it."""
    return len(segment) <= 3 and all(NUMBERED_LINE.sub("", line).lstrip().startswith("@") for line in segment if line.strip())


def _split_lines(text: str, path: str | None) -> list[Chunk]:
    if len(text) <= CHUNK_CHARS * 1.5:
        return [Chunk(_label_of(text, path), text)]
    chunks, current = [], []
    for line in text.split("\n"):
        while len(line) > CHUNK_CHARS:                    # one huge line (minified code, data)
            if current:
                chunks.append("\n".join(current))
                current = []
            chunks.append(line[:CHUNK_CHARS])
            line = line[CHUNK_CHARS:]
        if current and len("\n".join(current)) + len(line) > CHUNK_CHARS:
            chunks.append("\n".join(current))
            current = []
        current.append(line)
    if current:
        chunks.append("\n".join(current))
    return [Chunk(_label_of(body, path), body) for body in chunks]


def _chunk_paragraphs(text: str) -> list[Chunk]:
    paragraphs = re.split(r"\n\s*\n", text)
    chunks, current = [], ""
    for paragraph in paragraphs:
        if len(paragraph) > CHUNK_CHARS:
            if current:
                chunks.append(current)
                current = ""
            chunks += [c.text for c in _split_lines(paragraph, None)]
            continue
        if current and len(current) + len(paragraph) + 2 > CHUNK_CHARS:
            chunks.append(current)
            current = ""
        current = f"{current}\n\n{paragraph}" if current else paragraph
    if current:
        chunks.append(current)
    return [Chunk("", body) for body in chunks if body.strip()]


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

WHEN = "; 'today' / 'tomorrow' in an item mean the day it was written"      # the recall note's header
# An item with the time its message was written (an item without a message, or a deleted one: no time)
ITEM_SELECT = ("SELECT i.*, (SELECT m.created_at FROM messages m WHERE m.id = i.message_id) AS said_at "
               "FROM vc_items i")


@dataclass
class ArchivedItem:
    number: int
    kind: str
    reason: str
    tool_name: str | None
    path: str | None
    turn: int | None
    step: int | None
    tokens: int
    text: str
    seq: float | None = None
    arguments: str | None = None
    said_at: str | None = None          # when its message was written (messages.created_at), not when archived

    def written(self) -> str:
        """", written Fri 06/03/2026 18:00 (yesterday)": a recalled "tomorrow" is relative to that day (a
        "domani" of yesterday, recalled undated, would be told as the day after today)."""
        from engine.core.awareness.time_awareness import compact_timestamp, local_now, parse_iso_to_local

        moment = parse_iso_to_local(self.said_at) if self.said_at else None
        if moment is None:
            return ""
        days = (local_now().date() - moment.date()).days
        when = "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago" if days > 1 else ""
        return f", written {compact_timestamp(moment)}" + (f" ({when})" if when else "")


class SessionArchive:
    """SQLite store of the archived items of every chat (the engine database; tables created on first use)."""

    def __init__(self, database):
        self._db = database
        self._ready = 0                            # 1 + database generation the tables were checked for
        self._lock = threading.RLock()
        self._numbers: "OrderedDict[tuple[str, str], int]" = OrderedDict()   # (chat, source key) -> number (every step)
        self.version: dict[str, int] = {}                     # chat -> changes (the search index rebuilds on change)

    def _ensure(self) -> None:
        generation = getattr(self._db, "generation", 0)
        if self._ready == generation + 1:
            return
        with self._lock:                          # first use, or the database was restored from a backup
            with self._db.transaction() as conn:
                conn.executescript(SCHEMA)
            if self._ready:
                self._numbers.clear()
                self.version.clear()
            self._ready = generation + 1

    def ready(self) -> None:
        """The tables made or checked now, not at the first message."""
        self._ensure()

    def number_of(self, conversation_id: str, source_key: str) -> int | None:
        key = (conversation_id, source_key)
        with self._lock:
            number = self._numbers.get(key)
            if number is not None:
                self._numbers.move_to_end(key)
                return number
        self._ensure()
        rows = self._db.query("SELECT number FROM vc_items WHERE conversation_id = ? AND source_key = ?",
                              (conversation_id, source_key))
        if rows:
            number = int(rows[0]["number"])
            self._remember_number(key, number)
            return number
        return None

    def _remember_number(self, key: tuple[str, str], number: int) -> None:
        """Bounded cache (least recent first out): a forgotten number is read again from the database."""
        with self._lock:
            self._numbers[key] = number
            self._numbers.move_to_end(key)
            while len(self._numbers) > MAX_CACHED_NUMBERS:
                self._numbers.popitem(last=False)

    def add(self, conversation_id: str, source_key: str, *, kind: str, reason: str, text: str,
            message_id: str | None = None, tool_name: str | None = None, path: str | None = None,
            arguments: dict | None = None, turn: int | None = None, step: int | None = None, seq: float | None = None,
            searchable: bool = True) -> int | None:
        """Archives an item once (same source key = same item, same number). Returns its number."""
        existing = self.number_of(conversation_id, source_key)
        if existing is not None:
            return existing
        if not text.strip():
            return None
        chunks = chunk_text(text, path) if searchable else []
        try:
            with self._lock, self._db.transaction() as conn:
                row = conn.execute("SELECT COALESCE(MAX(number), 0) + 1 FROM vc_items WHERE conversation_id = ?",
                                   (conversation_id,)).fetchone()
                number = int(row[0])
                cursor = conn.execute(
                    """INSERT INTO vc_items (conversation_id, number, source_key, message_id, kind, reason, tool_name,
                       path, arguments, turn, step, seq, tokens, searchable, text, created_at)
                       SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                       WHERE EXISTS (SELECT 1 FROM conversations WHERE id = ?)""",
                    (conversation_id, number, source_key, message_id, kind, reason, tool_name, path,
                     json.dumps(arguments, ensure_ascii=False) if arguments else None, turn, step, seq,
                     estimate_tokens(text), int(searchable), text, utc_now_iso(), conversation_id))
                if not cursor.rowcount:
                    return None
                item_id = cursor.lastrowid
                conn.executemany(
                    "INSERT INTO vc_chunks (item_id, conversation_id, position, label, text) VALUES (?, ?, ?, ?, ?)",
                    [(item_id, conversation_id, index, chunk.label, chunk.text) for index, chunk in enumerate(chunks)])
        except Exception as exc:                  # e.g. the message was deleted meanwhile: only the archive suffers
            logger.warning("Virtual context: item not archived: %s", exc)
            return None
        self._remember_number((conversation_id, source_key), number)
        self.version[conversation_id] = self.version.get(conversation_id, 0) + 1
        return number

    def item(self, conversation_id: str, number: int) -> ArchivedItem | None:
        self._ensure()
        rows = self._db.query(f"{ITEM_SELECT} WHERE i.conversation_id = ? AND i.number = ?", (conversation_id, number))
        return _item(rows[0]) if rows else None

    def items_between(self, conversation_id: str, first: int, last: int) -> list[ArchivedItem]:
        self._ensure()
        rows = self._db.query(f"{ITEM_SELECT} WHERE i.conversation_id = ? AND i.number BETWEEN ? AND ? ORDER BY i.number",
                              (conversation_id, first, last))
        return [_item(row) for row in rows]

    def chunks(self, conversation_id: str, after_id: int = 0) -> list[dict]:
        """Searchable chunks of a chat (with their item's metadata), in archive order."""
        self._ensure()
        rows = self._db.query(
            """SELECT c.id, c.item_id, c.position, c.label, c.text, i.number, i.kind, i.tool_name, i.path, i.turn, i.step
               FROM vc_chunks c JOIN vc_items i ON i.id = c.item_id
               WHERE c.conversation_id = ? AND c.id > ? AND i.searchable = 1 ORDER BY c.id""", (conversation_id, after_id))
        return [dict(row) for row in rows]

    def chunk_count(self, conversation_id: str, up_to_id: int) -> int:
        """Searchable chunks of a chat up to an id (the search index compares it with its own size)."""
        self._ensure()
        row = self._db.query(
            """SELECT COUNT(*) AS n FROM vc_chunks c JOIN vc_items i ON i.id = c.item_id
               WHERE c.conversation_id = ? AND c.id <= ? AND i.searchable = 1""", (conversation_id, up_to_id))[0]
        return int(row["n"])

    def chunks_without_embedding(self, conversation_id: str, limit: int) -> list[dict]:
        self._ensure()
        rows = self._db.query(
            """SELECT c.id, c.label, c.text FROM vc_chunks c JOIN vc_items i ON i.id = c.item_id
               WHERE c.conversation_id = ? AND c.embedding IS NULL AND i.searchable = 1 ORDER BY c.id LIMIT ?""",
            (conversation_id, limit))
        return [dict(row) for row in rows]

    def save_embeddings(self, pairs: list[tuple[int, bytes]]) -> None:
        if not pairs:
            return
        with self._db.transaction() as conn:
            conn.executemany("UPDATE vc_chunks SET embedding = ? WHERE id = ?", [(blob, chunk_id) for chunk_id, blob in pairs])

    def embeddings(self, chunk_ids: list[int]) -> dict[int, bytes]:
        if not chunk_ids:
            return {}
        marks = ",".join("?" * len(chunk_ids))
        rows = self._db.query(f"SELECT id, embedding FROM vc_chunks WHERE id IN ({marks}) AND embedding IS NOT NULL",
                              tuple(chunk_ids))
        return {int(row["id"]): row["embedding"] for row in rows}

    def stats(self, conversation_id: str) -> tuple[int, int]:
        """(archived items, their tokens)."""
        self._ensure()
        row = self._db.query("SELECT COUNT(*) AS n, COALESCE(SUM(tokens), 0) AS t FROM vc_items "
                             "WHERE conversation_id = ? AND searchable = 1", (conversation_id,))[0]
        return int(row["n"]), int(row["t"])

    # Blocks of trimmed history (one line each in the session index)

    def last_block_seq(self, conversation_id: str) -> float:
        self._ensure()
        row = self._db.query("SELECT MAX(last_seq) AS s FROM vc_blocks WHERE conversation_id = ?", (conversation_id,))[0]
        return float(row["s"]) if row["s"] is not None else float("-inf")

    def add_block(self, conversation_id: str, first_seq: float, last_seq: float, first_number: int | None,
                  last_number: int | None, line: str) -> None:
        try:
            with self._db.transaction() as conn:
                conn.execute(
                    """INSERT INTO vc_blocks (conversation_id, first_seq, last_seq, first_number, last_number, line, created_at)
                       SELECT ?, ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM conversations WHERE id = ?)""",
                    (conversation_id, first_seq, last_seq, first_number, last_number, line, utc_now_iso(), conversation_id))
        except Exception as exc:
            logger.warning("Virtual context: block not saved: %s", exc)

    def blocks(self, conversation_id: str, before_seq: float) -> list[dict]:
        self._ensure()
        rows = self._db.query("SELECT * FROM vc_blocks WHERE conversation_id = ? AND last_seq < ? ORDER BY id",
                              (conversation_id, before_seq))
        return [dict(row) for row in rows]


def _item(row) -> ArchivedItem:
    return ArchivedItem(number=int(row["number"]), kind=row["kind"], reason=row["reason"], tool_name=row["tool_name"],
                        path=row["path"], turn=row["turn"], step=row["step"], tokens=int(row["tokens"]), text=row["text"],
                        seq=row["seq"], arguments=row["arguments"],
                        said_at=row["said_at"] if "said_at" in row.keys() else None)
