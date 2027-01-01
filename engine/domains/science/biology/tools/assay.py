"""The BioAssayTool tool."""

from __future__ import annotations


from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _BioTool, _numbers, deliver


class BioAssayTool(_BioTool):
    name = "bio_assay"
    description = specs.ASSAY_DESCRIPTION
    input_schema = specs.ASSAY_SCHEMA
    operation_key = "mode"
    operations = specs.ASSAY_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import assays

        try:
            if arguments.get("mode") == "densitometry":
                report = assays.densitometry(list(arguments.get("lanes") or []), str(arguments.get("control") or ""))
            else:
                report = assays.standard_curve(
                    _numbers(arguments.get("concentrations")), _numbers(arguments.get("signals")),
                    _numbers(arguments.get("unknowns")), str(arguments.get("model") or "linear").lower(),
                    float(arguments.get("dilution") or 1), float(arguments.get("blank") or 0),
                    str(arguments.get("unit") or ""))
        except (BiologyError, TypeError, ValueError) as exc:
            return self.failure(exc)
        return deliver(report, context, "standard_curve", "CarlEgid's assay calculator (engine/biology/assays.py)")
