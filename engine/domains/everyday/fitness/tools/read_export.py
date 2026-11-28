"""The FitnessReadExportTool tool."""

from __future__ import annotations

import asyncio


from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish
from engine.domains.everyday.fitness.tool_schemas import (
    READ_EXPORT_DESCRIPTION, READ_EXPORT_SCHEMA, WRITES_CHART)
from engine.tools.files.files import is_sensitive_path

from engine.domains.everyday.fitness.tools.common import (
    _FitnessTool,
    _analysis_text,
    _chart,
    _readable_file,
    fitness_settings,
)
from engine.core.service_views import SettingsView


class FitnessReadExportTool(_FitnessTool):
    name = "fitness_read_export"
    read_only = True
    path_scope = PATH_SCOPE_READ
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("path",)
    description = READ_EXPORT_DESCRIPTION
    input_schema = READ_EXPORT_SCHEMA
    annotations = WRITES_CHART

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return is_sensitive_path(arguments.get("path"), context)     # relative = from the project, as run() reads it

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.fitness import exercises as lib
        from engine.domains.everyday.fitness import imports
        from engine.domains.everyday.fitness.log import analyse

        try:
            path = _readable_file(arguments.get("path", ""), context)
        except (FileNotFoundError, ValueError) as exc:
            return ToolResult.failure(str(exc))
        services: SettingsView = context.services
        settings = fitness_settings(services.settings)
        fmt = str(arguments.get("format") or "auto")
        self.mark(context)
        await context.status(msg("Reading {name} (stays on this computer)", name=path.name))
        try:
            if fmt == "apple_health" or path.suffix.lower() == ".xml":
                data = await asyncio.to_thread(imports.read_apple_health, path, tuple(arguments.get("types") or ()),
                                               str(arguments.get("start") or ""), str(arguments.get("end") or ""))
                return finish(context, self._apple_text(data))
            rows, report = await asyncio.to_thread(imports.read_file, path, arguments.get("unit") or settings.units,
                                                   "" if fmt == "auto" else fmt)
        except (imports.ImportFailure, ValueError, OSError) as exc:
            return ToolResult.failure(f"{path.name}: {exc}")
        items, _ = lib.library(services.settings)
        only = arguments.get("exercises") or None
        result = analyse(rows, items, only, int(arguments.get("target_reps") or 5),
                         float(arguments.get("target_rpe") or 8), settings.plate_increment_kg)
        files = []
        if arguments.get("chart", True):
            made = await asyncio.to_thread(_chart, result, only, context, f"{path.stem}_e1rm")
            files = [made] if made else []
        text = (f"{path.name}: {report['format']} export, {report['sets']} sets"
                + (f", {report['skipped_rows']} rows not readable" if report["skipped_rows"] else "") + ".\n"
                + _analysis_text(result) + (f"\nChart: {files[0]}" if files else ""))
        return finish(context, text, files)

    @staticmethod
    def _apple_text(data: dict) -> str:
        lines = [f"Apple Health export: {data['records']:,} records read (streamed)."]
        for kind, days in data["daily"].items():
            if not days:
                continue
            values = list(days.items())
            unit = data["units"].get(kind, "")
            last = values[-14:]
            lines.append(f"- {kind} ({unit}): {len(values)} days, {values[0][0]}..{values[-1][0]}; first "
                         f"{values[0][1]:g}, last {values[-1][1]:g}; last 14 days: "
                         + ", ".join(f"{d} {v:g}" for d, v in last))
        if data["workouts"]:
            lines.append(f"Workouts: {len(data['workouts'])}; the last ones:")
            for item in data["workouts"][-10:]:
                lines.append(f"- {item['date']} {item['type']} {item['duration'] or 0:g} {item['duration_unit']}"
                             + (f", {item['energy']:g} {item['energy_unit']}" if item["energy"] else ""))
        return "\n".join(lines)
