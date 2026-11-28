"""The BioGrowthTool tool."""

from __future__ import annotations


from engine.domains.science.biology import BiologyError, biology_settings
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _BioTool, _numbers, deliver
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Microbiology
# --------------------------------------------------------------------------- #

class BioGrowthTool(_BioTool):
    name = "bio_growth"
    description = specs.GROWTH_DESCRIPTION
    input_schema = specs.GROWTH_SCHEMA
    operation_key = "mode"
    operations = specs.GROWTH_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import growth

        mode = str(arguments.get("mode") or "curve")
        unit = str(arguments.get("time_unit") or "h")
        try:
            if mode == "generation":
                report = growth.generation(float(arguments.get("n0") or 0), float(arguments.get("n") or 0),
                                           float(arguments.get("elapsed") or 0), unit)
            elif mode == "cfu":
                services: SettingsView = context.services
                low, high = (list(biology_settings(services.settings).colony_range) + [30, 300])[:2]
                report = growth.cfu(list(arguments.get("plates") or []), int(low), int(high),
                                    str(arguments.get("unit") or "mL"))
            else:
                report = growth.growth_curve(_numbers(arguments.get("times")), _numbers(arguments.get("values")),
                                             float(arguments.get("blank") or 0), int(arguments.get("window") or 0),
                                             unit)
        except (BiologyError, TypeError, ValueError) as exc:
            return self.failure(exc)
        return deliver(report, context, "growth_curve", "CarlEgid's growth calculator (engine/biology/growth.py)")
