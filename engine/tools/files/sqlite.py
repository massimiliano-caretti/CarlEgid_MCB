"""
SQLite databases: query_sqlite, edit_sqlite, and the description used by inspect_file / summarize_document
(inspect_sqlite) and by uploads (a one-line description, sqlite.describe_attachments).

Reading (engine/formats/sqlite/reader.py through guard.open_readonly): the file is opened read-only (URI mode=ro) with an
authorizer that refuses every write, ATTACH and extension loading, defensive mode, a time limit and bounded rows:
a database is untrusted data, and a query can never change it.

Writing (edit_sqlite, engine/formats/sqlite/writer.py): SQL statements, migration files (.sql), CSV and Parquet imports,
applied in ONE transaction to
  - a COPY of the database in the chat's outputs folder (default: the original is never touched; an earlier result
    is never overwritten), or a new database there (no path);
  - the database itself only with in_place=true AND the user named that database (its file name) in their messages
    of this turn; then the normal write permission applies as for write_file (free in the working folder and the
    open project, asked elsewhere; the user's path rules for writing; CarlEgid's own folders never), and a backup
    copy is written to the outputs folder first.
The SQL executed is saved next to the result as a migration file (<name>_migration.sql) to review or apply
elsewhere. Parquet files are converted to CSV by the agent's Python (pyarrow) in the sandbox.

These tools are NOT core tools: engine/agents/tool_choice/tool_selector/ offers them only when the request names SQLite or a
.sqlite / .db file, never through the semantic extras, so the prompt of unrelated turns stays byte-identical.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
from pathlib import Path

from engine.core.i18n import msg
from engine.storage.output_names import clean_stem, free_file
from engine.tools.framework.base import PATH_SCOPE_READ, PATH_SCOPE_WRITE, PROJECT_FILES, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

PARQUET_TIMEOUT_S = 300
OPERATION_KINDS = ("sql", "sql_file", "import_csv", "import_parquet")      # engine/formats/sqlite/writer.py OPERATIONS
IMPORT_MODES = ("create", "append", "replace")                            # writer.py IMPORT_MODES
_CELL = {"type": ["string", "number", "null"]}
# query_sqlite's structured result (MCP structuredContent, AR-8): the rows or the schema as a record; the text is what
# the model reads
QUERY_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "database": {"type": "string"},
        "kind": {"type": "string", "enum": ["query", "describe"]},
        "columns": {"type": "array", "items": {"type": "string"}, "description": "query: result columns"},
        "rows": {"type": "array", "items": {"type": "array", "items": _CELL},
                 "description": "query: the rows returned (blobs as '<blob N bytes>')"},
        "row_count": {"type": "integer"},
        "more": {"type": "boolean", "description": "query: more rows exist than max_rows"},
        "csv": {"type": "string", "description": "query: the CSV written (export_csv)"},
        "tables": {"type": "array", "description": "describe: tables, views, virtual tables", "items": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "kind": {"type": "string"},
                           "columns": {"type": "array", "items": {"type": "string"}},
                           "rows": {"type": ["integer", "null"], "description": "null: not counted"}},
            "required": ["name", "kind", "columns"]}},
    },
    "required": ["database", "kind"],
}
PARQUET_CONVERTER = (
    "import sys\n"
    "sys.path.insert(0, sys.argv[3])\n"
    "import carlegid_data\n"
    "carlegid_data.save(carlegid_data.load(sys.argv[1]), sys.argv[2])\n"
)


def sqlite_settings(context_or_settings):
    from engine.core.settings import SqliteSettings

    settings = getattr(context_or_settings, "services", None)
    settings = settings.settings if settings is not None else context_or_settings
    return getattr(settings, "sqlite", None) or SqliteSettings()


def _stem(text: str) -> str:
    return clean_stem(text, "database", limit=80, dots=False)


def free_target(folder: Path, stem: str, suffix: str) -> Path:
    """outputs/<stem><suffix>, or <stem>_2... when it exists: an earlier result is never overwritten."""
    return free_file(folder, stem, suffix, mkdir=False)


async def inspect_sqlite(path: Path, context: ToolContext, structured: bool = False) -> ToolResult:
    """
    Description of a SQLite database (used by inspect_file, summarize_document and query_sqlite without sql);
    structured=True (query_sqlite) adds the tables as its structured result.
    """
    from engine.formats.sqlite.guard import SqliteError
    from engine.formats.sqlite.reader import describe_info, inspect_database

    settings = sqlite_settings(context)
    try:
        info = await asyncio.to_thread(inspect_database, path, timeout_s=settings.query_timeout_s,
                                       sample_rows=int(settings.sample_rows), max_tables=int(settings.max_tables),
                                       count_timeout_s=settings.count_timeout_s)
    except (SqliteError, OSError) as exc:
        return ToolResult.failure(f"SQLite database not read: {exc}")
    text = describe_info(info, path)
    record = {"database": str(path), "kind": "describe", "tables": [
        {"name": str(table.name), "kind": str(table.kind), "columns": [str(column["name"]) for column in table.columns],
         "rows": table.rows} for table in info.tables]} if structured else None
    services: SettingsView = context.services
    return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), structured=record)


def cell_value(value):
    """One cell for the structured result: JSON numbers, strings and null as they are, anything else as its text."""
    from engine.formats.sqlite.reader import cell_text

    if value is None or isinstance(value, (str, int)) and not isinstance(value, bool):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    return cell_text(value, 1_000_000)


class QuerySqliteTool(Tool):
    name = "query_sqlite"
    read_only = True
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    group = "files"
    description = (
        "Reads a SQLite database (.sqlite, .db, .gpkg...) read-only: without sql it describes the schema (tables, "
        "columns, row counts, indexes, foreign keys, views, triggers, first rows); with sql it runs ONE read-only "
        "statement (SELECT / WITH / read PRAGMA / EXPLAIN) and returns the rows. export_csv=true also writes them as a "
        "CSV in outputs/. To change a database: edit_sqlite."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Database file"},
            "sql": {"type": "string", "description": "Statement (omitted: describe)"},
            "params": {"type": ["array", "object"], "items": {"type": ["string", "number", "boolean", "null"]},
                       "additionalProperties": {"type": ["string", "number", "boolean", "null"]},
                       "description": "Values: a list for ?, an object for :name"},
            "max_rows": {"type": "integer", "description": "Rows (0: setting)"},
            "export_csv": {"type": "boolean", "description": "Also write a CSV"},
        },
        "required": ["path"],
    }
    output_schema = QUERY_OUTPUT_SCHEMA
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        from engine.tools.files.files import is_sensitive_path
        return is_sensitive_path(arguments.get("path"), context)

    def permission_summary(self, arguments: dict) -> str:
        sql = " ".join(str(arguments.get("sql") or "").split())
        return f"query_sqlite: {arguments.get('path')}" + (f" — {sql[:300]}" if sql else " (describe)")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.sqlite import is_sqlite_file
        from engine.formats.sqlite.guard import SqliteError
        from engine.formats.sqlite.reader import export_query_csv, rows_table, run_query

        path = resolve_target(str(arguments.get("path") or ""), self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        if not is_sqlite_file(path):
            return ToolResult.failure(f"{path.name} is not a SQLite database (no 'SQLite format 3' header)")
        sql = str(arguments.get("sql") or "").strip()
        if not sql:
            return await inspect_sqlite(path, context, structured=True)
        settings = sqlite_settings(context)
        limit = max(1, min(int(arguments.get("max_rows") or settings.max_rows), int(settings.max_rows) * 10))
        params = arguments.get("params")
        await context.status(msg("Querying the database {name}", name=path.name))
        try:
            result = await asyncio.to_thread(run_query, path, sql, params, max_rows=limit,
                                             timeout_s=settings.query_timeout_s)
        except SqliteError as exc:
            return ToolResult.failure(str(exc))
        if result.columns:
            text = rows_table(result.columns, result.rows) if result.rows else "(no rows)"
            count = f"{len(result.rows)} rows" + (f" shown, more exist (max_rows={limit})" if result.more else "")
            text = f"{count}\n{text}"
        else:
            text = "Statement run (no result columns)."
        files: list[Path] = []
        record = {"database": str(path), "kind": "query", "columns": [str(name) for name in result.columns],
                  "rows": [[cell_value(value) for value in row] for row in result.rows],
                  "row_count": len(result.rows), "more": bool(result.more)}
        if arguments.get("export_csv") and result.columns:
            outputs = context.workspace / "outputs"
            target = free_target(outputs, _stem(f"{path.stem}_query"), ".csv")
            try:
                written = await asyncio.to_thread(export_query_csv, path, sql, params, target,
                                                  max_rows=int(settings.max_export_rows),
                                                  timeout_s=settings.query_timeout_s)
            except (SqliteError, OSError) as exc:
                return ToolResult.failure(f"CSV not written: {exc}")
            files.append(target)
            record["csv"] = str(target)
            text += f"\nCSV written: {target} ({written} rows" + (
                f", stopped at sqlite.max_export_rows={settings.max_export_rows}" if written >= settings.max_export_rows
                else "") + ")"
        services: SettingsView = context.services
        return ToolResult(truncate(text, services.settings.agent.max_tool_output_chars), files=files,
                          structured=record)


def names_database(path: Path, texts: list[str]) -> bool:
    """
    True when the user's own words of this turn name the database (its file name, or its full path) as a whole
    name: "a.db" is not named by a message about "data.db" (the consent to change the original in place).
    """
    pattern = re.compile("|".join(rf"(?<![\w.-]){re.escape(name)}(?![\w-])"
                                  for name in dict.fromkeys((str(path).lower(), path.name.lower())) if name))
    return any(pattern.search(text.lower()) for text in texts if text)


class EditSqliteTool(Tool):
    name = "edit_sqlite"
    project_writes = PROJECT_FILES        # in_place changes the database itself (delegation/writers.py)
    group = "documents"
    path_scope = PATH_SCOPE_READ        # the database and the files named by the operations are read; the result
    path_arguments = ("path",)          # goes into the outputs folder (in_place: write rules checked in run())
    description = (
        "Changes a SQLite database into a COPY in outputs/ (the original untouched), or creates a new one (no path); "
        "inspect it first with query_sqlite. The operations run in ONE transaction: SQL, a .sql migration file, a "
        "CSV or Parquet import. Returns the files and the row counts before/after. in_place=true changes the "
        "database itself (backup first): ONLY if the user named it and asked to change it."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Database (omitted: new)"},
            "operations": {"type": "array", "description": "Changes, in order", "items": {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": list(OPERATION_KINDS), "description": "Kind"},
                    "sql": {"type": "string", "description": "sql: statements"},
                    "path": {"type": "string", "description": "File"},
                    "table": {"type": "string", "description": "Import table"},
                    "mode": {"type": "string", "enum": list(IMPORT_MODES), "default": "create",
                             "description": "Import mode"},
                },
                "required": ["op"]}},
            "filename": {"type": "string", "description": "Output name"},
            "in_place": {"type": "boolean", "description": "Change the original"},
        },
        "required": ["operations"],
    }
    # Writes a new copy by default; in_place keeps a backup copy first (outputs folder)
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        """The database and every file an operation reads (CSV, Parquet, migration files): the read rules see all."""
        paths = super().target_paths(arguments, context)
        base = self.path_base(context)
        for operation in arguments.get("operations") or []:
            if isinstance(operation, dict) and isinstance(operation.get("path"), str) and operation["path"].strip():
                paths.append(resolve_target(operation["path"], base))
        return paths

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        from engine.coding.workspace.paths import is_freely_writable
        from engine.tools.files.files import is_sensitive_path

        if any(is_sensitive_path(str(p)) for p in self.target_paths(arguments, context)):
            return True
        if not arguments.get("in_place") or not str(arguments.get("path") or "").strip():
            return False
        # Writing the user's database: the rule of write_file (free in the working folder / open project)
        target = resolve_target(str(arguments["path"]), self.path_base(context))
        return not is_freely_writable(target, context) or self._write_rule(target, context) == "ask"

    def permission_summary(self, arguments: dict) -> str:
        operations = arguments.get("operations") if isinstance(arguments.get("operations"), list) else []
        kinds = ", ".join(str(op.get("op")) for op in operations[:8] if isinstance(op, dict))
        where = "IN PLACE (the database itself)" if arguments.get("in_place") else "on a copy in the outputs folder"
        sql = "; ".join(" ".join(str(op.get("sql") or "").split())[:200] for op in operations[:4]
                        if isinstance(op, dict) and op.get("op") == "sql")
        return (f"edit_sqlite {where}: {arguments.get('path') or '(new database)'} ({len(operations)} operations"
                + (f": {kinds}" if kinds else "") + ")" + (f"\n{sql}" if sql else ""))

    @staticmethod
    def _write_rule(target: Path, context: ToolContext) -> str | None:
        store = getattr(context.services, "path_rules", None)
        if store is None:
            return None
        from engine.security.permissions.path_rules import match_rule
        try:
            decision = match_rule(store.rules_for(context), PATH_SCOPE_WRITE, Path(os.path.realpath(target)),
                                  context.project_root)
        except Exception as exc:                       # the rules store must not break the tool
            logger.warning("Path rules for edit_sqlite not read: %s", exc)
            return None
        return decision.action if decision is not None else None

    def _in_place_problem(self, path: Path, context: ToolContext) -> str | None:
        from engine.coding.workspace.paths import is_freely_writable
        from engine.coding.workspace.protected_paths import write_problem
        from engine.tools.web.browser import turn_user_texts

        if not names_database(path, turn_user_texts(context)):
            return (f"in_place refused: the user did not name {path.name} in their message. Changes go to a copy "
                    "(call again without in_place), or ask the user to confirm by naming the database.")
        if not context.computer_access and not is_freely_writable(path, context):
            return "with computer access disabled I can write only in the working folder of the chat"
        protected = write_problem(path, context)
        if protected:
            return protected
        if self._write_rule(path, context) == "deny":
            return f"a permission rule of the user DENIES writing {path}: change a copy instead"
        return None

    async def _parquet_to_csv(self, source: Path, context: ToolContext) -> Path:
        """The rows of a Parquet file as a CSV in the working folder (pyarrow runs in the agent's Python, sandboxed)."""
        from engine.formats.sqlite.guard import SqliteError
        from engine.tools.code.execution import DATA_PYLIB
        from engine.tools.code.python_session import python_prefix
        from engine.sandbox.core import PURPOSE_SCRIPT, plan_for, run_sandboxed

        services: SettingsView = context.services
        agent = services.settings.agent
        folder = context.workspace / "scripts" / "sqlite_import"
        folder.mkdir(parents=True, exist_ok=True)
        target = free_target(folder, _stem(source.stem), ".csv")
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[source, DATA_PYLIB,
                                                                   python_prefix(Path(agent.python_executable))],
                        cwd=context.workspace, network=False, include_project=False, timeout_s=PARQUET_TIMEOUT_S)
        run = await run_sandboxed(plan, [str(agent.python_executable), "-I", "-c", PARQUET_CONVERTER, str(source),
                                         str(target), str(DATA_PYLIB)],
                                  context.workspace, PARQUET_TIMEOUT_S, workspace=context.workspace,
                                  label=f"edit_sqlite parquet {source.name}")
        if run.code != 0 or not target.is_file():
            raise SqliteError(f"{source.name} not converted (the agent's Python needs pyarrow): "
                              f"{run.output.strip()[-400:]}")
        return target

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.sqlite import is_sqlite_file
        from engine.formats.sqlite.guard import SqliteError
        from engine.formats.sqlite.reader import inspect_database
        from engine.formats.sqlite.writer import apply_operations, copy_database, migration_text

        operations = arguments.get("operations") or []
        if not isinstance(operations, list) or not operations:
            return ToolResult.failure("give the operations to apply")
        settings = sqlite_settings(context)
        base = self.path_base(context)
        raw = str(arguments.get("path") or "").strip()
        source = resolve_target(raw, base) if raw else None
        if source is not None:
            if not source.is_file():
                return ToolResult.failure(f"file not found: {source}")
            if not is_sqlite_file(source):
                return ToolResult.failure(f"{source.name} is not a SQLite database (no 'SQLite format 3' header)")
        in_place = bool(arguments.get("in_place")) and source is not None
        if in_place:
            problem = self._in_place_problem(source, context)
            if problem:
                return ToolResult.failure(problem)
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        suffix = source.suffix if source is not None and source.suffix else ".sqlite"
        default_stem = f"{source.stem}_edited" if source is not None else "database"
        stem = _stem(str(arguments.get("filename") or default_stem))
        await context.status(msg("Changing the database {name}", name=source.name if source else stem + suffix))
        lines: list[str] = []
        files: list[Path] = []
        before: dict = {}
        target: Path | None = None
        try:
            if source is not None:
                before = (await asyncio.to_thread(inspect_database, source, timeout_s=settings.query_timeout_s,
                                                  sample_rows=0, max_tables=int(settings.max_tables),
                                                  count_timeout_s=settings.count_timeout_s)).table_counts()
            if in_place:
                backup = free_target(outputs, _stem(f"{source.stem}_backup"), suffix)
                await asyncio.to_thread(copy_database, source, backup, settings.query_timeout_s)
                files.append(backup)
                target = source
                lines.append(f"Backup copy written first: {backup}")
            else:
                target = free_target(outputs, stem, suffix)
                if source is not None:
                    await asyncio.to_thread(copy_database, source, target, settings.query_timeout_s)
            parquet_csvs: dict[Path, Path] = {}
            for operation in operations:               # conversions first: nothing waits inside the transaction
                if isinstance(operation, dict) and operation.get("op") == "import_parquet":
                    parquet = resolve_target(str(operation.get("path") or ""), base)
                    if not parquet.is_file():
                        raise SqliteError(f"file not found: {parquet}")
                    parquet_csvs[parquet] = await self._parquet_to_csv(parquet, context)
            try:
                result = await asyncio.to_thread(
                    apply_operations, target, operations, lambda text: resolve_target(text, base),
                    settings.write_timeout_s, lambda parquet: parquet_csvs[parquet])
            finally:
                for csv_path in parquet_csvs.values():
                    csv_path.unlink(missing_ok=True)
        except (SqliteError, OSError) as exc:
            if not in_place and target is not None:
                target.unlink(missing_ok=True)         # no half-made copy is left in the outputs folder
            return ToolResult.failure(f"{exc} " + ("(the database is unchanged: the transaction was rolled back)"
                                                   if in_place else "(nothing was written)"))
        migration = free_target(outputs, _stem(f"{target.stem}_migration"), ".sql")
        migration.write_text(migration_text(result, source.name if source else target.name), encoding="utf-8")
        if not in_place:
            files.append(target)
        files.append(migration)
        after = (await asyncio.to_thread(inspect_database, target, timeout_s=settings.query_timeout_s, sample_rows=0,
                                         max_tables=int(settings.max_tables),
                                         count_timeout_s=settings.count_timeout_s)).table_counts()
        if in_place:
            lines.append(f"Database changed in place: {source}")
        elif source is not None:
            lines.append(f"Edited copy written: {target} (original unchanged: {source})")
        else:
            lines.append(f"New database written: {target}")
        lines.append(f"Applied in one transaction: {result.statements} statements, {result.changes} rows changed")
        lines += [f"- {line}" for line in result.log]
        lines.append(f"Migration file (the SQL run): {migration}")
        lines.append("Tables after the change:\n" + table_changes(before, after))
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars),
                          files=files)


def table_changes(before: dict, after: dict) -> str:
    lines = []
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name, "absent"), after.get(name, "absent")
        if name not in before:
            lines.append(f"  + {name}: {new} rows (new)")
        elif name not in after:
            lines.append(f"  - {name}: dropped (had {old} rows)")
        elif old != new:
            lines.append(f"  ~ {name}: {old} -> {new} rows")
        else:
            lines.append(f"    {name}: {new} rows")
    return "\n".join(lines) or "  (no tables)"
