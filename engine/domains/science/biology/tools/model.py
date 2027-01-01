"""The BioModelTool tool."""

from __future__ import annotations

import asyncio

from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _BioTool, deliver


class BioModelTool(_BioTool):
    name = "bio_population_model"
    description = specs.MODEL_DESCRIPTION
    input_schema = specs.MODEL_SCHEMA
    operation_key = "model"
    operations = specs.MODEL_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import models

        model = str(arguments.get("model") or "")
        params = arguments.get("params") if isinstance(arguments.get("params"), dict) else {}
        try:
            if model == "epi_measures":
                report = models.epi_measures(params)
            else:
                if not arguments.get("t_end"):
                    return ToolResult.failure("give t_end (the simulated time)")
                # up to millions of RK4 steps in Python: off the event loop
                report = await asyncio.to_thread(models.simulate, model, params, float(arguments["t_end"]),
                                                 arguments.get("dt"), str(arguments.get("time_unit") or "days"))
        except (BiologyError, TypeError, ValueError) as exc:
            return self.failure(exc)
        return deliver(report, context, model, "CarlEgid's model simulator (engine/biology/models.py)")
