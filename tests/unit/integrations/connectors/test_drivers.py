"""
The database connectors with an optional Python driver (engine/integrations/connectors/drivers.py), offline: fake
driver modules stand in for duckdb / redis / pymongo; a missing driver is reported with its install command, reads
are refused unless they are one read statement / an allowed read command, $out / $merge never run.
"""

from __future__ import annotations

import asyncio
import sys
import types

import pytest

from engine.integrations.connectors import catalog
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.drivers import DriverRunner, check_read_sql, jsonable
from engine.integrations.connectors.spec import ConnectorError


def driver(name, tmp_path, **config) -> DriverRunner:
    service = ServiceConfig(name=name, enabled=True, **config)
    return DriverRunner(catalog.get(name), service, Credential(service, tmp_path))


def call(runner: DriverRunner, operation: str, **arguments):
    return asyncio.run(runner.call(runner.spec.operation(operation), arguments))


def test_a_missing_driver_names_its_install_command(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "pymysql", None)                  # import fails as if not installed
    with pytest.raises(ConnectorError) as error:
        call(driver("mysql", tmp_path), "tables")
    assert error.value.kind == "missing" and "pip install PyMySQL" in str(error.value)


@pytest.mark.parametrize("sql", ["DELETE FROM t", "SELECT 1; DROP TABLE t", "COPY t TO '/tmp/x.csv'",
                                 "ATTACH 'x.db' AS x", "INSERT INTO t VALUES (1)"])
def test_reads_accept_only_one_read_statement(sql):
    with pytest.raises(ConnectorError, match="only ONE read statement"):
        check_read_sql(sql)
    assert check_read_sql(" SELECT * FROM t ") == "SELECT * FROM t"


class FakeCursor:
    def __init__(self, rows):
        self.description = [("a",), ("b",)]
        self._rows = rows

    def fetchmany(self, size):
        return self._rows[:size]


class FakeDuck:
    def __init__(self, log):
        self.log = log

    def execute(self, sql):
        self.log.append(sql)
        return FakeCursor([(1, "x"), (2, "y"), (3, "z")])

    def close(self):
        self.log.append("closed")


def test_duckdb_opens_the_file_read_only_and_bounds_the_rows(tmp_path, monkeypatch):
    log, opened = [], []

    def connect(database, read_only=False):
        opened.append((database, read_only))
        return FakeDuck(log)

    monkeypatch.setitem(sys.modules, "duckdb", types.SimpleNamespace(connect=connect))
    runner = driver("duckdb", tmp_path, options={"database": str(tmp_path / "x.duckdb")})
    result = call(runner, "query", sql="SELECT a, b FROM t", limit=2)
    assert result == {"columns": ["a", "b"], "rows": [[1, "x"], [2, "y"]], "truncated": True}
    assert opened == [(str(tmp_path / "x.duckdb"), True)] and log[-1] == "closed"
    with pytest.raises(ConnectorError):
        call(runner, "query", sql="DROP TABLE t")


class FakeRedis:
    sent: list = []

    @classmethod
    def from_url(cls, url, **options):
        cls.options = options
        return cls()

    def execute_command(self, *command):
        FakeRedis.sent.append(command)
        return b"value"

    def scan_iter(self, match, count):
        return iter(["k1", "k2", "k3"])

    def close(self):
        pass


def test_redis_takes_only_the_allowed_commands(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "redis", types.SimpleNamespace(Redis=FakeRedis))
    runner = driver("redis", tmp_path)
    assert call(runner, "command", command="get", args=["user:1"]) == "value"
    assert FakeRedis.sent[-1] == ("GET", "user:1")
    for refused in ("FLUSHALL", "CONFIG", "SET", "KEYS"):
        with pytest.raises(ConnectorError, match="not one of the allowed read"):
            call(runner, "command", command=refused, args=[])
    with pytest.raises(ConnectorError, match="allowed write"):
        call(runner, "write_command", command="FLUSHDB")
    assert call(runner, "scan", pattern="k*", limit=2) == {"keys": ["k1", "k2"], "truncated": True}


def test_mongodb_refuses_out_and_merge(tmp_path, monkeypatch):
    class Collection:
        def aggregate(self, pipeline):
            return [{"n": len(pipeline)}]

    class Database(dict):
        def __missing__(self, key):
            return Collection()

    class Client:
        def __init__(self, url, **options):
            self.options = options

        def __getitem__(self, name):
            return Database()

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "pymongo", types.SimpleNamespace(MongoClient=Client))
    runner = driver("mongodb", tmp_path, options={"database": "shop"})
    assert call(runner, "aggregate", collection="orders", pipeline=[{"$match": {}}], limit=5) == [{"n": 2}]
    with pytest.raises(ConnectorError, match=r"\$out and \$merge"):
        call(runner, "aggregate", collection="orders", pipeline=[{"$out": "copy"}])


def test_driver_errors_never_carry_the_password(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_REDIS", "hunter2-password")

    class Broken(FakeRedis):
        def execute_command(self, *command):
            raise RuntimeError("auth failed for hunter2-password")

    monkeypatch.setitem(sys.modules, "redis", types.SimpleNamespace(Redis=Broken))
    with pytest.raises(ConnectorError) as error:
        call(driver("redis", tmp_path), "command", command="GET", args=["a"])
    assert "hunter2-password" not in str(error.value) and "RuntimeError" in str(error.value)


def test_driver_values_become_json():
    assert jsonable({"b": b"x", "s": {1, 2} and [1], "o": object.__name__}) == {"b": "x", "s": [1], "o": "object"}


# --------------------------------------------------------------------------- #
# The drivers installed in CarlEgid's environment (2026-10-29): simply used
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("module", ["duckdb", "redis", "pymysql", "pymongo"])
def test_an_installed_driver_is_loaded_and_the_doctor_says_nothing_about_it(module):
    pytest.importorskip(module)
    from engine.integrations.connectors import hub
    from engine.integrations.connectors.drivers import load

    assert load(module).__name__ == module and not hub._dependency_missing(module)


def test_duckdb_for_real_in_memory_and_on_a_file(tmp_path):
    pytest.importorskip("duckdb")
    memory = driver("duckdb", tmp_path)
    result = call(memory, "query", sql="SELECT 42 AS answer, DATE '2026-10-29' AS day, 1.5::DECIMAL(4, 2) AS m "
                                       "FROM range(3)", limit=2)
    assert result == {"columns": ["answer", "day", "m"], "rows": [[42, "2026-10-29", "1.50"]] * 2, "truncated": True}
    assert call(memory, "tables") == {"columns": ["table_schema", "table_name", "column_name", "data_type"],
                                      "rows": [], "truncated": False}
    path = tmp_path / "sales.duckdb"
    writer = driver("duckdb", tmp_path, writes=True, options={"database": str(path)})
    assert call(writer, "execute", sql="CREATE TABLE sales (region TEXT, amount INTEGER); "
                                       "INSERT INTO sales VALUES ('north', 10), ('south', 32)") == {"ok": True}
    reader = driver("duckdb", tmp_path, options={"database": str(path)})
    assert call(reader, "query", sql="SELECT region, amount FROM sales ORDER BY amount DESC")["rows"] == [
        ["south", 32], ["north", 10]]
    assert ["main", "sales", "region", "VARCHAR"] in call(reader, "tables")["rows"]
    with pytest.raises(ConnectorError, match="only ONE read statement"):
        call(reader, "query", sql="DELETE FROM sales")
    with pytest.raises(ConnectorError, match="DuckDB tables"):           # a missing file is not created read-only
        call(driver("duckdb", tmp_path, options={"database": str(tmp_path / "none.duckdb")}), "tables")
    assert not (tmp_path / "none.duckdb").exists()


class FakeMysqlCursor:
    def __init__(self, log):
        self.log, self.description, self.rowcount = log, None, 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, values=None):
        self.log.append(("execute", sql, values))
        if sql.startswith(("SELECT", "WITH")):
            self.description = [("name",), ("n",)]
        self.rowcount = 2

    def fetchmany(self, size):
        return [("a", 1), ("b", 2), ("c", 3)][:size]


def test_mysql_reads_inside_a_read_only_transaction_and_writes_commit(tmp_path, monkeypatch):
    log, opened = [], []

    class Connection:
        def __init__(self, **options):
            opened.append(options)

        def cursor(self):
            return FakeMysqlCursor(log)

        def commit(self):
            log.append(("commit",))

        def rollback(self):
            log.append(("rollback",))

        def close(self):
            log.append(("close",))

    monkeypatch.setitem(sys.modules, "pymysql", types.SimpleNamespace(connect=Connection))
    monkeypatch.setenv("CARLEGID_CONNECTOR_MYSQL", "db-pass")
    runner = driver("mysql", tmp_path, url="db.lan:3307", account="reader", options={"database": "shop"})
    assert call(runner, "query", sql="SELECT name, n FROM t", limit=2) == {
        "columns": ["name", "n"], "rows": [["a", 1], ["b", 2]], "truncated": True}
    assert [entry[1] if entry[0] == "execute" else entry[0] for entry in log] == [
        "START TRANSACTION READ ONLY", "SELECT name, n FROM t", "rollback", "close"]
    options = opened[0]
    assert (options["host"], options["port"], options["user"], options["password"], options["database"]) == (
        "db.lan", 3307, "reader", "db-pass", "shop") and options["autocommit"] is False
    log.clear()
    call(runner, "columns", table="orders; DROP TABLE x")
    assert log[1][2] == ("orders; DROP TABLE x",)                         # a bound parameter, never SQL text
    log.clear()
    assert call(runner, "execute", sql="UPDATE t SET n = 0") == {"ok": True, "rows_affected": 2}
    assert ("commit",) in log and ("rollback",) not in log


def test_mongodb_find_count_and_insert_with_the_owner_account(tmp_path, monkeypatch):
    seen = {}

    class ObjectId:
        def __str__(self):
            return "65f0"

    class Cursor(list):
        def limit(self, n):
            seen["limit"] = n
            return self

        def sort(self, keys):
            seen["sort"] = keys
            return self

    class Collection:
        def find(self, query, projection):
            seen["find"] = (query, projection)
            return Cursor([{"_id": ObjectId(), "status": "open"}])

        def count_documents(self, query):
            return 7

        def insert_one(self, document):
            return types.SimpleNamespace(inserted_id=ObjectId())

    class Client:
        def __init__(self, url, **options):
            seen["client"] = (url, options)

        def __getitem__(self, name):
            seen["database"] = name
            return {"orders": Collection()}

        def close(self):
            seen["closed"] = True

    monkeypatch.setitem(sys.modules, "pymongo", types.SimpleNamespace(MongoClient=Client))
    monkeypatch.setenv("CARLEGID_CONNECTOR_MONGODB", "mongo-pass")
    runner = driver("mongodb", tmp_path, url="mongodb://db.lan:27017", account="ada", options={"database": "shop"})
    assert call(runner, "find", collection="orders", filter={"status": "open"}, sort={"day": -1}, limit=5) == [
        {"_id": "65f0", "status": "open"}]
    assert seen["limit"] == 5 and seen["sort"] == [("day", -1)] and seen["database"] == "shop" and seen["closed"]
    assert seen["client"][1]["username"] == "ada" and seen["client"][1]["password"] == "mongo-pass"
    assert call(runner, "count", collection="orders") == {"count": 7}
    assert call(runner, "insert", collection="orders", document={"a": 1}) == {"inserted_id": "65f0"}
