"""The FitnessEnduranceTool tool."""

from __future__ import annotations



from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish, to_json
from engine.domains.everyday.fitness.tool_schemas import (
    ENDURANCE_DESCRIPTION, ENDURANCE_OPERATIONS,
    ENDURANCE_PROPERTIES, OFFLINE_READ)

from engine.domains.everyday.fitness.tools.common import NOT_ADVICE, _FitnessTool


# --------------------------------------------------------------------------- #
# Endurance and readiness
# --------------------------------------------------------------------------- #

class FitnessEnduranceTool(_FitnessTool):
    name = "fitness_endurance"
    read_only = True
    description = ENDURANCE_DESCRIPTION
    input_schema = {"type": "object", "properties": ENDURANCE_PROPERTIES}
    operation_key = "action"
    operations = ENDURANCE_OPERATIONS
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.fitness import endurance

        try:
            if arguments.get("action") == "race_predict":
                return finish(context, to_json(endurance.race_predictions(arguments.get("distance_km") or 0,
                                                                         arguments.get("time") or 0)))
            plan = endurance.running_plan(str(arguments.get("goal") or ""), str(arguments.get("level") or "beginner"),
                                          int(arguments.get("days") or 4), arguments.get("weeks"),
                                          arguments.get("current_km"))
        except (endurance.EnduranceError, TypeError, ValueError) as exc:
            return ToolResult.failure(f"fitness_endurance: {exc}")
        return finish(context, endurance.plan_markdown(plan) + "\n\n" + NOT_ADVICE)
