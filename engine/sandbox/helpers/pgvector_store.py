"""
Helper run in CarlEgid's PostgreSQL venv (~/.local/opt/carlegid-pg: psycopg + pgvector, docs/INSTALL.md): the
vector store of the document collections on a PostgreSQL server with the pgvector extension (FEAT-22,
engine/knowledge/vector_stores/pgvector_store.py, knowledge.pgvector). The engine never imports a Postgres client.

    python pgvector_store.py --serve

The server is named by CARLEGID_PG_DSN (no password in it) and the password, when one is needed, comes in PGPASSWORD
(read by the engine from its password file): neither is ever on the command line. Requests arrive on stdin, one JSON
object per line ({"op": ..., ...}); each gets a line "@@RESULT {json}": {"ok": true, ...} or {"ok": false,
"error"}. The first line is "@@RESULT {"ready": true, ...}" (or {"ready": false, "error"}); it exits when stdin closes.

Schema (created on first use, idempotent): carlegid_namespaces (namespace, model, dims, updated_at) and one table of
records per vector size, carlegid_chunks_d<dims> (namespace, chunk_id) -> ids, payload, origin (the computer whose
index wrote it) and embedding vector(dims), with an HNSW index on the inner product (the vectors are unit length: inner product = cosine) and a (namespace,
source_id) index. A search of a namespace up to `exact_below` records is an exact scan; a larger one walks the HNSW
index with hnsw.ef_search and iterative scans (pgvector >= 0.8), so a filtered search still returns k records.
"""

import json
import os
import sys
import time

RESULT_PREFIX = "@@RESULT "
RESULTS = sys.stdout
PAYLOAD = ("source_id", "file_id", "chunk_index", "path", "location", "header", "text", "title", "author", "doc_date")
HNSW_M, HNSW_EF_CONSTRUCTION = 16, 64
PLAIN_MAX_BYTES = 6000                 # a vector up to this size stays in its row (1,500 dimensions: bge-m3's 1,024 too)


def answer(data: dict) -> None:
    RESULTS.write("\n" + RESULT_PREFIX + json.dumps(data) + "\n")
    RESULTS.flush()


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #

def table(dims: int) -> str:
    return f"carlegid_chunks_d{int(dims)}"


def ensure_base(conn) -> None:
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    conn.execute("""CREATE TABLE IF NOT EXISTS carlegid_namespaces (
        namespace text PRIMARY KEY, model text NOT NULL, dims integer NOT NULL, records bigint NOT NULL DEFAULT 0,
        updated_at timestamptz NOT NULL DEFAULT now())""")


def ensure_table(conn, dims: int) -> None:
    name = table(dims)
    if conn.execute("SELECT to_regclass(%s)", (name,)).fetchone()[0] is not None:
        return
    conn.execute(f"""CREATE TABLE {name} (
        namespace text NOT NULL, chunk_id text NOT NULL, source_id text NOT NULL, file_id text NOT NULL,
        chunk_index integer NOT NULL, path text NOT NULL, location text, header text, text text NOT NULL, title text,
        author text, doc_date text, origin text NOT NULL DEFAULT '', embedding vector({int(dims)}) NOT NULL,
        PRIMARY KEY (namespace, chunk_id))""")
    if dims * 4 <= PLAIN_MAX_BYTES:
        # Kept in the row, uncompressed: an exact scan reads no TOAST (a vector of floats hardly compresses anyway)
        conn.execute(f"ALTER TABLE {name} ALTER COLUMN embedding SET STORAGE PLAIN")
    conn.execute(f"CREATE INDEX IF NOT EXISTS {name}_source ON {name} (namespace, source_id)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS {name}_hnsw ON {name} USING hnsw (embedding vector_ip_ops) "
                 f"WITH (m = {HNSW_M}, ef_construction = {HNSW_EF_CONSTRUCTION})")


def namespace_info(conn, namespace: str) -> tuple[str, int, int] | None:
    """(model, vector size, records) of a namespace, None when it holds nothing."""
    row = conn.execute("SELECT model, dims, records FROM carlegid_namespaces WHERE namespace = %s",
                       (namespace,)).fetchone()
    return (row[0], int(row[1]), int(row[2])) if row else None


def checked(conn, namespace: str, model: str | None) -> int | None:
    """The namespace's vector size (None: no such namespace); refuses vectors of another embedding model."""
    info = namespace_info(conn, namespace)
    if info is None:
        return None
    if model and info[0] != model:
        raise ValueError(f"the namespace holds vectors of {info[0]}, not {model}")
    return info[1]


# --------------------------------------------------------------------------- #
# Operations
# --------------------------------------------------------------------------- #

def op_health(conn, request: dict) -> dict:
    version = conn.execute("SELECT current_setting('server_version')").fetchone()[0]
    row = conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
    count = conn.execute("SELECT COUNT(*) FROM carlegid_namespaces").fetchone()[0]
    return {"server_version": version, "vector_version": row[0] if row else None, "namespaces": int(count)}


def op_add(conn, request: dict) -> dict:
    import numpy as np

    namespace, model, records = request["namespace"], request["model"], request["records"]
    if not records:
        return {"added": 0}
    dims = len(records[0]["embedding"])
    if any(len(r["embedding"]) != dims for r in records):
        raise ValueError("records of different vector sizes in one request")
    with conn.transaction():
        known = checked(conn, namespace, model)
        if known is not None and known != dims:
            raise ValueError(f"the namespace holds vectors of size {known}, not {dims}")
        ensure_table(conn, dims)
        conn.execute("INSERT INTO carlegid_namespaces (namespace, model, dims) VALUES (%s, %s, %s) "
                     "ON CONFLICT (namespace) DO UPDATE SET updated_at = now()", (namespace, model, dims))
        before = conn.execute(f"SELECT COUNT(*) FROM {table(dims)} WHERE namespace = %s", (namespace,)).fetchone()[0]
        origin = str(request.get("origin") or "")
        with conn.cursor() as cursor:
            cursor.executemany(
                f"INSERT INTO {table(dims)} (namespace, chunk_id, {', '.join(PAYLOAD)}, origin, embedding) VALUES "
                f"(%s, %s, {', '.join(['%s'] * len(PAYLOAD))}, %s, %s) ON CONFLICT (namespace, chunk_id) DO NOTHING",
                [(namespace, r["chunk_id"], *(r.get(name) for name in PAYLOAD), origin,
                  np.asarray(r["embedding"], dtype=np.float32)) for r in records])
        after = conn.execute(f"SELECT COUNT(*) FROM {table(dims)} WHERE namespace = %s", (namespace,)).fetchone()[0]
        conn.execute("UPDATE carlegid_namespaces SET records = %s WHERE namespace = %s", (after, namespace))
    return {"added": int(after - before)}


def op_delete(conn, request: dict) -> dict:
    namespace, ids = request["namespace"], request.get("chunk_ids")
    with conn.transaction():
        dims = checked(conn, namespace, None)
        if dims is None:
            return {"deleted": 0}
        if ids is None:
            removed = conn.execute(f"DELETE FROM {table(dims)} WHERE namespace = %s", (namespace,)).rowcount
            conn.execute("DELETE FROM carlegid_namespaces WHERE namespace = %s", (namespace,))
        else:
            removed = conn.execute(f"DELETE FROM {table(dims)} WHERE namespace = %s AND chunk_id = ANY(%s)",
                                   (namespace, list(ids))).rowcount
            conn.execute("UPDATE carlegid_namespaces SET records = records - %s, updated_at = now() WHERE namespace = %s",
                         (removed, namespace))
    return {"deleted": int(removed)}


def op_count(conn, request: dict) -> dict:
    info = namespace_info(conn, request["namespace"])
    return {"count": info[2] if info else 0}


def op_keys(conn, request: dict) -> dict:
    dims = checked(conn, request["namespace"], None)
    if dims is None:
        return {"keys": {}}
    origin = request.get("origin")
    only = " AND origin = %s" if origin is not None else ""
    rows = conn.execute(f"SELECT chunk_id, source_id FROM {table(dims)} WHERE namespace = %s{only}",
                        (request["namespace"], *([origin] if origin is not None else [])))
    return {"keys": {chunk_id: source_id for chunk_id, source_id in rows}}


def op_fetch(conn, request: dict) -> dict:
    namespace = request["namespace"]
    dims = checked(conn, namespace, None)
    if dims is None:
        return {"records": [], "model": None}
    rows = conn.execute(f"SELECT chunk_id, {', '.join(PAYLOAD)}, embedding FROM {table(dims)} "
                        f"WHERE namespace = %s AND chunk_id = ANY(%s)", (namespace, list(request["chunk_ids"])))
    records = []
    for row in rows:
        record = {"chunk_id": row[0], **dict(zip(PAYLOAD, row[1:-1]))}
        vector = row[-1]                                  # pgvector's Vector (0.4+) or a numpy array (older)
        record["embedding"] = vector.to_list() if hasattr(vector, "to_list") else [float(x) for x in vector]
        records.append(record)
    return {"records": records, "model": namespace_info(conn, namespace)[0]}


def _filters(request: dict) -> tuple[str, list]:
    """The scope (contract.Scope): only some sources; this computer's records only for the collection's sources."""
    sql, params = "", []
    if request.get("sources") is not None:
        sql += " AND source_id = ANY(%s)"
        params.append(list(request["sources"]))
    if request.get("origin"):
        sql += " AND NOT (origin = %s AND NOT (source_id = ANY(%s)))"
        params += [request["origin"], list(request.get("origin_sources") or [])]
    return sql, params


def op_search(conn, request: dict) -> dict:
    import numpy as np

    namespace, k = request["namespace"], max(1, int(request["k"]))
    dims = checked(conn, namespace, request.get("model"))
    vectors = [np.asarray(v, dtype=np.float32) for v in request["vectors"]]
    if dims is None:
        return {"rankings": [[] for _ in vectors], "scores": {}, "rows": {}, "empty": True, "exact": False}
    name = table(dims)
    where, params = _filters(request)
    columns = f"chunk_id, {', '.join(PAYLOAD)}, -(embedding <#> %s) AS score"
    rankings, rows, extra = [], {}, {}
    with conn.transaction():
        total = namespace_info(conn, namespace)[2]
        exact = total <= int(request.get("exact_below") or 0)
        if exact:
            conn.execute("SET LOCAL enable_indexscan = off")     # the (namespace) scan, every distance computed
        else:
            conn.execute(f"SET LOCAL hnsw.ef_search = {max(k, int(request.get('ef_search') or 100))}")
            conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
            # The HNSW index, never a full scan the planner may prefer on a small table or at a high ef_search
            # (measured: 55 ms instead of 5 at 10,000 records)
            conn.execute("SET LOCAL enable_seqscan = off")
            conn.execute("SET LOCAL enable_bitmapscan = off")
        for vector in vectors:
            if vector.shape[0] != dims:
                rankings.append([])
                continue
            found = conn.execute(f"SELECT {columns} FROM {name} WHERE namespace = %s{where} "
                                 f"ORDER BY embedding <#> %s LIMIT %s", (vector, namespace, *params, vector, k)).fetchall()
            ranking = []
            for row in found:
                rows[row[0]] = {"id": row[0], **dict(zip(PAYLOAD, row[1:-1]))}
                ranking.append((row[0], float(row[-1])))
            ranking.sort(key=lambda item: -item[1])               # relaxed_order: put back in strict order
            rankings.append(ranking)
        # The best score over EVERY query vector: of the asked ids, and of the ranked ones when there are several
        # vectors (a record ranked for one sub-question may score higher on another, as the local search sees it)
        same = [v for v in vectors if v.shape[0] == dims]
        asked = dict.fromkeys(request.get("score_ids") or [])
        wanted = list(dict.fromkeys([*rows, *asked])) if len(same) > 1 else [cid for cid in asked if cid not in rows]
        if wanted and same:
            for vector in same:
                for row in conn.execute(f"SELECT {columns} FROM {name} WHERE namespace = %s AND chunk_id = ANY(%s)"
                                        f"{where}", (vector, namespace, wanted, *params)):
                    rows[row[0]] = {"id": row[0], **dict(zip(PAYLOAD, row[1:-1]))}
                    extra[row[0]] = max(extra.get(row[0], -2.0), float(row[-1]))
    return {"rankings": rankings, "extra": extra, "rows": rows, "empty": total == 0, "exact": exact}


def op_namespaces(conn, request: dict) -> dict:
    rows = conn.execute("SELECT namespace, model, dims, updated_at FROM carlegid_namespaces ORDER BY namespace")
    return {"namespaces": [{"namespace": n, "model": m, "dims": int(d), "updated_at": u.isoformat()} for n, m, d, u in rows]}


OPERATIONS = {"health": op_health, "add": op_add, "delete": op_delete, "count": op_count, "keys": op_keys,
              "fetch": op_fetch, "search": op_search, "namespaces": op_namespaces}


# --------------------------------------------------------------------------- #
# The loop
# --------------------------------------------------------------------------- #

def connect(dsn: str):
    import psycopg
    from pgvector.psycopg import register_vector

    conn = psycopg.connect(dsn, autocommit=True, connect_timeout=10, application_name="carlegid-vector-store")
    ensure_base(conn)
    register_vector(conn)
    return conn


def serve() -> None:
    dsn = os.environ.get("CARLEGID_PG_DSN", "")
    try:
        conn = connect(dsn)
        info = op_health(conn, {})
    except Exception as exc:                              # not installed, server down, wrong password
        answer({"ready": False, "error": f"{type(exc).__name__}: {exc}"[:500]})
        return
    answer({"ready": True, **info})
    for line in sys.stdin:
        if not line.strip():
            continue
        started = time.monotonic()
        try:
            request = json.loads(line)
            if conn.closed or conn.broken:
                conn = connect(dsn)                       # the server restarted: one new connection
            result = OPERATIONS[request["op"]](conn, request)
            answer({"ok": True, **result, "seconds": round(time.monotonic() - started, 4)})
        except Exception as exc:                          # one bad request never stops the helper
            answer({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]})


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--serve":
        serve()
    else:
        print(__doc__)
        raise SystemExit(2)
