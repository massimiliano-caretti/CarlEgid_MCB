"""The BioBufferTool tool."""

from __future__ import annotations


from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _BioTool, deliver


class BioBufferTool(_BioTool):
    name = "bio_buffer"
    description = specs.BUFFER_DESCRIPTION
    input_schema = specs.BUFFER_SCHEMA
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import buffers

        try:
            report = buffers.recipe(arguments.get("buffer"), arguments.get("ph"), arguments.get("concentration_mm"),
                                    arguments.get("volume_ml"), arguments.get("temperature_c", 25.0) or 25.0,
                                    arguments.get("pka"), arguments.get("molar_mass"))
        except (BiologyError, TypeError, ValueError) as exc:
            return self.failure(exc)
        return deliver(report, context, "buffer", "CarlEgid's buffer calculator (engine/biology/buffers.py)")
