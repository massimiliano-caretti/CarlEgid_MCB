"""
The shared document database of an artifact (the `db` capability, table artifact_db).

Collections of JSON documents (an object each), shared by everyone who may open the artifact: a poll's votes, a
sign-up sheet, a tracker's rows, a dashboard's numbers. The assistant reads and writes the same documents through the
artifact_data tool (engine/tools/artifacts/artifact_data.py).

  get / list               one document; a collection's documents in id order, a page at a time (`after`)
  query                    simple field filters (eq ne lt lte gt gte in contains, all of them must hold, on a field
                           path "a.b"), an optional order on a field, a page at a time (`offset`)
  set / update / delete    replace / merge the top-level fields / remove one document
  batch                    several writes at once: all of them or none
  collections              the collection names with their document counts

Concurrency: every write runs inside the database's transaction (one at a time, the limits counted inside it, so
two writers can never pass them together); each document carries a version (1, 2, ...) and a write may name the
version it read (`if_version`; 0 = the document must not exist yet): a different one answers 409, nothing written.
The filters reach SQLite as bound parameters (json_extract with a checked path), never as SQL text.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from engine.assistant.artifacts.runtime.access import RuntimeRefused
from engine.core.i18n import msg
from engine.core.ids import utc_now_iso
from engine.storage.database import Database

MAX_DOC_BYTES = 256 * 1024                 # one document's JSON
MAX_DOCS = 10_000                          # documents of one artifact, all collections
MAX_BYTES = 32 * 1024 * 1024               # bytes of one artifact's documents
MAX_COLLECTIONS = 64
DEFAULT_PAGE = 100
MAX_PAGE = 500
MAX_FILTERS = 10
MAX_IN_VALUES = 50
MAX_BATCH = 100
NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")                 # a collection
DOC_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")            # a document
FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}(\.[A-Za-z_][A-Za-z0-9_]{0,63}){0,7}$")
COMPARISONS = {"eq": "=", "ne": "!=", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}
OPERATORS = (*COMPARISONS, "in", "contains")
WRITES = ("set", "update", "delete")
SCALARS = (str, int, float, bool, type(None))


# ------------------------------------------------------------------ #
# Checks of what the page sends
# ------------------------------------------------------------------ #

def _collection(name: Any) -> str:
    if not isinstance(name, str) or not NAME.match(name):
        raise RuntimeRefused(400, msg("A collection name is 1-64 letters, digits, - or _"))
    return name


def _doc_id(doc_id: Any) -> str:
    if not isinstance(doc_id, str) or not DOC_ID.match(doc_id):
        raise RuntimeRefused(400, msg("A document id is 1-128 letters, digits or . : - _"))
    return doc_id


def _field(path: Any) -> str:
    if not isinstance(path, str) or not FIELD.match(path):
        raise RuntimeRefused(400, msg("A field is a name or a path like a.b"))
    return "$." + path


def _encoded(data: Any) -> tuple[str, int]:
    if not isinstance(data, dict):
        raise RuntimeRefused(400, msg("A document is a JSON object"))
    try:
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise RuntimeRefused(400, msg("The value is not JSON")) from exc
    size = len(text.encode("utf-8"))
    if size > MAX_DOC_BYTES:
        raise RuntimeRefused(413, msg("A document is at most {limit} KB", limit=MAX_DOC_BYTES // 1024))
    return text, size


def _page(limit: Any) -> int:
    try:
        return max(1, min(int(limit or DEFAULT_PAGE), MAX_PAGE))
    except (TypeError, ValueError):
        return DEFAULT_PAGE


def _document(row: sqlite3.Row) -> dict[str, Any]:
    return {"collection": row["collection"], "id": row["doc_id"], "data": json.loads(row["data"]),
            "version": row["version"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "updated_by": row["updated_by"]}


def filter_sql(filters: Any) -> tuple[str, list[Any]]:
    """The WHERE text and parameters of the filters [{field, op, value}] (all of them must hold)."""
    if filters in (None, []):
        return "", []
    if not isinstance(filters, list) or len(filters) > MAX_FILTERS:
        raise RuntimeRefused(400, msg("At most {limit} filters", limit=MAX_FILTERS))
    clauses, params = [], []
    for item in filters:
        if not isinstance(item, dict) or item.get("op", "eq") not in OPERATORS:
            raise RuntimeRefused(400, msg("A filter has a field, an op and a value; op is one of {ops}",
                                                ops=", ".join(OPERATORS)))
        path, op, value = _field(item.get("field")), item.get("op", "eq"), item.get("value")
        if op == "in":
            if not isinstance(value, list) or not value or len(value) > MAX_IN_VALUES or \
                    not all(isinstance(one, SCALARS) for one in value):
                raise RuntimeRefused(400, msg("in: a list of 1-{limit} plain values", limit=MAX_IN_VALUES))
            clauses.append(f"json_extract(data, ?) IN ({', '.join('?' * len(value))})")
            params += [path, *value]
        elif not isinstance(value, SCALARS):
            raise RuntimeRefused(400, msg("A filter compares with a plain value (text, number, true / false, null)"))
        elif op == "contains":
            # a text holding the value (any case) or a list holding it as an element
            clauses.append("(instr(lower(json_extract(data, ?)), lower(?)) > 0 OR "
                           "EXISTS (SELECT 1 FROM json_each(data, ?) AS item WHERE item.value = ?))")
            params += [path, value, path, value]
        elif value is None and op in ("eq", "ne"):
            clauses.append(f"json_extract(data, ?) IS {'NOT ' if op == 'ne' else ''}NULL")
            params.append(path)
        else:
            clauses.append(f"json_extract(data, ?) {COMPARISONS[op]} ?")
            params += [path, value]
    return " AND " + " AND ".join(clauses), params


# ------------------------------------------------------------------ #
# The store
# ------------------------------------------------------------------ #

class ArtifactDatabase:
    def __init__(self, database: Database):
        self._db = database

    def get(self, artifact_id: str, collection: str, doc_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM artifact_db WHERE artifact_id = ? AND collection = ? AND doc_id = ?",
                              (artifact_id, _collection(collection), _doc_id(doc_id)))
        return _document(rows[0]) if rows else None

    def list(self, artifact_id: str, collection: str, after: str | None = None, limit: Any = None) -> dict[str, Any]:
        """A page of the collection in id order; `next` = the `after` of the following page (None: the last)."""
        size = _page(limit)
        params: list[Any] = [artifact_id, _collection(collection)]
        where = ""
        if after:
            where, params = " AND doc_id > ?", [*params, _doc_id(after)]
        rows = self._db.query(f"SELECT * FROM artifact_db WHERE artifact_id = ? AND collection = ?{where} "
                              "ORDER BY doc_id LIMIT ?", (*params, size + 1))
        documents = [_document(row) for row in rows[:size]]
        return {"documents": documents, "next": documents[-1]["id"] if len(rows) > size else None}

    def query(self, artifact_id: str, collection: str, filters: Any = None, order_by: str | None = None,
              descending: bool = False, limit: Any = None, offset: Any = 0) -> dict[str, Any]:
        """The documents matching every filter; `next_offset` = the offset of the following page (None: the last)."""
        size = _page(limit)
        try:
            start = max(0, int(offset or 0))
        except (TypeError, ValueError):
            start = 0
        where, params = filter_sql(filters)
        order, order_params = "doc_id", []
        if order_by:
            order, order_params = f"json_extract(data, ?){' DESC' if descending else ''}, doc_id", [_field(order_by)]
        rows = self._db.query(f"SELECT * FROM artifact_db WHERE artifact_id = ? AND collection = ?{where} "
                              f"ORDER BY {order} LIMIT ? OFFSET ?",
                              (artifact_id, _collection(collection), *params, *order_params, size + 1, start))
        documents = [_document(row) for row in rows[:size]]
        return {"documents": documents, "next_offset": start + size if len(rows) > size else None}

    def collections(self, artifact_id: str) -> list[dict[str, Any]]:
        rows = self._db.query("SELECT collection, COUNT(*) AS count FROM artifact_db WHERE artifact_id = ? "
                              "GROUP BY collection ORDER BY collection", (artifact_id,))
        return [{"name": row["collection"], "count": row["count"]} for row in rows]

    def usage(self, artifact_id: str) -> dict[str, int]:
        row = self._db.query("SELECT COUNT(*) AS docs, COALESCE(SUM(size), 0) AS bytes FROM artifact_db "
                             "WHERE artifact_id = ?", (artifact_id,))[0]
        return {"documents": row["docs"], "bytes": row["bytes"], "max_documents": MAX_DOCS, "max_bytes": MAX_BYTES}

    def set(self, artifact_id: str, collection: str, doc_id: str, data: Any, author: str,
            if_version: int | None = None) -> dict[str, Any]:
        return self.batch(artifact_id, [{"op": "set", "collection": collection, "id": doc_id, "data": data,
                                         "if_version": if_version}], author)[0]

    def update(self, artifact_id: str, collection: str, doc_id: str, data: Any, author: str,
               if_version: int | None = None) -> dict[str, Any]:
        return self.batch(artifact_id, [{"op": "update", "collection": collection, "id": doc_id, "data": data,
                                         "if_version": if_version}], author)[0]

    def delete(self, artifact_id: str, collection: str, doc_id: str, author: str,
               if_version: int | None = None) -> bool:
        return self.batch(artifact_id, [{"op": "delete", "collection": collection, "id": doc_id,
                                         "if_version": if_version}], author)[0]["deleted"]

    def batch(self, artifact_id: str, operations: Any, author: str) -> list[dict[str, Any]]:
        """Every write of `operations` [{op, collection, id, data?, if_version?}] in one transaction: all or none.
        A set / update answers the document written, a delete {collection, id, deleted}."""
        if not isinstance(operations, list) or not operations or len(operations) > MAX_BATCH:
            raise RuntimeRefused(400, msg("A batch holds 1-{limit} writes", limit=MAX_BATCH))
        with self._db.transaction() as connection:
            return [self._write(connection, artifact_id, operation, author) for operation in operations]

    # ------------------------------------------------------------------ #

    def _write(self, connection: sqlite3.Connection, artifact_id: str, operation: Any, author: str) -> dict[str, Any]:
        if not isinstance(operation, dict) or operation.get("op") not in WRITES:
            raise RuntimeRefused(400, msg("A write is set, update or delete"))
        collection, doc_id = _collection(operation.get("collection")), _doc_id(operation.get("id"))
        row = connection.execute("SELECT * FROM artifact_db WHERE artifact_id = ? AND collection = ? AND doc_id = ?",
                                 (artifact_id, collection, doc_id)).fetchone()
        expected = operation.get("if_version")
        if expected is not None and (not isinstance(expected, int) or (row["version"] if row else 0) != expected):
            raise RuntimeRefused(409, msg("The document changed meanwhile: read it again"))
        if operation["op"] == "delete":
            if row is not None:
                connection.execute("DELETE FROM artifact_db WHERE artifact_id = ? AND collection = ? AND doc_id = ?",
                                   (artifact_id, collection, doc_id))
            return {"collection": collection, "id": doc_id, "deleted": row is not None}
        data = operation.get("data")
        if operation["op"] == "update":
            if not isinstance(data, dict):
                raise RuntimeRefused(400, msg("A document is a JSON object"))
            data = {**(json.loads(row["data"]) if row else {}), **data}
        text, size = _encoded(data)
        self._check_room(connection, artifact_id, collection, row, size)
        now = utc_now_iso()
        if row is None:
            connection.execute("INSERT INTO artifact_db (artifact_id, collection, doc_id, data, size, version, "
                               "created_at, updated_at, updated_by) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)",
                               (artifact_id, collection, doc_id, text, size, now, now, author))
        else:
            connection.execute("UPDATE artifact_db SET data = ?, size = ?, version = version + 1, updated_at = ?, "
                               "updated_by = ? WHERE artifact_id = ? AND collection = ? AND doc_id = ?",
                               (text, size, now, author, artifact_id, collection, doc_id))
        written = connection.execute("SELECT * FROM artifact_db WHERE artifact_id = ? AND collection = ? AND "
                                     "doc_id = ?", (artifact_id, collection, doc_id)).fetchone()
        return _document(written)

    @staticmethod
    def _check_room(connection: sqlite3.Connection, artifact_id: str, collection: str, row: sqlite3.Row | None,
                    size: int) -> None:
        """The artifact's limits with this write counted (the document's old size given back)."""
        docs, used = connection.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM artifact_db WHERE "
                                        "artifact_id = ?", (artifact_id,)).fetchone()
        if row is None and docs >= MAX_DOCS:
            raise RuntimeRefused(413, msg("The database of this Applice holds at most {limit} documents", limit=MAX_DOCS))
        if used - (row["size"] if row else 0) + size > MAX_BYTES:
            raise RuntimeRefused(413, msg("The database of this Applice holds at most {limit} MB",
                                          limit=MAX_BYTES // (1024 * 1024)))
        if row is None and not connection.execute("SELECT 1 FROM artifact_db WHERE artifact_id = ? AND collection = ? "
                                                  "LIMIT 1", (artifact_id, collection)).fetchone():
            count = connection.execute("SELECT COUNT(DISTINCT collection) FROM artifact_db WHERE artifact_id = ?",
                                       (artifact_id,)).fetchone()[0]
            if count >= MAX_COLLECTIONS:
                raise RuntimeRefused(413, msg("The database of this Applice holds at most {limit} collections",
                                              limit=MAX_COLLECTIONS))
