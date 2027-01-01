"""The FitnessLogTool tool."""

from __future__ import annotations

import asyncio
from datetime import date


from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish, to_json
from engine.domains.everyday.fitness.tool_schemas import (
    LOG_ANNOTATIONS, LOG_DESCRIPTION, LOG_OPERATIONS, LOG_PROPERTIES)
from engine.tools.files.files import is_sensitive_path

from engine.domains.everyday.fitness.tools.common import (
    _FitnessTool,
    _analysis_text,
    _chart,
    _readable_file,
    fitness_settings,
)
from engine.core.service_views import SettingsView


class FitnessLogTool(_FitnessTool):
    name = "fitness_log"
    read_only = False                            # writes the training log on this computer
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = LOG_DESCRIPTION
    input_schema = {"type": "object", "properties": LOG_PROPERTIES, "required": ["action"]}
    operation_key = "action"
    operations = LOG_OPERATIONS
    annotations = LOG_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"), context)     # relative = from the project, as run() reads it

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.fitness.log import LogStore

        services: SettingsView = context.services
        store = LogStore(services.settings.paths.data_dir, context.user_id)
        action = str(arguments.get("action") or "")
        client = str(arguments.get("client") or "me")
        consent = bool(arguments.get("client_consent"))
        self.mark(context)
        try:
            if action == "clients":
                return finish(context, "Training logs on this computer: " + (", ".join(store.clients()) or "none"))
            if action == "add_sets":
                rows = [self._set(row) for row in arguments.get("sets") or []]
                if not rows:
                    return ToolResult.failure("no sets given")
                added, known = store.add_sets(rows, client, consent)
                return finish(context, f"{added} sets added to the log of {client}" +
                               (f" ({known} were already there)" if known else ""))
            if action == "add_body":
                entry = dict(arguments.get("measurement") or {})
                entry["date"] = str(entry.get("date") or date.today().isoformat())[:10]
                date.fromisoformat(entry["date"])
                if not any(isinstance(v, (int, float)) for k, v in entry.items() if k != "date"):
                    return ToolResult.failure("no numeric measurement given")
                store.add_body(entry, client, consent)
                return finish(context, f"measurement of {entry['date']} added to the log of {client}")
            if action == "import":
                return await self._import(arguments, context, store, client, consent)
            if action == "analyse":
                return await self._analyse(arguments, context, store, client)
            if action == "body_trend":
                from engine.domains.everyday.fitness.log import body_trend
                return finish(context, f"Body measurements of {client}:\n" + to_json(body_trend(store.body(client))))
        except PermissionError as exc:
            return ToolResult.failure(str(exc))
        except FileNotFoundError as exc:
            return ToolResult.failure(f"{exc}: add sets or import an export first")
        except (ValueError, KeyError, TypeError) as exc:
            return ToolResult.failure(f"fitness_log {action}: {exc}")
        return ToolResult.failure("action must be add_sets, add_body, import, analyse, body_trend or clients")

    @staticmethod
    def _set(row: dict) -> dict:
        day = str(row.get("date") or date.today().isoformat())[:10]
        date.fromisoformat(day)
        out = {"date": day, "exercise": str(row["exercise"]).strip(), "source": "manual"}
        for key, cast in (("weight_kg", float), ("reps", int), ("rpe", float), ("set_index", int)):
            if row.get(key) is not None:
                out[key] = cast(row[key])
        return out

    async def _import(self, arguments, context, store, client, consent) -> ToolResult:
        from engine.domains.everyday.fitness import imports

        try:
            path = _readable_file(arguments.get("path", ""), context)
        except (FileNotFoundError, ValueError) as exc:
            return ToolResult.failure(str(exc))
        services: SettingsView = context.services
        settings = fitness_settings(services.settings)
        try:
            rows, report = await asyncio.to_thread(imports.read_file, path, arguments.get("unit") or settings.units)
        except imports.ImportFailure as exc:
            return ToolResult.failure(f"{path.name}: {exc}")
        added, known = store.add_sets(rows, client, consent)
        return finish(context, f"{path.name} ({report['format']}): {added} sets added to the log of {client}, "
                                f"{known} already there, {report['skipped_rows']} rows not readable.")

    async def _analyse(self, arguments, context, store, client) -> ToolResult:
        from engine.domains.everyday.fitness import exercises as lib
        from engine.domains.everyday.fitness.log import analyse

        rows = store.sets(client)
        if not rows:
            return ToolResult.failure(f"the log of {client} has no sets yet")
        services: SettingsView = context.services
        items, _ = lib.library(services.settings)
        only = arguments.get("exercises") or None
        result = analyse(rows, items, only, int(arguments.get("target_reps") or 5),
                         float(arguments.get("target_rpe") or 8),
                         fitness_settings(services.settings).plate_increment_kg)
        files = []
        if arguments.get("chart", True):
            made = await asyncio.to_thread(_chart, result, only, context, f"log_{client}_e1rm")
            files = [made] if made else []
        return finish(context, f"Training log of {client}:\n" + _analysis_text(result)
                       + (f"\nChart: {files[0]}" if files else ""), files)
