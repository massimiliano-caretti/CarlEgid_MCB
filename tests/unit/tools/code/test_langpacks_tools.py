"""
Tools of the main-language packs (engine/tools/code/language_packs.py) and the SQL helpers (sqlkit.py), without a model:

  - lang_check runs the resolved program in the sandbox (mocked here) and reports its own output; a missing program
    is explained with the install command; audit is declared online and refused without the user's OK; status lists
    the installed / missing tools; a non-pack project is refused;
  - solution_search (the Python pack's tool) in a main-language project: aimed at the chat pack's SearchSpec, governed
    by langpacks.online_search (off refuses, ask goes through the consent), offered only when the request asks;
  - sql_database: schema / ER diagram from SQLite, DDL and Prisma; EXPLAIN; index advice VERIFIED on a copy (the
    original untouched); the safety review; DuckDB only read-only (agent side mocked);
  - every tool is keyword-only (never a semantic extra) and registered.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.coding.language_packs.test_langpacks_packs import PROJECTS, js_project, write


def make_context(services, project=None, conversation_id="langpacks"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit,
                       project_root=project)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


@pytest.fixture(autouse=True)
def fresh():
    from engine.coding.language_packs import census

    census.clear_cache()
    yield
    census.clear_cache()


class FakeRun:
    def __init__(self, code, output):
        self.code, self.output, self.deletion_note = code, output, ""

    def note(self):
        return ""


def fake_sandbox(monkeypatch, code=1, output="deploy.sh:2:6: warning: Double quote to prevent globbing [SC2086]"):
    from engine.security.guards import deletion_runtime
    from engine.sandbox import core as sandbox

    calls = []

    def plan_for(context, **kwargs):
        calls.append(("plan", kwargs))
        return SimpleNamespace(**kwargs)

    async def run_sandboxed(plan, argv, cwd, timeout, **kwargs):
        calls.append(("run", argv, cwd))
        return FakeRun(code, output)

    async def open_net(tool, arguments, context, plan=None, **kwargs):
        return None, None

    monkeypatch.setattr(sandbox.plan, "plan_for", plan_for)
    monkeypatch.setattr(sandbox.runner, "run_sandboxed", run_sandboxed)
    monkeypatch.setattr(deletion_runtime, "open_net", open_net)
    return calls


def installed(monkeypatch, *names):
    from engine.coding.language_packs import toolchains

    monkeypatch.setattr(toolchains, "find_program",
                        lambda spec, root: next((f"/usr/bin/{n}" for n in spec.split("|") if n in names), ""))


# --------------------------------------------------------------------------- #
# lang_check
# --------------------------------------------------------------------------- #

def test_lang_check_runs_the_resolved_program(services, tmp_path, monkeypatch):
    from engine.tools.code.language_packs import LangCheckTool

    root = PROJECTS["shell"](tmp_path / "sh")
    installed(monkeypatch, "shellcheck")
    calls = fake_sandbox(monkeypatch)
    result = run(LangCheckTool(), {"action": "lint"}, make_context(services, root))
    assert not result.ok
    assert result.output.startswith("ShellCheck (/usr/bin/shellcheck --format=gcc deploy.sh lib/util.sh)")
    assert "exit code 1" in result.output and "SC2086" in result.output
    plan = next(c[1] for c in calls if c[0] == "plan")
    assert plan["network"] is None and plan["cwd"] == root                       # offline by the sandbox policy
    assert next(c for c in calls if c[0] == "run")[1][0] == "/usr/bin/shellcheck"
    calls = fake_sandbox(monkeypatch, code=0, output="")
    ok = run(LangCheckTool(), {"action": "lint", "files": ["deploy.sh"]}, make_context(services, root))
    assert ok.ok and "no problems" in ok.output
    assert next(c for c in calls if c[0] == "run")[1] == ["/usr/bin/shellcheck", "--format=gcc", "deploy.sh"]


def test_a_stopped_lang_check_still_settles_the_deletion_net(services, tmp_path, monkeypatch):
    import asyncio

    from engine.security.guards import deletion_runtime
    from engine.sandbox import core as sandbox
    from engine.tools.code.language_packs import LangCheckTool

    root = PROJECTS["shell"](tmp_path / "sh")
    installed(monkeypatch, "shellcheck")
    fake_sandbox(monkeypatch)
    settled = []

    class Net:
        async def settle(self):
            settled.append(True)
            return ""

    async def open_net(*args, **kwargs):
        return Net(), None

    async def stopped(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(deletion_runtime, "open_net", open_net)
    monkeypatch.setattr(sandbox.runner, "run_sandboxed", stopped)
    with pytest.raises(asyncio.CancelledError):
        run(LangCheckTool(), {"action": "lint"}, make_context(services, root))
    assert settled == [True]


def test_lang_check_missing_program_and_wrong_project(services, tmp_path, monkeypatch):
    from engine.tools.code.language_packs import LangCheckTool

    root = PROJECTS["go"](tmp_path / "go")
    installed(monkeypatch)
    calls = fake_sandbox(monkeypatch)
    missing = run(LangCheckTool(), {"action": "build"}, make_context(services, root))
    assert not missing.ok and "Go is not installed" in missing.output and "Do not install it yourself" in missing.output
    assert not calls
    python = write(tmp_path / "py", {"pyproject.toml": "", "a.py": ""})
    refused = run(LangCheckTool(), {"action": "lint"}, make_context(services, python))
    assert not refused.ok and "not a project of a language-pack language (python)" in refused.output
    assert "unknown action" in run(LangCheckTool(), {"action": "fix"}, make_context(services, root)).output


def test_lang_check_audit_is_online_and_asks_first(services, tmp_path, monkeypatch):
    from engine.domains.framework import online
    from engine.tools.code.language_packs import LangCheckTool

    root = PROJECTS["rust"](tmp_path / "rs")
    (root / "Cargo.lock").write_text("")
    installed(monkeypatch, "cargo-audit")
    calls = fake_sandbox(monkeypatch, code=0, output="Success No vulnerable packages found")
    asked = []

    async def refuse(context, service, purpose=""):
        asked.append((service.key, service.consent, purpose))
        return "the user said no"

    monkeypatch.setattr(online, "ensure_online", refuse)
    refused = run(LangCheckTool(), {"action": "audit"}, make_context(services, root))
    assert not refused.ok and "the user said no" in refused.output and not calls
    assert asked == [("package_advisories", True, "cargo-audit on rs")]

    async def allow(context, service, purpose=""):
        return ""

    monkeypatch.setattr(online, "ensure_online", allow)
    allowed = run(LangCheckTool(), {"action": "audit"}, make_context(services, root))
    assert allowed.ok and "No vulnerable packages" in allowed.output
    plan = next(c[1] for c in calls if c[0] == "plan")
    assert plan["network"] is True and "approved" in plan["network_reason"]


def test_lang_check_status(services, tmp_path, monkeypatch):
    from engine.tools.code.language_packs import LangCheckTool

    root = js_project(tmp_path / "web")
    installed(monkeypatch, "node", "npm", "local:eslint")
    result = run(LangCheckTool(), {"action": "status"}, make_context(services, root))
    assert result.ok
    text = result.output
    assert "Language: javascript" in text and "- Node.js LTS: installed (/usr/bin/node)" in text
    assert "- Prettier: NOT installed" in text and "npm install --save-dev prettier" in text and "licence MIT" in text
    assert "- lint: ESLint" in text and "- audit: npm audit (online, asks first)" in text
    assert "- build: node --check (fallback: TypeScript (tsc) is missing)" in text
    assert "CarlEgid installs nothing" in text


# --------------------------------------------------------------------------- #
# langpack_search
# --------------------------------------------------------------------------- #

def test_solution_search_uses_the_pack_spec_and_setting(services, tmp_path, monkeypatch):
    from engine.domains.framework import online
    from engine.coding import language_packs
    from engine.tools.code.python_dev import SolutionSearchTool

    root = PROJECTS["rust"](tmp_path / "rs")
    context = make_context(services, root)
    language_packs._chats.clear()
    assert asyncio.run(language_packs.for_chat(services, context.conversation_id, root)).name == "rust"
    services.settings.langpacks.online_search = "off"
    off = run(SolutionSearchTool(), {"query": "E0502 cannot borrow"}, context)
    assert not off.ok and "langpacks.online_search: off" in off.output
    asked, specs = [], []

    async def consent(context, service, purpose=""):
        asked.append(service.consent)
        return ""

    async def section(self, *args):
        specs.append(next(a for a in args if hasattr(a, "stack_tag")))
        return "ok"

    monkeypatch.setattr(online, "ensure_online", consent)
    for name in ("_stackoverflow", "_github", "_docs"):
        monkeypatch.setattr(SolutionSearchTool, name, section)
    services.settings.langpacks.online_search = "ask"
    result = run(SolutionSearchTool(), {"query": "E0502 cannot borrow"}, context)
    assert result.ok and asked == [True]
    assert {spec.stack_tag for spec in specs} == {"rust"} and "docs.rs" in specs[0].docs_sites
    language_packs._chats.clear()


def test_solution_search_offered_only_when_asked(services, tmp_path):
    from engine.coding import language_packs

    root = PROJECTS["go"](tmp_path / "go")
    language_packs._chats.clear()
    pack = asyncio.run(language_packs.for_chat(services, "c", root))
    base = [SimpleNamespace(name="read_file", group="files")]
    names = [t.name for t in language_packs.with_pack_tools(services, base, pack, True, "c", "fix the build")]
    assert names == ["read_file", "lang_check"]
    asked = [t.name for t in language_packs.with_pack_tools(services, base, pack, True, "c",
                                                            "search stack overflow for this error")]
    assert asked == ["read_file", "lang_check", "solution_search"]
    later = [t.name for t in language_packs.with_pack_tools(services, base, pack, True, "c", "thanks")]
    assert later == asked                                                    # kept for the chat
    language_packs._chats.clear()


# --------------------------------------------------------------------------- #
# SQL
# --------------------------------------------------------------------------- #

def make_db(path: Path, rows: int = 300) -> Path:
    connection = sqlite3.connect(path)
    connection.executescript("""
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, city TEXT);
        CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id), total REAL,
                             status TEXT);
    """)
    connection.executemany("INSERT INTO customers VALUES (?, ?, ?)", [(i, f"c{i}", "Rome") for i in range(rows)])
    connection.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)",
                           [(i, i % rows, i * 1.5, "open" if i % 3 else "paid") for i in range(rows * 3)])
    connection.commit()
    connection.close()
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_sql_schema_and_er_diagram_from_sqlite(services, tmp_path):
    from engine.tools.code.language_packs import SqlDatabaseTool

    db = make_db(tmp_path / "shop.sqlite")
    context = make_context(services, tmp_path)
    schema = run(SqlDatabaseTool(), {"action": "schema", "path": str(db)}, context)
    assert schema.ok and "2 tables in shop.sqlite" in schema.output
    assert "orders(id INTEGER PK, customer_id INTEGER, total REAL, status TEXT)" in schema.output
    assert "FK (customer_id) -> customers(id)" in schema.output
    diagram = run(SqlDatabaseTool(), {"action": "er_diagram", "path": str(db)}, context)
    assert "```mermaid\nerDiagram" in diagram.output and 'customers ||--o{ orders : "customer_id"' in diagram.output
    assert "INTEGER customer_id FK" in diagram.output and "INTEGER id PK" in diagram.output


def test_sql_index_advice_verified_on_a_copy(services, tmp_path):
    from engine.tools.code.language_packs import SqlDatabaseTool

    db = make_db(tmp_path / "shop.sqlite")
    before = digest(db)
    context = make_context(services, tmp_path)
    sql = "SELECT o.id, o.total FROM orders o WHERE o.status = 'open' ORDER BY o.total"
    explained = run(SqlDatabaseTool(), {"action": "explain", "path": str(db), "sql": sql}, context)
    assert explained.ok and "SCAN o" in explained.output
    advice = run(SqlDatabaseTool(), {"action": "index_advice", "path": str(db), "sql": sql}, context)
    assert advice.ok, advice.output
    assert 'CREATE INDEX idx_orders_status ON "orders"("status");' in advice.output
    assert "Verified on a copy: the plan USES the new index" in advice.output
    assert digest(db) == before                                                  # the original is never touched
    assert not list((context.workspace).rglob("*_index_check.sqlite"))           # the temporary copy is gone
    indexed = run(SqlDatabaseTool(), {"action": "index_advice", "path": str(db),
                                      "sql": "SELECT * FROM customers WHERE id = 5"}, context)
    assert "No index to add" in indexed.output
    refused = run(SqlDatabaseTool(), {"action": "explain", "path": str(db), "sql": "DELETE FROM orders"}, context)
    assert not refused.ok and digest(db) == before


def test_sql_ddl_and_prisma_schemas(services, tmp_path):
    from engine.coding.language_packs import sqlkit
    from engine.tools.code.language_packs import SqlDatabaseTool

    ddl = tmp_path / "schema.sql"
    ddl.write_text("""
        -- shop schema
        CREATE TABLE IF NOT EXISTS public.customers (
            id SERIAL PRIMARY KEY,
            email VARCHAR(200) NOT NULL UNIQUE
        );
        CREATE TABLE orders (
            id BIGINT,
            customer_id INT NOT NULL,
            amount NUMERIC(10, 2),
            PRIMARY KEY (id),
            CONSTRAINT fk_c FOREIGN KEY (customer_id) REFERENCES customers (id) ON DELETE CASCADE
        );
        CREATE INDEX idx_orders_customer ON orders (customer_id);
    """)
    tables = {t.name: t for t in sqlkit.ddl_schema(ddl.read_text())}
    assert [c.name for c in tables["orders"].columns] == ["id", "customer_id", "amount"]
    assert tables["orders"].column("id").pk and tables["orders"].column("customer_id").notnull
    assert tables["orders"].foreign_keys[0].table == "customers"
    assert ("idx_orders_customer", ["customer_id"]) in tables["orders"].indexes
    context = make_context(services, tmp_path)
    diagram = run(SqlDatabaseTool(), {"action": "er_diagram", "path": str(ddl)}, context)
    assert 'customers ||--o{ orders : "customer_id"' in diagram.output and "NUMERIC amount" in diagram.output
    prisma = tmp_path / "schema.prisma"
    prisma.write_text("""
model User {
  id    Int     @id @default(autoincrement())
  email String  @unique
  posts Post[]
}

model Post {
  id       Int   @id
  title    String?
  author   User  @relation(fields: [authorId], references: [id])
  authorId Int
}
""")
    models = {t.name: t for t in sqlkit.prisma_schema(prisma.read_text())}
    assert [c.name for c in models["Post"].columns] == ["id", "title", "authorId"]
    assert models["Post"].foreign_keys[0].table == "User" and not models["Post"].column("title").notnull
    schema = run(SqlDatabaseTool(), {"action": "schema", "path": str(prisma)}, context)
    assert "FK (authorId) -> User(id)" in schema.output


def test_sql_review(services, tmp_path):
    from engine.tools.code.language_packs import SqlDatabaseTool

    script = ("DELETE FROM orders;\nUPDATE customers SET city = 'Rome';\nUPDATE customers SET city = 'X' WHERE id = 1;\n"
              "DROP TABLE logs;\nALTER TABLE orders DROP COLUMN note;\n"
              "SELECT * FROM orders WHERE id NOT IN (SELECT order_id FROM refunds);\n")
    result = run(SqlDatabaseTool(), {"action": "review", "sql": script}, make_context(services, tmp_path))
    text = result.output
    assert text.startswith("Review: 4 dangerous")
    assert "[danger] statement 1: DELETE without WHERE" in text and "[danger] statement 2: UPDATE without WHERE" in text
    assert "statement 3" not in text and "[danger] statement 4: drops an object" in text
    assert "[warning] statement 6: SELECT *" in text and "NOT EXISTS" in text
    assert "without BEGIN / COMMIT" in text
    clean = run(SqlDatabaseTool(), {"action": "review", "sql": "BEGIN;\nSELECT id FROM a WHERE b = ?;\nCOMMIT;"},
                make_context(services, tmp_path))
    assert "no dangerous statement" in clean.output


def test_sql_duckdb_read_only(services, tmp_path, monkeypatch):
    from engine.tools.code.language_packs import SqlDatabaseTool

    data = tmp_path / "sales.parquet"
    data.write_bytes(b"PAR1")
    calls = fake_sandbox(monkeypatch, code=0, output=json.dumps({"columns": ["region", "total"],
                                                                 "rows": [["north", 10]], "more": False}))
    context = make_context(services, tmp_path)
    result = run(SqlDatabaseTool(), {"action": "query", "path": str(data),
                                     "sql": "SELECT region, sum(x) AS total FROM data GROUP BY 1"}, context)
    assert result.ok and result.output.startswith("1 rows") and "north" in result.output
    argv = next(c for c in calls if c[0] == "run")[1]
    assert argv[1:3] == ["-I", "-c"] and argv[4:6] == [str(data), "query"]
    plan = next(c[1] for c in calls if c[0] == "plan")
    assert plan["network"] is False and plan["include_project"] is False
    refused = run(SqlDatabaseTool(), {"action": "query", "path": str(data), "sql": "DELETE FROM data"}, context)
    assert not refused.ok and "read-only" in refused.output
    smuggled = run(SqlDatabaseTool(), {"action": "query", "path": str(data),
                                       "sql": "SELECT 1; COPY (SELECT * FROM data) TO 'out.csv'"}, context)
    assert not smuggled.ok and "ONE read-only statement" in smuggled.output
    for single in ("SELECT ';' AS a;", "SELECT 1 -- x; y\n", "SELECT 1 /* a;b */", "SELECT 1;;  "):
        assert run(SqlDatabaseTool(), {"action": "query", "path": str(data), "sql": single,
                                       "max_rows": "ten"}, context).ok, single
    fake_sandbox(monkeypatch, code=1, output="ModuleNotFoundError: No module named 'duckdb'")
    missing = run(SqlDatabaseTool(), {"action": "query", "path": str(data), "sql": "SELECT 1"}, context)
    assert not missing.ok and "DuckDB (Python module) is not installed" in missing.output


def test_duckdb_script_reads_read_only(tmp_path):
    """The agent-side script itself, when duckdb is importable here (else skipped: nothing is installed)."""
    duckdb = pytest.importorskip("duckdb")
    import subprocess
    import sys

    from engine.coding.language_packs.sqlkit import DUCKDB_SCRIPT

    path = tmp_path / "a.duckdb"
    connection = duckdb.connect(str(path))
    connection.execute("CREATE TABLE t AS SELECT 1 AS x")
    connection.close()
    out = subprocess.run([sys.executable, "-I", "-c", DUCKDB_SCRIPT, str(path), "query", "SELECT x FROM t", "5"],
                         capture_output=True, text=True, check=True).stdout
    assert json.loads(out)["rows"] == [[1]]


# --------------------------------------------------------------------------- #
# Registration
# --------------------------------------------------------------------------- #

def test_tools_registered_and_keyword_only(services):
    from engine.coding.language_packs import packs

    for name in ("lang_check", "sql_database", "solution_search"):
        tool = services.tools.get(name)
        assert tool is not None and tool.keyword_only, name
    registered = {pack.name: pack for pack in packs()}
    for pack in registered.values():
        for name in pack.tools:
            assert services.tools.get(name) is not None, (pack.name, name)
