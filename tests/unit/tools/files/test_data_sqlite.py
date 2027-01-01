"""
I35 SQLite databases (engine/formats/sqlite, engine/tools/files/sqlite.py), with real databases created in the tests:

  - the read-only guard: writes, DDL, ATTACH, load_extension, PRAGMA setters and several statements refused, a
    runaway query stopped by the time limit, rows bounded, and the file byte-identical after every attempt;
  - the description: header facts, columns, row counts, indexes, foreign keys, views, triggers, virtual tables,
    first rows (NULL / blobs), a hostile view calling load_extension reported, not run;
  - query_sqlite: rows, parameters, max_rows, CSV export into the outputs folder (never overwriting), refusals;
  - edit_sqlite: changes on a COPY (original untouched), migration files, CSV imports (types inferred, append,
    replace), one transaction (a failing operation keeps nothing and leaves no copy), ATTACH / VACUUM INTO refused,
    a new database, in_place only when the user named the database (backup first) and with the write permission of
    write_file (confirmation outside the working folder, a deny rule refuses); Parquet import through the agent's
    Python when it has pyarrow;
  - inspect_file / summarize_document on any file with the SQLite header, the upload description (off = none);
  - tool selection: keyword only (unrelated turns byte-identical), and a two-turn ChatRunner conversation.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from engine.formats.sqlite.guard import SqliteError, split_statements
from engine.formats.sqlite.reader import describe_info, inspect_database, run_query, short_description


def make_shop(path: Path, *, wal: bool = False) -> Path:
    connection = sqlite3.connect(path)
    if wal:
        connection.execute("PRAGMA journal_mode = wal")
    connection.executescript("""
        PRAGMA user_version = 3;
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE, city TEXT DEFAULT 'Rome');
        CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id)
                             ON DELETE CASCADE, total REAL, note TEXT, receipt BLOB);
        CREATE INDEX idx_orders_customer ON orders(customer_id);
        CREATE VIEW big_orders AS SELECT * FROM orders WHERE total > 100;
        CREATE TRIGGER orders_touch AFTER INSERT ON orders BEGIN SELECT 1; END;
        CREATE VIRTUAL TABLE notes USING fts5(body);
        INSERT INTO notes(body) VALUES ('first note');
    """)
    connection.executemany("INSERT INTO customers(name, email, city) VALUES (?, ?, ?)",
                           [("Anna", "anna@example.org", "Milan"), ("Bruno", None, "Rome"), ("Carla", "c@x.org", None)])
    connection.executemany("INSERT INTO orders(customer_id, total, note, receipt) VALUES (?, ?, ?, ?)",
                           [(1, 120.5, "first; with a semicolon", b"\x00\x01\x02"), (1, 30.0, None, None),
                            (2, 250.0, "line\nbreak", None)])
    connection.commit()
    connection.close()
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- #
# The read-only guard
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("sql", [
    "INSERT INTO customers(name) VALUES ('X')", "UPDATE customers SET name = 'X'", "DELETE FROM orders",
    "DROP TABLE orders", "CREATE TABLE t (x)", "ATTACH DATABASE '/tmp/other.db' AS other",
    "SELECT load_extension('/tmp/evil.so')", "PRAGMA user_version = 9", "PRAGMA journal_mode = delete",
    "PRAGMA writable_schema = 1", "VACUUM", "BEGIN", "REINDEX",
])
def test_read_only_queries_refuse_every_write(tmp_path, sql):
    path = make_shop(tmp_path / "shop.db")
    before = digest(path)
    with pytest.raises(SqliteError):
        run_query(path, sql)
    assert digest(path) == before
    assert not (tmp_path / "other.db").exists()


def test_read_only_queries_allow_selects_and_read_pragmas(tmp_path):
    path = make_shop(tmp_path / "shop.db")
    result = run_query(path, "WITH t AS (SELECT name FROM customers ORDER BY id) SELECT name FROM t")
    assert [r[0] for r in result.rows] == ["Anna", "Bruno", "Carla"] and not result.more
    assert run_query(path, "PRAGMA user_version").rows == [(3,)]
    assert run_query(path, "PRAGMA table_info(customers)").rows[1][1] == "name"
    assert run_query(path, "SELECT name FROM customers WHERE city = ?", ["Rome"]).rows == [("Bruno",)]
    assert run_query(path, "SELECT name FROM customers WHERE id = :id", {"id": 3}).rows == [("Carla",)]
    assert run_query(path, "SELECT * FROM notes WHERE notes MATCH 'first'").rows == [("first note",)]
    bounded = run_query(path, "SELECT id FROM customers", max_rows=2)
    assert len(bounded.rows) == 2 and bounded.more
    with pytest.raises(SqliteError, match="one statement"):
        run_query(path, "SELECT 1; DELETE FROM orders")


def test_a_runaway_query_is_stopped_by_the_time_limit(tmp_path):
    path = make_shop(tmp_path / "shop.db")
    with pytest.raises(SqliteError, match="time limit"):
        run_query(path, "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT count(*) FROM n",
                  timeout_s=0.5)


def test_split_statements_keeps_triggers_and_strings_whole():
    script = ("CREATE TABLE a (x); INSERT INTO a VALUES ('semi;colon');\n"
              "CREATE TRIGGER t AFTER INSERT ON a BEGIN INSERT INTO a VALUES (1); DELETE FROM a WHERE x = 2; END;\n"
              "-- a comment; still a comment\nSELECT 1")
    statements = split_statements(script)
    assert len(statements) == 4
    assert statements[1] == "INSERT INTO a VALUES ('semi;colon');"
    assert statements[2].startswith("CREATE TRIGGER") and statements[2].endswith("END;")


# --------------------------------------------------------------------------- #
# The description
# --------------------------------------------------------------------------- #

def test_description_of_schema_counts_indexes_views_and_rows(tmp_path):
    path = make_shop(tmp_path / "shop.db")
    before = digest(path)
    text = describe_info(inspect_database(path, sample_rows=3), path)
    assert digest(path) == before
    assert "SQLite database (written by SQLite 3." in text and "user_version 3" in text
    assert "customers: 3 rows" in text and "orders: 3 rows" in text
    assert "columns: id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT, city TEXT DEFAULT 'Rome'" in text
    assert "idx_orders_customer (customer_id)" in text and "unique constraint" in text
    assert "foreign keys: (customer_id) -> customers(id) ON DELETE CASCADE" in text
    assert "notes virtual (fts5): 1 rows" in text
    assert "Views (1):" in text and "big_orders: CREATE VIEW big_orders AS SELECT * FROM orders WHERE total > 100" in text
    assert "Triggers (1): orders_touch on orders" in text
    assert "<blob 3 bytes>" in text and "NULL" in text and "line\\nbreak" in text
    assert "query_sqlite" in text and "edit_sqlite" in text
    assert "notes_data" not in text                    # fts5 shadow tables are shown through their virtual table only
    assert short_description(path) == ("SQLite database: 3 tables: customers (3 rows), notes (1 rows), "
                                       "orders (3 rows); 1 view")


def test_a_hostile_view_is_reported_not_run(tmp_path):
    path = tmp_path / "hostile.db"
    connection = sqlite3.connect(path)
    connection.executescript("CREATE TABLE t (x); INSERT INTO t VALUES (1);"
                             "CREATE VIEW evil AS SELECT load_extension('/tmp/evil.so') AS x;"
                             "CREATE VIEW sneaky AS SELECT * FROM t;")
    connection.close()
    text = describe_info(inspect_database(path), path)
    assert "evil:" in text and "(not readable: unsafe use of load_extension()" in text     # trusted_schema off
    assert "sneaky:" in text
    with pytest.raises(SqliteError, match="load_extension"):
        run_query(path, "SELECT * FROM evil")


def test_a_wal_database_and_a_damaged_file(tmp_path):
    path = make_shop(tmp_path / "wal.db", wal=True)
    assert "journal wal" in describe_info(inspect_database(path), path)
    broken = tmp_path / "broken.db"
    broken.write_bytes(b"SQLite format 3\x00" + b"\xff" * 200)
    with pytest.raises(SqliteError):
        inspect_database(broken)


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id="sqlite"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def run_tool(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def test_query_sqlite_rows_describe_and_csv_export(services, tmp_path):
    from engine.tools.files.sqlite import QuerySqliteTool

    path = make_shop(tmp_path / "shop.db")
    context = make_context(services)
    described = run_tool(QuerySqliteTool(), {"path": str(path)}, context)
    assert described.ok and "customers: 3 rows" in described.output
    result = run_tool(QuerySqliteTool(), {"path": str(path), "sql": "SELECT name, city FROM customers ORDER BY id",
                                          "max_rows": 2, "export_csv": True}, context)
    assert result.ok, result.output
    assert result.output.startswith("2 rows shown, more exist (max_rows=2)")
    assert "name  | city" in result.output and "Anna  | Milan" in result.output
    csv_file = result.files[0]
    assert csv_file.parent == context.workspace / "outputs" and csv_file.name == "shop_query.csv"
    assert csv_file.read_text(encoding="utf-8").splitlines() == ["name,city", "Anna,Milan", "Bruno,Rome", "Carla,"]
    again = run_tool(QuerySqliteTool(), {"path": str(path), "sql": "SELECT 1", "export_csv": True}, context)
    assert again.files[0].name == "shop_query_2.csv"              # an earlier export is never overwritten
    refused = run_tool(QuerySqliteTool(), {"path": str(path), "sql": "DELETE FROM orders"}, context)
    assert not refused.ok and "refused" in refused.output
    text_file = tmp_path / "notes.db"
    text_file.write_text("not a database", encoding="utf-8")
    assert "not a SQLite database" in run_tool(QuerySqliteTool(), {"path": str(text_file)}, context).output


def test_edit_sqlite_changes_a_copy_and_writes_the_migration(services, tmp_path):
    from engine.tools.files.sqlite import EditSqliteTool

    path = make_shop(tmp_path / "shop.db")
    before = digest(path)
    (tmp_path / "002_add_phone.sql").write_text("ALTER TABLE customers ADD COLUMN phone TEXT;\n"
                                                "UPDATE customers SET phone = '555' WHERE id = 1;\n"
                                                "PRAGMA user_version = 4;\n", encoding="utf-8")
    (tmp_path / "products.csv").write_text("sku;name;price;stock\nA1;Pen;1.5;10\nB2;Book;12;\nC3;Ink;0.25;7\n",
                                           encoding="utf-8")
    context = make_context(services)
    result = run_tool(EditSqliteTool(), {"path": str(path), "operations": [
        {"op": "sql", "sql": "UPDATE orders SET total = total * 2 WHERE customer_id = 1; "
                             "INSERT INTO customers(name) VALUES ('Dario');"},
        {"op": "sql_file", "path": str(tmp_path / "002_add_phone.sql")},
        {"op": "import_csv", "path": str(tmp_path / "products.csv"), "table": "products"},
    ]}, context)
    assert result.ok, result.output
    assert digest(path) == before                                   # the original is untouched
    copy = context.workspace / "outputs" / "shop_edited.db"
    migration = context.workspace / "outputs" / "shop_edited_migration.sql"
    assert copy in result.files and migration in result.files
    assert f"Edited copy written: {copy} (original unchanged: {path})" in result.output
    assert "+ products: 3 rows (new)" in result.output and "~ customers: 3 -> 4 rows" in result.output
    connection = sqlite3.connect(copy)
    assert connection.execute("SELECT total FROM orders WHERE id = 1").fetchone() == (241.0,)
    assert connection.execute("SELECT phone FROM customers WHERE id = 1").fetchone() == ("555",)
    assert connection.execute("PRAGMA user_version").fetchone() == (4,)
    types = {r[1]: r[2] for r in connection.execute("PRAGMA table_info(products)")}
    assert types == {"sku": "TEXT", "name": "TEXT", "price": "REAL", "stock": "INTEGER"}
    assert connection.execute("SELECT stock FROM products WHERE sku = 'B2'").fetchone() == (None,)
    connection.close()
    sql = migration.read_text(encoding="utf-8")
    assert sql.splitlines()[2] == "BEGIN;" and sql.rstrip().endswith("COMMIT;")
    assert "-- from 002_add_phone.sql" in sql and "ALTER TABLE customers ADD COLUMN phone TEXT;" in sql
    assert 'CREATE TABLE "products" ("sku" TEXT, "name" TEXT, "price" REAL, "stock" INTEGER);' in sql
    assert "-- 3 rows imported into products from products.csv" in sql
    # the migration applies to the original database and gives the same tables
    check = tmp_path / "check.db"
    check.write_bytes(path.read_bytes())
    sqlite3.connect(check).executescript(sql.replace('-- 3 rows imported', '-- (rows not in the script)'))
    second = run_tool(EditSqliteTool(), {"path": str(path), "operations": [{"op": "sql", "sql": "DELETE FROM notes"}]},
                      context)
    assert (context.workspace / "outputs" / "shop_edited_2.db") in second.files      # never overwritten


def test_a_failing_operation_keeps_nothing(services, tmp_path):
    from engine.tools.files.sqlite import EditSqliteTool

    path = make_shop(tmp_path / "shop.db")
    context = make_context(services)
    for operations, expected in (
            ([{"op": "sql", "sql": "INSERT INTO customers(name) VALUES ('X')"},
              {"op": "sql", "sql": "INSERT INTO missing_table VALUES (1)"}], "no such table: missing_table"),
            ([{"op": "sql", "sql": "ATTACH DATABASE 'stolen.db' AS s"}], "not authorized"),
            ([{"op": "sql", "sql": "VACUUM INTO '/tmp/elsewhere.db'"}], "VACUUM INTO"),
            ([{"op": "sql", "sql": "SELECT load_extension('evil')"}], "not authorized"),
            ([{"op": "import_csv", "path": str(tmp_path / "absent.csv")}], "file not found"),
            ([{"op": "drop_everything"}], "op must be one of")):
        result = run_tool(EditSqliteTool(), {"path": str(path), "operations": operations}, context)
        assert not result.ok and expected in result.output, result.output
        assert "(nothing was written)" in result.output
    assert list((context.workspace / "outputs").glob("shop_edited*")) == []
    assert not Path("stolen.db").exists() and not Path("/tmp/elsewhere.db").exists()


def test_import_modes_append_and_replace_and_a_new_database(services, tmp_path):
    from engine.tools.files.sqlite import EditSqliteTool

    (tmp_path / "people.csv").write_text("name,age\nAda,36\nAlan,41\n", encoding="utf-8")
    context = make_context(services)
    created = run_tool(EditSqliteTool(), {"filename": "people", "operations": [
        {"op": "import_csv", "path": str(tmp_path / "people.csv"), "table": "people"},
        {"op": "import_csv", "path": str(tmp_path / "people.csv"), "table": "people", "mode": "append"},
    ]}, context)
    assert created.ok, created.output
    target = context.workspace / "outputs" / "people.sqlite"
    assert f"New database written: {target}" in created.output
    assert sqlite3.connect(target).execute("SELECT count(*), sum(age) FROM people").fetchone() == (4, 154)
    replaced = run_tool(EditSqliteTool(), {"path": str(target), "operations": [
        {"op": "import_csv", "path": str(tmp_path / "people.csv"), "table": "people", "mode": "replace"}]}, context)
    assert replaced.ok and "~ people: 4 -> 2 rows" in replaced.output
    refused = run_tool(EditSqliteTool(), {"path": str(target), "operations": [
        {"op": "import_csv", "path": str(tmp_path / "people.csv"), "table": "people"}]}, context)
    assert not refused.ok and "exists already" in refused.output


def test_in_place_only_when_the_user_named_the_database(services, tmp_path, monkeypatch):
    from engine.tools.web import browser as browser_tools
    from engine.tools.files.sqlite import EditSqliteTool

    context = make_context(services)
    path = make_shop(context.workspace / "shop.db")
    arguments = {"path": str(path), "in_place": True,
                 "operations": [{"op": "sql", "sql": "DELETE FROM orders WHERE id = 2"}]}
    monkeypatch.setattr(browser_tools, "turn_user_texts", lambda ctx: ["clean up the orders database please"])
    refused = run_tool(EditSqliteTool(), arguments, context)
    assert not refused.ok and "did not name shop.db" in refused.output
    assert sqlite3.connect(path).execute("SELECT count(*) FROM orders").fetchone() == (3,)
    monkeypatch.setattr(browser_tools, "turn_user_texts", lambda ctx: ["in shop.db delete order 2"])
    done = run_tool(EditSqliteTool(), arguments, context)
    assert done.ok, done.output
    assert f"Database changed in place: {path}" in done.output
    backup = context.workspace / "outputs" / "shop_backup.db"
    assert backup in done.files
    assert sqlite3.connect(path).execute("SELECT count(*) FROM orders").fetchone() == (2,)
    assert sqlite3.connect(backup).execute("SELECT count(*) FROM orders").fetchone() == (3,)
    # the write permission of write_file: free in the working folder, asked outside it
    tool = EditSqliteTool()
    assert tool.requires_confirmation(arguments, context) is False
    outside = make_shop(tmp_path / "shop.db")
    assert tool.requires_confirmation({**arguments, "path": str(outside)}, context) is True
    assert tool.requires_confirmation({**arguments, "path": str(outside), "in_place": False}, context) is False
    monkeypatch.setattr(EditSqliteTool, "_write_rule", staticmethod(lambda target, ctx: "deny"))
    denied = run_tool(EditSqliteTool(), arguments, context)
    assert not denied.ok and "DENIES" in denied.output


def test_edit_sqlite_permission_paths_include_the_imported_files(services, tmp_path):
    from engine.tools.files.sqlite import EditSqliteTool

    context = make_context(services)
    paths = EditSqliteTool().target_paths({"path": str(tmp_path / "a.db"), "operations": [
        {"op": "import_csv", "path": str(tmp_path / "x.csv")}, {"op": "sql", "sql": "SELECT 1"}]}, context)
    assert paths == [tmp_path / "a.db", tmp_path / "x.csv"]
    assert EditSqliteTool().requires_confirmation({"operations": [
        {"op": "import_csv", "path": str(Path.home() / ".ssh" / "keys.csv")}]}, context) is True


def find_python(*modules: str) -> str | None:
    candidates = [os.environ.get("CARLEGID_AGENT_PYTHON"),
                  str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"), sys.executable]
    for candidate in candidates:
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import " + ", ".join(modules)], capture_output=True, timeout=120).returncode == 0:
            return candidate
    return None


ARROW_PY = find_python("pandas", "pyarrow")


@pytest.mark.skipif(ARROW_PY is None, reason="no Python with pyarrow")
def test_parquet_import_through_the_agent_python(services, monkeypatch):
    from engine.tools.files.sqlite import EditSqliteTool

    monkeypatch.setattr(services.settings.agent, "python_executable", ARROW_PY)
    context = make_context(services)
    parquet = context.workspace / "sales.parquet"                # the sandbox sees the working folder
    subprocess.run([ARROW_PY, "-c", "import sys, pyarrow as pa, pyarrow.parquet as pq; "
                    "pq.write_table(pa.table({'region': ['N', 'S', 'N'], 'amount': [10.5, 20.0, 4.5]}), sys.argv[1])",
                    str(parquet)], check=True, timeout=120)
    result = run_tool(EditSqliteTool(), {"filename": "sales", "operations": [
        {"op": "import_parquet", "path": str(parquet), "table": "sales"}]}, context)
    assert result.ok, result.output
    target = context.workspace / "outputs" / "sales.sqlite"
    assert sqlite3.connect(target).execute("SELECT region, sum(amount) FROM sales GROUP BY region "
                                           "ORDER BY region").fetchall() == [("N", 15.0), ("S", 20.0)]
    assert list((context.workspace / "scripts" / "sqlite_import").glob("*.csv")) == []     # the temporary CSV


def test_inspect_file_and_summarize_document_read_any_sqlite_file(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    path = make_shop(tmp_path / "places.gpkg")                    # the header decides, not the extension
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        result = run_tool(tool, {"path": str(path)}, make_context(services))
        assert result.ok and "customers: 3 rows" in result.output, result.output


def test_uploaded_database_gets_a_description(services, tmp_path):
    from engine.api.routes.files.files import describe_sqlite_upload

    data = make_shop(tmp_path / "shop.db").read_bytes()
    info = services.files.save_bytes("upload-sqlite", "shop.db", data)
    described = asyncio.run(describe_sqlite_upload(services, info))
    assert described["description"].startswith("SQLite database: ") and "customers (3 rows)" in described["description"]
    other = services.files.save_bytes("upload-sqlite", "notes.db", b"plain text")
    assert asyncio.run(describe_sqlite_upload(services, other))["description"] is None
    services.settings.sqlite.describe_attachments = False
    again = services.files.save_bytes("upload-sqlite", "shop2.db", data)
    assert asyncio.run(describe_sqlite_upload(services, again))["description"] is None


def test_registered_with_policies_and_settings(services):
    from engine.core.settings import SqliteSettings, load_raw_config
    from engine.core.settings import DEFAULT_CONFIG_PATH

    assert services.tools.get("query_sqlite").read_only is True
    assert services.tools.get("edit_sqlite").read_only is False
    assert services.permissions.policy_for("query_sqlite") == "auto"
    assert services.permissions.policy_for("edit_sqlite") == services.permissions.policy_for("create_document")
    raw = load_raw_config(Path(DEFAULT_CONFIG_PATH))
    assert SqliteSettings(**raw["sqlite"]) == SqliteSettings()


# --------------------------------------------------------------------------- #
# Tool selection: keyword only, unrelated prompts byte-identical
# --------------------------------------------------------------------------- #

class SameVector:
    """Every text gets the same embedding: every tool scores 1.0, the strongest possible semantic pull."""

    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?",
                                  "summarize this pdf report", "the database of the library is old",
                                  "query the weather service"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.tools.framework.registry import ToolRegistry, default_tools

    new = {"query_sqlite", "edit_sqlite"}
    with_tools = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in new]), text, "c1")
    assert not new & {t.name for t in with_tools}
    assert json.dumps([t.schema() for t in with_tools]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["apri il database SQLite shop.db", "quante righe ha la tabella in app.sqlite3?",
                                  "query my sqlite database", "importa questo CSV in data.db", "leggi mappa.gpkg"])
def test_sqlite_requests_get_the_tools(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "query_sqlite" in names and "edit_sqlite" in names and "inspect_file" in names


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turns_that_read_then_change_a_copy(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)
    database = make_shop(tmp_path / "shop.db")
    before = digest(database)

    async def select(*args, **kwargs):
        return [services.tools.get("query_sqlite"), services.tools.get("edit_sqlite")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("query_sqlite", path=str(database), sql="SELECT count(*) AS n FROM orders"),
                        {"message": {"content": "There are 3 orders."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                               language="en", message=f"How many orders in {database}?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        fake.scripts = [call("edit_sqlite", path=str(database),
                             operations=[{"op": "sql", "sql": "DELETE FROM orders WHERE total < 50"}]),
                        {"message": {"content": "Done on a copy."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="Remove the small orders")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert tool_messages[0]["content"].startswith("1 rows") and "3" in tool_messages[0]["content"]
    assert "Edited copy written:" in tool_messages[1]["content"] and "~ orders: 3 -> 2 rows" in tool_messages[1]["content"]
    assert digest(database) == before
    second_request = fake.calls[-2]
    assert any("1 rows" in str(m.get("content")) for m in second_request)      # earlier messages unchanged
