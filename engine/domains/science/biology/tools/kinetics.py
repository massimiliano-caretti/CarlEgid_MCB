"""The BioKineticsTool tool."""

from __future__ import annotations


from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _BioTool, _numbers, deliver


# --------------------------------------------------------------------------- #
# Biochemistry
# --------------------------------------------------------------------------- #

class BioKineticsTool(_BioTool):
    name = "bio_enzyme_kinetics"
    description = specs.KINETICS_DESCRIPTION
    input_schema = specs.KINETICS_SCHEMA
    operation_key = "mode"
    operations = specs.KINETICS_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import kinetics

        try:
            if arguments.get("mode") == "inhibition":
                report = kinetics.inhibition(_numbers(arguments.get("substrate")), _numbers(arguments.get("inhibitor")),
                                             _numbers(arguments.get("rate")))
            else:
                report = kinetics.michaelis_menten(
                    _numbers(arguments.get("substrate")), _numbers(arguments.get("rate")),
                    arguments.get("enzyme_conc"), bool(arguments.get("hill")),
                    (str(arguments.get("substrate_unit") or ""), str(arguments.get("rate_unit") or "")))
        except BiologyError as exc:
            return self.failure(exc)
        return deliver(report, context, "enzyme_kinetics", "CarlEgid's least-squares fit (engine/biology/kinetics.py)")
