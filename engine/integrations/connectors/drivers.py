"""
The database connectors that need a Python driver (CN-4): DuckDB, Redis, MySQL / MariaDB, MongoDB.

The drivers are in CarlEgid's environment (installed 2026-10-29 with the owner's approval) and each is imported
only when a call needs it: a connector that is off imports nothing. Should one be missing (another environment),
the call is answered with its install command and download size for the owner (the catalogue's `dependency` /
`dependency_mb`); CarlEgid never installs it itself. The drivers are
synchronous: every call runs in a worker thread with the connector's time limit, one connection per call (opened,
used, closed: nothing held between calls).

Read-only rules (the writes need the connector's `writes: true` and a confirmation per call):
  SQL      one read statement (sqlkit.is_read_only_sql), DuckDB on a read_only connection, MySQL inside START
           TRANSACTION READ ONLY (rolled back);
  Redis    only the commands of REDIS_READ (no KEYS: SCAN), the writes of REDIS_WRITE with writes on; never the
           administrative ones (CONFIG, FLUSHALL, SHUTDOWN, SCRIPT, MODULE...);
  MongoDB  find / count / aggregate, without the $out and $merge stages.
"""

from __future__ import annotations

import asyncio
import importlib
import json
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from engine.coding.language_packs.sqlkit import is_read_only_sql
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.spec import ConnectorError, ConnectorSpec, Operation

# The install command of each library, said only when one is missing (all of them are in CarlEgid's environment
# since 2026-10-29, approved by the owner: duckdb, redis, PyMySQL, pymongo, asyncssh, smbprotocol, paho-mqtt). The key
# is the module the code imports.
INSTALL = {"duckdb": "pip install duckdb", "redis": "pip install redis", "pymysql": "pip install PyMySQL",
           "pymongo": "pip install pymongo", "asyncssh": "pip install asyncssh",
           "smbclient": "pip install smbprotocol", "paho": "pip install paho-mqtt",
           "paho.mqtt.client": "pip install paho-mqtt"}
REDIS_READ = frozenset("""get mget strlen getrange exists type ttl pttl hget hmget hgetall hkeys hvals hlen hexists
    lrange llen lindex smembers scard sismember srandmember zrange zrangebyscore zrevrange zcard zscore zrank zcount
    xrange xrevrange xlen xinfo info dbsize memory object scan hscan sscan zscan bitcount getbit pfcount
    geopos geodist geosearch json.get""".split())
REDIS_WRITE = frozenset("""set setex psetex setnx mset del unlink expire pexpire persist rename incr incrby decr
    decrby append hset hdel hincrby lpush rpush lpop rpop lrem ltrim lset sadd srem zadd zrem zincrby xadd xdel
    json.set json.del""".split())
MONGO_REFUSED_STAGES = ("$out", "$merge")


def load(module: str) -> Any:
    """The driver module, or ConnectorError("missing") naming its install command."""
    try:
        return importlib.import_module(module)
    except ImportError:
        raise ConnectorError(f"the Python library '{module}' is not installed: ask the owner to install it "
                             f"({INSTALL.get(module, 'pip install ' + module)})", kind="missing") from None


def rows_of(cursor: Any, limit: int) -> dict[str, Any]:
    columns = [item[0] for item in (cursor.description or [])]
    rows = cursor.fetchmany(limit + 1) if columns else []
    return {"columns": columns, "rows": [list(row) for row in rows[:limit]], "truncated": len(rows) > limit}


def check_read_sql(sql: str) -> str:
    sql = str(sql or "").strip()
    if not is_read_only_sql(sql):
        raise ConnectorError("only ONE read statement is allowed here (SELECT / WITH / SHOW / DESCRIBE / EXPLAIN); "
                             "a change needs the `execute` operation, offered when the owner turns writes on",
                             kind="invalid_input")
    return sql


def jsonable(value: Any) -> Any:
    """A driver's value as JSON (bytes as text, ObjectId / dates as their text)."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(item) for item in value]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


class DriverRunner:
    def __init__(self, spec: ConnectorSpec, config: ServiceConfig, credential: Credential):
        self.spec = spec
        self.config = config
        self.credential = credential

    async def call(self, operation: Operation, arguments: dict[str, Any]) -> Any:
        handler = getattr(self, f"_{self.spec.name}", None)
        if handler is None:
            raise ConnectorError(f"{self.spec.label}: no driver", kind="invalid_input")
        try:
            result = await asyncio.wait_for(asyncio.to_thread(handler, operation.name, arguments),
                                            self.config.timeout_s)
        except asyncio.TimeoutError:
            raise ConnectorError(f"{self.spec.label}: no answer within {self.config.timeout_s:.0f} s") from None
        except ConnectorError:
            raise
        except Exception as exc:                          # the driver's own error: its type and text, no secret
            secret = self.credential.raw()
            detail = str(exc).replace(secret, "***") if secret else str(exc)
            raise ConnectorError(f"{self.spec.label} {operation.name}: {type(exc).__name__}: {detail[:300]}") from None
        return jsonable(result)

    def _limit(self, arguments: dict[str, Any]) -> int:
        try:
            return min(max(int(arguments.get("limit") or 100), 1), 1000)
        except (TypeError, ValueError):
            return 100

    def _host_port(self, default_port: int) -> tuple[str, int]:
        url = self.config.url or "localhost"
        parts = urlsplit(url if "//" in url else f"//{url}")
        return parts.hostname or "localhost", parts.port or default_port

    # ------------------------------------------------------------------ DuckDB

    def _duckdb(self, name: str, arguments: dict[str, Any]) -> Any:
        duckdb = load("duckdb")
        database = str(self.config.options.get("database") or ":memory:")
        if database != ":memory:":
            database = str(Path(database).expanduser())
        writing = name == "execute"
        with closing(duckdb.connect(database, read_only=not writing and database != ":memory:")) as connection:
            if name == "tables":
                cursor = connection.execute("SELECT table_schema, table_name, column_name, data_type FROM "
                                            "information_schema.columns ORDER BY 1, 2, ordinal_position")
                return rows_of(cursor, 2000)
            if writing:
                connection.execute(str(arguments.get("sql") or ""))
                return {"ok": True}
            return rows_of(connection.execute(check_read_sql(arguments.get("sql"))), self._limit(arguments))

    # ------------------------------------------------------------------ Redis

    def _redis(self, name: str, arguments: dict[str, Any]) -> Any:
        redis = load("redis")
        url = self.config.url or "redis://localhost:6379/0"
        client = redis.Redis.from_url(url, username=self.config.account or None,
                                      password=self.credential.raw() or None, socket_timeout=self.config.timeout_s,
                                      decode_responses=True)
        with closing(client):
            if name == "scan":
                keys, limit = [], self._limit(arguments)
                for key in client.scan_iter(match=str(arguments.get("pattern") or "*"), count=200):
                    keys.append(key)
                    if len(keys) > limit:
                        break
                return {"keys": keys[:limit], "truncated": len(keys) > limit}
            command = str(arguments.get("command") or "").strip().lower()
            allowed = REDIS_WRITE if name == "write_command" else REDIS_READ
            if command not in allowed:
                kind = "write" if name == "write_command" else "read"
                raise ConnectorError(f"Redis: {command.upper() or '(none)'} is not one of the allowed {kind} "
                                     "commands", kind="invalid_input")
            return client.execute_command(command.upper(), *[str(item) for item in arguments.get("args") or []])

    # ------------------------------------------------------------------ MySQL / MariaDB

    def _mysql(self, name: str, arguments: dict[str, Any]) -> Any:
        pymysql = load("pymysql")
        host, port = self._host_port(3306)
        database = str(self.config.options.get("database") or "")
        connection = pymysql.connect(host=host, port=port, user=self.config.account or None,
                                     password=self.credential.raw(), database=database or None,
                                     connect_timeout=int(self.config.timeout_s), read_timeout=int(self.config.timeout_s),
                                     autocommit=False)
        with closing(connection), connection.cursor() as cursor:
            if name == "execute":
                cursor.execute(str(arguments.get("sql") or ""))
                connection.commit()
                return {"ok": True, "rows_affected": cursor.rowcount}
            if name == "tables":
                sql, values = ("SELECT table_name, table_type, table_rows FROM information_schema.tables WHERE "
                               "table_schema = DATABASE() ORDER BY table_name"), ()
            elif name == "columns":
                sql, values = ("SELECT column_name, column_type, is_nullable, column_key FROM "
                               "information_schema.columns WHERE table_schema = DATABASE() AND table_name = %s "
                               "ORDER BY ordinal_position"), (str(arguments.get("table") or ""),)
            else:
                sql, values = check_read_sql(arguments.get("sql")), None
            cursor.execute("START TRANSACTION READ ONLY")
            try:
                if values:
                    cursor.execute(sql, values)
                else:
                    cursor.execute(sql)
                return rows_of(cursor, self._limit(arguments))
            finally:
                connection.rollback()

    # ------------------------------------------------------------------ MongoDB

    def _mongodb(self, name: str, arguments: dict[str, Any]) -> Any:
        pymongo = load("pymongo")
        options: dict[str, Any] = {"serverSelectionTimeoutMS": int(self.config.timeout_s * 1000)}
        if self.config.account:
            options.update(username=self.config.account, password=self.credential.raw())
        client = pymongo.MongoClient(self.config.url or "mongodb://localhost:27017", **options)
        with closing(client):
            database = client[str(self.config.options.get("database") or "test")]
            if name == "collections":
                return sorted(database.list_collection_names())
            collection = database[str(arguments.get("collection") or "")]
            query = arguments.get("filter") or {}
            limit = self._limit(arguments)
            if name == "find":
                cursor = collection.find(query, arguments.get("projection") or None).limit(limit)
                if arguments.get("sort"):
                    cursor = cursor.sort(list(dict(arguments["sort"]).items()))
                return list(cursor)
            if name == "count":
                return {"count": collection.count_documents(query)}
            if name == "aggregate":
                pipeline = list(arguments.get("pipeline") or [])
                text = json.dumps(pipeline, default=str)
                if any(stage in text for stage in MONGO_REFUSED_STAGES):
                    raise ConnectorError("MongoDB: $out and $merge write data: not allowed in a read",
                                         kind="invalid_input")
                return list(collection.aggregate(pipeline + [{"$limit": limit}]))
            if name == "insert":
                return {"inserted_id": collection.insert_one(dict(arguments.get("document") or {})).inserted_id}
            if name == "update":
                method = collection.update_many if arguments.get("many") else collection.update_one
                result = method(query, dict(arguments.get("update") or {}))
                return {"matched": result.matched_count, "modified": result.modified_count}
            raise ConnectorError(f"MongoDB: unknown operation {name}", kind="invalid_input")
