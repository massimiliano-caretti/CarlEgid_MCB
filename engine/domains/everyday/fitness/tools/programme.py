"""The FitnessProgrammeTool tool."""

from __future__ import annotations

import asyncio
from datetime import date


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish
from engine.domains.everyday.fitness.tool_schemas import (
    PROGRAMME_ANNOTATIONS,
    PROGRAMME_DESCRIPTION, PROGRAMME_SCHEMA)
from engine.tools.media.subtitles import unique_output

from engine.domains.everyday.fitness.tools.common import NOT_ADVICE, _FitnessTool, _outputs
from engine.core.service_views import SettingsView


class FitnessProgrammeTool(_FitnessTool):
    name = "fitness_programme"
    read_only = False                            # writes the Excel / .ics files into the chat's outputs folder
    description = PROGRAMME_DESCRIPTION
    input_schema = PROGRAMME_SCHEMA
    annotations = PROGRAMME_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.fitness import exercises as lib
        from engine.domains.everyday.fitness import programme

        raw = [str(e).lower() for e in arguments.get("equipment") or ["gym"]]
        equipment: set[str] = set()
        for item in raw:
            equipment |= programme.GYM_EQUIPMENT if item == "gym" else programme.HOME_EQUIPMENT if item == "home" \
                else {lib.equipment_name(item)}
        services: SettingsView = context.services
        items, _ = lib.library(services.settings)
        try:
            plan = programme.generate(arguments.get("goal", "hypertrophy"), arguments.get("level", "beginner"),
                                      int(arguments.get("days") or 3), equipment, int(arguments.get("weeks") or 8),
                                      str(arguments.get("periodisation") or ""), items,
                                      arguments.get("deload_every"))
        except ValueError as exc:
            return ToolResult.failure(f"fitness_programme: {exc}")
        files = []
        export = set(arguments.get("export") or [])
        stem = f"programme_{plan['goal']}_{plan['days_per_week']}d"
        try:
            if "xlsx" in export:
                files.append(await asyncio.to_thread(programme.write_excel, plan,
                                                     unique_output(_outputs(context), stem, ".xlsx")))
            if "ics" in export:
                start = date.fromisoformat(str(arguments.get("start_date"))[:10]) if arguments.get("start_date") \
                    else date.today()
                text = programme.ics_calendar(plan, start, tuple(arguments.get("weekdays") or ()) or None,
                                              int(18 if arguments.get("hour") is None else arguments["hour"]))
                target = unique_output(_outputs(context), stem, ".ics")
                target.write_text(text, encoding="utf-8", newline="")
                files.append(target)
        except ImportError:
            return ToolResult.failure("fitness_programme export: the Excel workbook needs openpyxl (not installed)")
        except (ValueError, OSError) as exc:
            return ToolResult.failure(f"fitness_programme export: {exc}")
        text = programme.markdown(plan)
        if files:
            text += "\n\nFiles: " + ", ".join(str(f) for f in files)
        return finish(context, text + "\n\n" + NOT_ADVICE, files)
