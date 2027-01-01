"""The NavalHullSpeedTool tool."""

from __future__ import annotations

import asyncio


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.naval.tools.common import _errors, _result, compute


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

class NavalHullSpeedTool(DomainTool):
    name = "naval_hull_speed"
    group = "science"
    read_only = True
    description = ("Displacement 'hull speed' rule of thumb (speed-length ratio 1.34 x sqrt(LWL in ft)) of a "
                   "waterline length, and the Froude number and speed-length ratio of a speed, computed by "
                   "CarlEgid's code. Quick answer without delegating; full resistance and power: the naval agent.")
    input_schema = {"type": "object", "properties": {
        "lwl": {"type": ["string", "number"], "description": "Waterline length with unit ('8.5 m', '28 ft'); a "
                                                            "bare number is metres"},
        "speed": {"type": ["string", "number"], "description": "Speed with unit ('7 kn'); a bare number is m/s"}},
        "required": ["lwl"]}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            data, inputs = await asyncio.to_thread(compute, "hull_speed", {
                "lwl": arguments.get("lwl"), "speed": arguments.get("speed") or None})
        except _errors() as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result("hull speed", data, inputs)
