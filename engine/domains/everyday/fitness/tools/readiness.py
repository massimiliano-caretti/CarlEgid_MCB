"""The FitnessReadinessTool tool."""

from __future__ import annotations

import asyncio


from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish, to_json
from engine.domains.everyday.fitness.tool_schemas import (
    OFFLINE_READ, READINESS_DESCRIPTION,
    READINESS_SCHEMA)

from engine.domains.everyday.fitness.tools.common import NOT_ADVICE, _FitnessTool, _readable_file


class FitnessReadinessTool(_FitnessTool):
    name = "fitness_readiness"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    reads_external_files = True
    description = READINESS_DESCRIPTION
    input_schema = READINESS_SCHEMA
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.fitness import endurance

        self.mark(context)
        try:
            rows = list(arguments.get("rows") or [])
            if arguments.get("path"):
                rows = await asyncio.to_thread(endurance.read_rows, _readable_file(str(arguments["path"]), context))
            acwr = arguments.get("acwr")
            result = endurance.readiness(rows, float(acwr) if acwr not in (None, "") else None)
        except (endurance.EnduranceError, OSError, TypeError, ValueError) as exc:
            return ToolResult.failure(f"fitness_readiness: {exc}")
        return finish(context, to_json(result) + "\n\n" + NOT_ADVICE)
