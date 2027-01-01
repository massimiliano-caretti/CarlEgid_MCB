"""
The Electrical & Energy agent's main-loop tool (electrical.md `main_tools`, I217 M2 g): energy_band, and the errors
every electrical tool reports as "not computed" (engine/domains/engineering/electrical/tools.py imports them from
here). Kept apart so that creating the main-loop tool at startup imports this module only, not the agent's compute
catalogue, file readers and charts; the tariff calendar is imported when a band is computed.
"""

from __future__ import annotations

import json

import numpy as np

from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations


def _errors() -> tuple[type[Exception], ...]:
    from engine.domains.engineering.electrical import ElectricalError
    from engine.domains.engineering.mechanics.units import UnitError

    return (ElectricalError, UnitError, ValueError, KeyError, IndexError, TypeError, ZeroDivisionError,
            OverflowError, np.linalg.LinAlgError)


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

class EnergyBandTool(DomainTool):
    name = "energy_band"
    group = "science"
    read_only = True
    description = ("Italian electricity time-of-use band (F1 / F2 / F3, ARERA, national holidays included) of now or "
                   "of a local date-time, with the rule, computed by CarlEgid's code. Offline.")
    input_schema = {"type": "object", "properties": {
        "when": {"type": "string", "description": "ISO local date-time, e.g. 2026-12-26T10:00, or 'now'",
                 "default": "now"}}}
    annotations = ToolAnnotations(open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electrical.home import tariff_band

        try:
            data = tariff_band(arguments.get("when"))
        except _errors() as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return ToolResult(f"Tariff band — computed by CarlEgid: {json.dumps(data, ensure_ascii=False)}")
