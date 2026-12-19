"""
PostgreSQL + pgvector behind the vector-store contract (contract.py; FEAT-22, knowledge.pgvector, OFF by default).

The engine imports no Postgres client: the store talks to engine/sandbox/helpers/pgvector_store.py, a helper process
in CarlEgid's own small venv (~/.local/opt/carlegid-pg, psycopg + pgvector over the engine's interpreter; never a
shared environment), one JSON line per request. The helper starts at the first use, never with the engine, keeps one
connection open and stops after IDLE_S without a request (Settings > release frees it, the engine's stop ends it).

Where the server is: knowledge.pgvector_dsn ("" = the local server of scripts/launch/pgvector_local.py,
postgresql://carlegid@127.0.0.1:8805/carlegid). Its password is NEVER in the settings: a DSN that carries one is
refused; it is read from knowledge.pgvector_password_file ("" = <data>/pgvector/password, written by the launcher), a
file only its owner may read (mode 600, else refused), holding the password alone or a line PGPASSWORD=... (also
POSTGRES_PASSWORD / CARLEGID_PG_PASSWORD), and handed to the helper in its environment, never on a command line.

Any failure (venv or helper missing, server down, wrong password, another embedding model in the namespace, a
timeout) raises StoreUnavailable with the reason: the search keeps the local index for that query.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import stat
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np

from engine.knowledge.vector_stores.contract import (
    DenseResult, Scope, StoreUnavailable, VectorRecord, VectorStore, merge_scores
)

logger = logging.getLogger(__name__)

HELPER = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "pgvector_store.py"
DEFAULT_PYTHON = Path.home() / ".local" / "opt" / "carlegid-pg" / "bin" / "python"
LOCAL_PORT = 8805
DEFAULT_DSN = f"postgresql://carlegid@127.0.0.1:{LOCAL_PORT}/carlegid"
PASSWORD_KEYS = ("PGPASSWORD", "POSTGRES_PASSWORD", "CARLEGID_PG_PASSWORD")
RESULT_PREFIX = "@@RESULT "
START_TIMEOUT_S = 30.0
START_RETRY_S = 60.0                  # a helper that could not start is not started again for this long
IDLE_S = 600.0
TIMEOUTS = {"search": 15.0, "count": 15.0, "health": 15.0, "namespaces": 15.0, "delete": 120.0, "keys": 120.0,
            "fetch": 120.0, "add": 300.0}
WRITE_BATCH = 500                     # records per add request (about 4 MB of JSON at 768 dimensions)


# --------------------------------------------------------------------------- #
# Settings: where the server is, its password, the helper's interpreter
# --------------------------------------------------------------------------- #

def dsn_has_password(dsn: str) -> bool:
    """A password written in the DSN itself (URL user:password@ or a password= key)."""
    return bool(re.match(r"^\w+(?:\+\w+)?://[^/@:]*:[^/@]*@", dsn.strip()) or re.search(r"(^|\s)password\s*=", dsn))


def read_password(path: Path) -> str:
    """The password in the file (alone, or a PGPASSWORD= / POSTGRES_PASSWORD= line); "" when there is no file.
    Raises StoreUnavailable for a file others may read."""
    if not path.is_file():
        return ""
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise StoreUnavailable(f"the password file {path} may be read by others: chmod 600 it")
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
             and not line.strip().startswith("#")]
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key.strip() in PASSWORD_KEYS:
            return value.strip().strip("'\"")
    return lines[0] if len(lines) == 1 and "=" not in lines[0] else ""


def connection(options: Any, data_dir: Path | None) -> tuple[str, Path, Path]:
    """(DSN without password, password file, helper interpreter) of the knowledge settings."""
    dsn = str(getattr(options, "pgvector_dsn", "") or "").strip() or DEFAULT_DSN
    if dsn_has_password(dsn):
        raise StoreUnavailable("knowledge.pgvector_dsn carries a password: put it in knowledge.pgvector_password_file")
    configured = str(getattr(options, "pgvector_password_file", "") or "").strip()
    password_file = Path(configured).expanduser() if configured else Path(data_dir or "data") / "pgvector" / "password"
    python = str(getattr(options, "pgvector_python", "") or "").strip()
    return dsn, password_file, Path(python).expanduser() if python else DEFAULT_PYTHON


# --------------------------------------------------------------------------- #
# The helper process (one per server and interpreter)
# --------------------------------------------------------------------------- #

class PgHelper:
    """The helper in the PostgreSQL venv: started at the first request, one request at a time, stopped when idle."""

    def __init__(self, python: Path, dsn: str, password_file: Path, helper: Path = HELPER, idle_s: float = IDLE_S,
                 popen: Callable[..., subprocess.Popen] = subprocess.Popen):
        self._python, self._dsn, self._password_file, self._helper = Path(python), dsn, Path(password_file), Path(helper)
        self._idle_s = idle_s
        self._popen = popen
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._state = threading.Lock()
        self._timer: threading.Timer | None = None
        self._start_failed: tuple[float, str] | None = None
        self._in_use = False
        self.server: dict = {}                          # what the helper said when it started (versions)

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def missing(self) -> str:
        """"" when the helper can start here, else why not."""
        if not self._python.exists():
            return (f"the PostgreSQL venv is missing ({self._python}): python -m venv --system-site-packages "
                    f"~/.local/opt/carlegid-pg, then pip install 'psycopg[binary]' pgvector there (docs/INSTALL.md)")
        if not self._helper.is_file():
            return f"the helper is missing ({self._helper})"
        return ""

    def call(self, request: dict) -> dict:
        """One request answered (blocking); raises StoreUnavailable."""
        reason = self.missing()
        if reason:
            raise StoreUnavailable(reason)
        with self._lock:
            self._cancel_timer()
            with self._state:
                self._in_use = True
            try:
                self._ensure_started()
                self._process.stdin.write(json.dumps(request) + "\n")
                self._process.stdin.flush()
                result = self._read_result(TIMEOUTS.get(request.get("op"), 60.0))
            except (OSError, ValueError) as exc:
                self._stop()
                raise StoreUnavailable(f"the PostgreSQL helper is not responding: {exc!r}") from exc
            finally:
                with self._state:
                    self._in_use = False
                self._schedule_stop()
        if not result.get("ok"):
            raise StoreUnavailable(str(result.get("error") or "the PostgreSQL helper gave no answer"))
        return result

    def _ensure_started(self) -> None:
        if self.running:
            return
        if self._start_failed and time.monotonic() - self._start_failed[0] < START_RETRY_S:
            raise StoreUnavailable(self._start_failed[1])
        try:
            env = {**os.environ, "CARLEGID_PG_DSN": self._dsn}
            env.pop("PGPASSWORD", None)
            password = read_password(self._password_file)
            if password:
                env["PGPASSWORD"] = password
            from engine.core.temporary_scope import outside
            with outside():                              # it serves every chat: never a temporary chat's folders
                self._process = self._popen([str(self._python), str(self._helper), "--serve"], stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                            encoding="utf-8", bufsize=1, env=env)
            ready = self._read_result(START_TIMEOUT_S)
            if not ready.get("ready"):
                self._stop()
                raise StoreUnavailable(str(ready.get("error") or "the PostgreSQL helper did not start"))
        except StoreUnavailable as exc:
            self._start_failed = (time.monotonic(), str(exc))
            raise
        self._start_failed = None
        self.server = {key: ready.get(key) for key in ("server_version", "vector_version")}
        logger.info("PostgreSQL vector store helper started (%s, pgvector %s)", self.server.get("server_version"),
                    self.server.get("vector_version"))

    def _read_result(self, timeout: float) -> dict:
        found: dict = {}
        process = self._process

        def read() -> None:
            for line in process.stdout:
                if line.startswith(RESULT_PREFIX):
                    found.update(json.loads(line[len(RESULT_PREFIX):]))
                    return

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        reader.join(timeout)
        late = reader.is_alive()
        if late or not found:
            self._stop(now=late)                         # a late answer would desynchronise the next request
            raise StoreUnavailable(f"the PostgreSQL helper did not answer within {timeout:.0f} s" if late
                                   else "the PostgreSQL helper has exited")
        return found

    def _schedule_stop(self) -> None:
        if self._idle_s > 0 and self._process is not None:
            self._timer = threading.Timer(self._idle_s, self.release)
            self._timer.daemon = True
            self._timer.start()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def release(self) -> int:
        """Stops the helper unless a request is being answered. 1 when it stopped."""
        with self._state:
            if self._in_use or not self.running:
                return 0
            process, self._process = self._process, None
        _end(process)
        return 1

    def kill(self) -> int:
        """Ends the helper now (the engine is stopping). 1 when it was running."""
        process = self._process
        if process is None or process.poll() is not None:
            return 0
        process.kill()
        return 1

    def _stop(self, now: bool = False) -> None:
        with self._state:
            process, self._process = self._process, None
        _end(process, now)


def _end(process: subprocess.Popen | None, now: bool = False) -> None:
    if process and process.poll() is None and now:
        process.kill()
        process.wait(timeout=5)
    elif process and process.poll() is None:
        try:
            process.stdin.close()
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()


# --------------------------------------------------------------------------- #
# The store
# --------------------------------------------------------------------------- #

class PgVectorStore(VectorStore):
    """The contract on a PostgreSQL + pgvector server, through the helper."""

    backend = "pgvector"

    def __init__(self, helper: PgHelper, dsn: str, ef_search: int = 200, exact_below: int = 2000):
        self.helper = helper
        self.dsn = dsn
        self.ef_search = int(ef_search)
        self.exact_below = int(exact_below)
        self.last_exact: bool | None = None              # the last search scanned exactly (benchmark, tests)

    async def _call(self, op: str, **fields: Any) -> dict:
        return await asyncio.to_thread(self.helper.call, {"op": op, **fields})

    async def add(self, namespace: str, model: str, records: list[VectorRecord], origin: str = "") -> int:
        added = 0
        for start in range(0, len(records), WRITE_BATCH):
            batch = records[start:start + WRITE_BATCH]
            added += int((await self._call("add", namespace=namespace, model=model, origin=origin,
                                           records=[r.to_wire() for r in batch]))["added"])
        return added

    async def delete(self, namespace: str, chunk_ids: list[str] | None = None) -> int:
        if chunk_ids is None:
            return int((await self._call("delete", namespace=namespace, chunk_ids=None))["deleted"])
        removed = 0
        for start in range(0, len(chunk_ids), WRITE_BATCH * 10):
            removed += int((await self._call("delete", namespace=namespace,
                                             chunk_ids=list(chunk_ids[start:start + WRITE_BATCH * 10])))["deleted"])
        return removed

    async def search(self, namespace: str, model: str, vectors: list[np.ndarray], k: int, scope: Scope = Scope(),
                     score_ids: Iterable[str] = ()) -> DenseResult:
        result = await self._call("search", namespace=namespace, model=model, k=int(k),
                                  vectors=[np.asarray(v, dtype=np.float32).tolist() for v in vectors],
                                  sources=sorted(scope.sources) if scope.sources is not None else None,
                                  origin=scope.origin, origin_sources=sorted(scope.origin_sources),
                                  score_ids=list(score_ids), ef_search=self.ef_search, exact_below=self.exact_below)
        self.last_exact = bool(result.get("exact"))
        rankings = [[(str(cid), float(score)) for cid, score in ranking] for ranking in result["rankings"]]
        return DenseResult(rankings=rankings, scores=merge_scores(rankings, result.get("extra") or {}),
                           rows=result.get("rows") or {}, empty=bool(result.get("empty")))

    async def count(self, namespace: str) -> int:
        return int((await self._call("count", namespace=namespace))["count"])

    async def keys(self, namespace: str, origin: str | None = None) -> dict[str, str]:
        return dict((await self._call("keys", namespace=namespace, origin=origin))["keys"])

    async def fetch(self, namespace: str, chunk_ids: list[str]) -> list[VectorRecord]:
        found: list[VectorRecord] = []
        for start in range(0, len(chunk_ids), WRITE_BATCH):
            result = await self._call("fetch", namespace=namespace, chunk_ids=list(chunk_ids[start:start + WRITE_BATCH]))
            found += [VectorRecord.from_wire(data) for data in result["records"]]
        return found

    async def namespaces(self) -> list[dict]:
        return list((await self._call("namespaces"))["namespaces"])

    async def health(self) -> dict:
        try:
            info = await self._call("health")
        except StoreUnavailable as exc:
            return {"backend": self.backend, "ok": False, "detail": str(exc), "dsn": self.dsn}
        return {"backend": self.backend, "ok": True, "detail": "connected", "dsn": self.dsn,
                "server_version": info.get("server_version"), "vector_version": info.get("vector_version"),
                "namespaces": info.get("namespaces")}


# --------------------------------------------------------------------------- #
# The shared stores (one per server and interpreter)
# --------------------------------------------------------------------------- #

_STORES: dict[tuple[str, str, str], PgVectorStore] = {}
_STORES_LOCK = threading.Lock()


def store_for(options: Any, data_dir: Path | None) -> PgVectorStore:
    """The shared store of these settings (raises StoreUnavailable for a DSN with a password)."""
    dsn, password_file, python = connection(options, data_dir)
    key = (dsn, str(password_file), str(python))
    with _STORES_LOCK:
        store = _STORES.get(key)
        if store is None:
            store = _STORES[key] = PgVectorStore(PgHelper(python, dsn, password_file), dsn)
    store.ef_search = int(getattr(options, "pgvector_ef_search", 200) or 200)
    store.exact_below = int(getattr(options, "pgvector_exact_below", 0) or 0)
    return store


def stores() -> list[PgVectorStore]:
    with _STORES_LOCK:
        return list(_STORES.values())


def stop_workers() -> int:
    """Ends every helper with the engine (engine/app/main.py); how many were running."""
    return sum(store.helper.kill() for store in stores())


__all__ = ["DEFAULT_DSN", "PgHelper", "PgVectorStore", "connection", "dsn_has_password", "read_password",
           "stop_workers", "store_for", "stores"]
