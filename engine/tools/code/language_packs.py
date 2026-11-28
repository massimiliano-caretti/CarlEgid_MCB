"""
Tools of the main-language packs (engine/coding/language_packs: JavaScript / TypeScript + web, SQL, Java / JVM, C / C++,
.NET, Go, Rust, PHP, Ruby, shell, Dart, R). Offered ONLY to the coding turns of a project in one of those languages by
its pack: keyword-only tools without keywords, so no other turn ever sees them (its prompt stays byte-identical).

  lang_check       the language's own programs on the project: lint, format_check (never rewrites a file), build
                   (type check / compile, offline), audit (known vulnerabilities: online, declared, the user's OK
                   first), status (which programs are installed here, the best free one per OS, and the install
                   command of the missing ones: CarlEgid never installs them)
  sql_database     SQL pack: schema and ER diagram (SQLite file, .sql DDL, Prisma schema, DuckDB), EXPLAIN plans,
                   index advice VERIFIED on a copy of the database, a static safety review of SQL, and read-only
                   queries on DuckDB / Parquet / CSV (duckdb in the agent's Python). It never writes to a database
                   (edit_sqlite does, on a copy by default)

The online solution search of these packs is the Python pack's solution_search (engine/tools/code/python_dev/),
pointed at each language by its SearchSpec (langpacks.online_search: ask | auto | off).

Every program runs in the task sandbox (network off unless the audit was approved), with the deletion snapshot of the
user's trees around it, like run_shell. Results are the programs' own output, never the model's estimate.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.core.service_views import SettingsView

OUTPUT_TAIL_LINES = 80
CHECK_ACTIONS = ("status", "lint", "format_check", "build", "audit")
DUCKDB_TIMEOUT_S = 120


def langpack_settings(context: ToolContext) -> Any:
    services: SettingsView = context.services
    return getattr(services.settings, "langpacks", None)


def _setting(context: ToolContext, name: str, default: Any) -> Any:
    return getattr(langpack_settings(context), name, default)


def _tail(text: str, lines: int = OUTPUT_TAIL_LINES) -> str:
    kept = (text or "").strip().splitlines()
    return "\n".join(kept[-lines:])


def project_language(context: ToolContext, raw_path: str = "", language: str = "") -> tuple[Path, str]:
    """The folder of the call (the path given, else the open project) and its main language."""
    from engine.coding.language_packs.census import primary_language
    from engine.coding.workspace.paths import resolve_code_path

    root = resolve_code_path(raw_path, context) if raw_path else (context.project_root or context.code_root)
    root = root if root.is_dir() else root.parent
    return root, (language or primary_language(root))


class LangCheckTool(Tool):
    name = "lang_check"
    group = "code"
    keyword_only = True                         # offered only by a language pack, never as a semantic extra
    description = ("Runs the project language's own programs: lint, format_check (never rewrites), build (type "
                   "check / compile), audit (dependency vulnerabilities: online, asks first), status (installed "
                   "programs, install commands). JS / TS, SQL, Java / Kotlin, C / C++, .NET, Go, Rust, PHP, Ruby, "
                   "shell, Dart, R; Python: python_dev.")
    annotations = ToolAnnotations(open_world_hint=True)
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(CHECK_ACTIONS), "description": "Check"},
            "path": {"type": "string", "description": "Project folder"},
            "files": {"type": "array", "items": {"type": "string"}, "description": "Only these files"},
        },
        "required": ["action"],
    }
    path_scope = "shell"
    default_path = "."

    def permission_summary(self, arguments: dict) -> str:
        return msg("Language check: {action} {path}", action=arguments.get("action", ""),
                   path=arguments.get("path") or "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.language_packs.toolchains import CHECKS

        action = str(arguments.get("action") or "")
        if action not in CHECK_ACTIONS:
            return ToolResult.failure(f"unknown action {action!r}: one of {', '.join(CHECK_ACTIONS)}")
        root, language = project_language(context, str(arguments.get("path") or ""))
        if language not in CHECKS:
            return ToolResult.failure(f"{root.name or root} is not a project of a language-pack language "
                                      f"({language or 'not recognised'}): use run_tests / run_shell instead")
        if action == "status":
            services: SettingsView = context.services
            return ToolResult(await asyncio.to_thread(status_text, language, root, services.settings))
        files = [str(f) for f in (arguments.get("files") or []) if str(f).strip()] or None
        return await self._run_check(arguments, context, language, action, root, files)

    async def _run_check(self, arguments: dict, context: ToolContext, language: str, action: str, root: Path,
                         files: list[str] | None) -> ToolResult:
        from engine.domains.framework import online
        from engine.coding.language_packs.toolchains import ADVISORIES, resolve
        from engine.coding.workspace.project_trust import ensure_local_tools, is_project_local
        from engine.security.guards.deletion_runtime import net_guard, open_net
        from engine.sandbox.core import PURPOSE_SCRIPT, plan_for, run_sandboxed

        resolved = await asyncio.to_thread(resolve, language, action, root, files)
        if resolved.check is not None and is_project_local(resolved.argv[0], root):
            # a program shipped inside the project (node_modules/.bin, vendor/bin, a wrapper at its root): in a project
            # that looks cloned or downloaded it runs only once the user trusted the project (asked once, remembered)
            if not await ensure_local_tools(context, root, resolved.argv[0]):
                resolved = await asyncio.to_thread(resolve, language, action, root, files, False)
                if resolved.check is None:
                    return ToolResult.failure(
                        "The project's own copy of the tool was not run: the project looks cloned or downloaded and "
                        "the user did not trust its programs (the answer is remembered for this project). Without "
                        f"it:\n{resolved.reason}")
        if resolved.check is None:
            return ToolResult.failure(resolved.reason)
        check = resolved.check
        if check.online:
            refusal = await online.ensure_online(context, ADVISORIES, f"{check.label} on {root.name}")
            if refusal:
                return ToolResult.failure(refusal)
        timeout = float(_setting(context, "timeout_s", 300) or 300)
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, cwd=root, timeout_s=timeout,
                        network=True if check.online else None,
                        network_reason=f"{check.label} (approved)" if check.online else "")
        net, refusal = await open_net(self, arguments, context, plan)
        if refusal:
            return refusal
        async with net_guard(net):                      # settled also when the run fails or is stopped
            await context.status(msg("Running {tool}", tool=check.label))
            run = await run_sandboxed(plan, resolved.argv, root, timeout, workspace=context.workspace,
                                      label=f"lang_check {action}")
        if net is not None:
            run.deletion_note = await net.settle()
        verdict = "no problems" if run.code == 0 else f"exit code {run.code}: problems found (or the tool failed)"
        if action == "format_check" and run.code == 0:
            verdict = "formatted (no file would change)"
        shown = " ".join(resolved.argv[:6]) + (" ..." if len(resolved.argv) > 6 else "")
        text = f"{check.label} ({shown}) in {root}: {verdict}\n{_tail(run.output)}".rstrip()
        note = run.note()
        if note:
            text += f"\n{note}"
        if resolved.skipped:                        # the project's preferred tool is missing: a fallback ran
            text += f"\nFallback: the project's preferred tool is missing.\n{resolved.skipped}"
        services: SettingsView = context.services
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), ok=run.code == 0)


def status_text(language: str, root: Path, settings: Any) -> str:
    """Every program of the language: installed (where) or missing (install command for this OS), and which program
    each action would run on this project now."""
    from engine.domains.framework.dependencies import OS_LABELS, applies, check, current_os, install_command
    from engine.domains.framework.spec import PROGRAM
    from engine.coding.language_packs.toolchains import ACTIONS, DEPENDENCIES, find_program, resolve

    deps = [dep for dep in DEPENDENCIES.get(language, ()) if applies(dep)]
    others = {s.dependency.key: s for s in check([d for d in deps if d.kind != PROGRAM], settings)}
    lines = [f"Language: {language} — tools on this computer ({OS_LABELS.get(current_os(), current_os())}):"]
    for dep in deps:
        found = find_program(dep.target, root) if dep.kind == PROGRAM else (
            others[dep.key].found if dep.key in others and others[dep.key].installed else "")
        if found:
            lines.append(f"- {dep.label}: installed ({found})")
        else:
            command = install_command(dep)
            lines.append(f"- {dep.label}: NOT installed — {dep.purpose}; licence {dep.licence}; "
                         + (f"install: `{command}`" if command else f"see {dep.url}"))
    lines.append("Actions on this project:")
    for action in ACTIONS:
        resolved = resolve(language, action, root)
        if resolved.check is None:
            lines.append(f"- {action}: {resolved.reason.splitlines()[0]}")
            continue
        fallback = f" (fallback: {resolved.skipped.split(' is not installed')[0]} is missing)" if resolved.skipped else ""
        lines.append(f"- {action}: {resolved.check.label}" + (" (online, asks first)" if resolved.check.online else "")
                     + fallback)
    lines.append("CarlEgid installs nothing: give the user the command; an installed tool goes into "
                 "TO_DO_INSTAL/TO_DO_INSTAL.md.")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# SQL
# --------------------------------------------------------------------------- #

SQL_ACTIONS = ("schema", "er_diagram", "explain", "index_advice", "review", "query")
_SQL_PATH = {"type": "string", "description": "database (.sqlite / .db / .duckdb), data file (.parquet / .csv / .tsv / "
                                              ".json / .jsonl), .sql script or .prisma schema"}
_SQL_TEXT = {"type": "string", "description": "the statement (explain, index_advice, query) or SQL text to review "
                                              "instead of a file"}
_SQL_MAX_ROWS = {"type": "integer", "default": 100,
                 "description": "query: rows to return (clamped to 1-5000; 0 = the default)"}


def _sql_args(*required: str, rows: bool = False) -> dict:
    """One operation's arguments: path and sql (the required ones named), max_rows for query."""
    properties = {"path": _SQL_PATH, "sql": _SQL_TEXT, **({"max_rows": _SQL_MAX_ROWS} if rows else {})}
    return {"type": "object", "properties": properties, "required": list(required)}


class SqlDatabaseTool(Tool):
    name = "sql_database"
    group = "files"
    read_only = True
    keyword_only = True
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = ("SQL work that never writes: schema and er_diagram (Mermaid) of a SQLite / DuckDB file, .sql DDL, "
                   "Prisma schema or data file; explain (query plan); index_advice (SQLite, checked on a copy); review "
                   "(safety: DROP, DELETE / UPDATE without WHERE...); query (read-only, DuckDB / Parquet / CSV / "
                   "JSON). SQLite queries: query_sqlite; changes: edit_sqlite.")
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)
    operation_key = "action"
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(SQL_ACTIONS), "description": "Action"},
            "path": {**_SQL_PATH, "description": "Database, data file, .sql or .prisma"},
            "sql": {**_SQL_TEXT, "description": "Statement, or SQL to review"},
            "max_rows": {**_SQL_MAX_ROWS, "description": "query: rows, clamped 1-5000"},
        },
        "required": ["action"],
    }
    operations = {
        "schema": OperationSpec("Tables, columns, keys and indexes of a database, DDL script, Prisma schema or data "
                                "file", _sql_args("path")),
        "er_diagram": OperationSpec("Mermaid ER diagram of the same sources as schema", _sql_args("path")),
        "explain": OperationSpec("Query plan of a statement (SQLite or DuckDB / data file)", _sql_args("path", "sql")),
        "index_advice": OperationSpec("Indexes that remove full scans of a statement, checked on a copy of a SQLite "
                                      "database", _sql_args("path", "sql")),
        "review": OperationSpec("Static safety review of the SQL text, or of the .sql file in path", _sql_args()),
        "query": OperationSpec("One read-only statement on a DuckDB file or a data file", _sql_args("path", "sql",
                                                                                                    rows=True)),
    }

    def permission_summary(self, arguments: dict) -> str:
        sql = " ".join(str(arguments.get("sql") or "").split())
        return f"sql_database {arguments.get('action', '')}: {arguments.get('path') or ''}" + (f" — {sql[:200]}"
                                                                                           if sql else "")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.sqlite.guard import SqliteError
        from engine.tools.framework.base import resolve_target

        action = str(arguments.get("action") or "")
        if action not in SQL_ACTIONS:
            return ToolResult.failure(f"unknown action {action!r}: one of {', '.join(SQL_ACTIONS)}")
        raw = str(arguments.get("path") or "")
        path = resolve_target(raw, self.path_base(context)) if raw else None
        sql = str(arguments.get("sql") or "").strip()
        if path is not None and not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        try:
            if action == "review":
                return await self._review(path, sql)
            if path is None:
                return ToolResult.failure("path is required for this action (a database, data file, .sql or .prisma)")
            kind = _kind(path)
            if action in ("schema", "er_diagram"):
                return await self._schema(path, kind, action, context)
            if not sql:
                return ToolResult.failure("sql is required for this action")
            if kind == "sqlite":
                return await self._sqlite(path, sql, action, context)
            if kind in ("duckdb", "data"):
                try:
                    max_rows = int(arguments.get("max_rows") or 100)
                except (TypeError, ValueError):
                    max_rows = 100
                return await self._duckdb(path, "explain" if action == "explain" else "query", sql, context, max_rows)
            return ToolResult.failure(f"{path.name}: {action} needs a database or data file")
        except SqliteError as exc:
            return ToolResult.failure(str(exc))

    async def _review(self, path: Path | None, sql: str) -> ToolResult:
        from engine.coding.language_packs.sqlkit import review_sql

        text = sql or (await asyncio.to_thread(path.read_text, encoding="utf-8", errors="replace") if path else "")
        if not text.strip():
            return ToolResult.failure("nothing to review: give sql or a .sql file in path")
        findings = review_sql(text)
        if not findings:
            return ToolResult("Review: no dangerous statement found (DROP, TRUNCATE, DELETE / UPDATE without WHERE, "
                              "dropped columns, grants) and no common pitfall.")
        lines = [f"Review: {sum(1 for f in findings if f[0] == 'danger')} dangerous, "
                 f"{sum(1 for f in findings if f[0] == 'warning')} warnings (never run a dangerous statement on a real "
                 "database without the user's explicit consent):"]
        for severity, number, message, start in findings:
            where = f"statement {number}" if number else "script"
            lines.append(f"- [{severity}] {where}: {message}" + (f" — {start}" if start else ""))
        return ToolResult("\n".join(lines))

    async def _schema(self, path: Path, kind: str, action: str, context: ToolContext) -> ToolResult:
        from engine.coding.language_packs import sqlkit

        if kind == "sqlite":
            tables = await asyncio.to_thread(sqlkit.sqlite_schema, path)
        elif kind == "sql":
            tables = sqlkit.ddl_schema(await asyncio.to_thread(path.read_text, encoding="utf-8", errors="replace"))
        elif kind == "prisma":
            tables = sqlkit.prisma_schema(await asyncio.to_thread(path.read_text, encoding="utf-8", errors="replace"))
        elif kind in ("duckdb", "data"):
            return await self._duckdb(path, "schema", "", context, 2000, diagram=action == "er_diagram")
        else:
            return ToolResult.failure(f"{path.name}: not a database, .sql script or .prisma schema")
        if not tables:
            return ToolResult.failure(f"no table found in {path.name}")
        if action == "schema":
            services: SettingsView = context.services
            return ToolResult(truncate(f"{len(tables)} tables in {path.name}:\n{sqlkit.schema_text(tables)}",
                                       services.settings.agent.max_tool_output_chars))
        diagram = sqlkit.mermaid_er(tables)
        return ToolResult(f"ER diagram of {path.name} ({len(tables)} tables), Mermaid (create_diagram renders it):\n"
                          f"```mermaid\n{diagram}\n```")

    async def _sqlite(self, path: Path, sql: str, action: str, context: ToolContext) -> ToolResult:
        from engine.coding.language_packs import sqlkit
        from engine.coding.workspace.scratch import scratch_dir

        if action == "query":
            return ToolResult.failure("for SQLite use query_sqlite (read-only) with this statement")
        if action == "explain":
            plan = await asyncio.to_thread(sqlkit.explain_sqlite, path, sql)
            return ToolResult("EXPLAIN QUERY PLAN:\n" + "\n".join(f"  {line}" for line in plan))
        await context.status(msg("Checking the indexes of {name}", name=path.name))
        text = await asyncio.to_thread(sqlkit.index_advice, path, sql, scratch_dir(context) / "sql_index_check")
        return ToolResult(text)

    async def _duckdb(self, path: Path, action: str, sql: str, context: ToolContext, max_rows: int,
                      diagram: bool = False) -> ToolResult:
        from engine.coding.language_packs.sqlkit import DUCKDB_SCRIPT, is_read_only_sql
        from engine.tools.code.python_session import python_prefix
        from engine.sandbox.core import PURPOSE_SCRIPT, plan_for, run_sandboxed

        if action != "schema" and not is_read_only_sql(sql):
            # exactly one read-only statement (tokenized: quotes and comments cannot hide "; COPY ... TO 'file'")
            return ToolResult.failure("only ONE read-only statement (SELECT / WITH / EXPLAIN / DESCRIBE / SUMMARIZE): "
                                      "this tool never changes a database")
        services: SettingsView = context.services
        python = Path(str(services.settings.agent.python_executable))
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[path, python_prefix(python)], cwd=context.workspace,
                        network=False, include_project=False, timeout_s=DUCKDB_TIMEOUT_S)
        await context.status(msg("Reading {name} with DuckDB", name=path.name))
        memory_bytes = int(float(_setting(context, "duckdb_memory_mb", 200) or 0) * 1024 * 1024)
        run = await run_sandboxed(plan, [str(python), "-I", "-c", DUCKDB_SCRIPT, str(path), action, sql,
                                         str(max(1, min(max_rows, 5000))), str(max(0, memory_bytes))],
                                  context.workspace, DUCKDB_TIMEOUT_S, workspace=context.workspace,
                                  label=f"sql_database duckdb {path.name}")
        if run.code != 0:
            if "No module named 'duckdb'" in run.output:
                from engine.domains.framework.dependencies import missing_message
                from engine.coding.language_packs.toolchains import dependency
                return ToolResult.failure(missing_message(dependency("sql", "duckdb")))
            return ToolResult.failure(f"DuckDB failed: {_tail(run.output, 20)}")
        try:
            data = json.loads(run.output.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return ToolResult.failure(f"DuckDB output not understood: {_tail(run.output, 10)}")
        if action == "schema":
            return ToolResult(_duckdb_schema(path, data.get("rows") or [], diagram))
        from engine.formats.sqlite.reader import rows_table

        rows = [tuple(row) for row in data.get("rows") or []]
        if action == "explain":                     # DuckDB's plan is one text cell per part: shown as it is
            return ToolResult(truncate("EXPLAIN (DuckDB):\n" + "\n".join(str(row[-1]) for row in rows),
                                       services.settings.agent.max_tool_output_chars))
        text = rows_table(data.get("columns") or [], rows) if rows else "(no rows)"
        more = f", more exist (max_rows={max_rows})" if data.get("more") else ""
        return ToolResult(truncate(f"{len(rows)} rows{more}\n{text}", services.settings.agent.max_tool_output_chars))


def _duckdb_schema(path: Path, rows: list, diagram: bool) -> str:
    from engine.coding.language_packs.sqlkit import Column, Table, mermaid_er, schema_text

    tables: dict[str, Table] = {}
    for table, column, kind in rows:
        tables.setdefault(table, Table(table)).columns.append(Column(str(column), str(kind)))
    if diagram:
        return f"ER diagram of {path.name} (Mermaid):\n```mermaid\n{mermaid_er(list(tables.values()))}\n```"
    return f"{len(tables)} tables in {path.name}:\n{schema_text(list(tables.values()))}"


def _kind(path: Path) -> str:
    from engine.formats.sqlite import is_sqlite_file

    suffix = path.suffix.lower()
    if suffix == ".sql":
        return "sql"
    if suffix == ".prisma":
        return "prisma"
    if is_sqlite_file(path):
        return "sqlite"
    if suffix in (".duckdb", ".ddb", ".db"):
        return "duckdb"
    if suffix in (".parquet", ".csv", ".tsv", ".json", ".jsonl", ".ndjson"):
        return "data"
    return ""


TOOLS = (LangCheckTool, SqlDatabaseTool)
