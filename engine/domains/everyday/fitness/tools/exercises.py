"""The FitnessExercisesTool tool."""

from __future__ import annotations



from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish, to_json
from engine.domains.everyday.fitness.tool_schemas import (
    EXERCISES_DESCRIPTION, EXERCISES_SCHEMA, OFFLINE_READ)

from engine.domains.everyday.fitness.tools.common import _FitnessTool
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Exercise library and programmes
# --------------------------------------------------------------------------- #

class FitnessExercisesTool(_FitnessTool):
    name = "fitness_exercises"
    read_only = True
    description = EXERCISES_DESCRIPTION
    input_schema = EXERCISES_SCHEMA
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.fitness import exercises as lib

        services: SettingsView = context.services
        items, notes = lib.library(services.settings)
        if arguments.get("name"):
            found = lib.find(items, str(arguments["name"]))
            if found is None:
                return ToolResult.failure(f"no exercise named {arguments['name']!r} in the library")
            return finish(context, to_json(found.to_dict()))
        equipment = {lib.equipment_name(e) for e in arguments.get("equipment") or []} or None
        found = lib.search(items, str(arguments.get("query") or ""), str(arguments.get("muscle") or ""), equipment,
                           str(arguments.get("level") or ""), int(arguments.get("limit") or 15))
        sources = "built-in library" + ("; " + "; ".join(notes) if notes else
                                        " only (free-exercise-db / wger not installed on this computer)")
        lines = [f"{len(found)} exercises ({sources}):"]
        for e in found:
            lines.append(f"- {e.name} [{e.key}]: {', '.join(e.primary)}"
                         + (f" (+ {', '.join(e.secondary)})" if e.secondary else "")
                         + f"; {', '.join(e.equipment)}; {e.level}; {e.source}")
        return finish(context, "\n".join(lines))
