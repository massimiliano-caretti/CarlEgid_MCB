"""The BioGeneticsTool tool."""

from __future__ import annotations


from engine.domains.science.biology import BiologyError
from engine.domains.science.biology import tool_specs as specs
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.biology.tools.common import _BioTool, _numbers, deliver


# --------------------------------------------------------------------------- #
# Genetics, ecology, epidemiology
# --------------------------------------------------------------------------- #

class BioGeneticsTool(_BioTool):
    name = "bio_genetics"
    description = specs.GENETICS_DESCRIPTION
    input_schema = specs.GENETICS_SCHEMA
    operation_key = "mode"
    operations = specs.GENETICS_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.biology import genetics

        mode = str(arguments.get("mode") or "")
        a = arguments
        try:
            if mode == "cross":
                report = genetics.cross(str(a.get("parent1") or ""), str(a.get("parent2") or ""),
                                        str(a.get("dominance") or "complete").lower())
            elif mode == "chi_square":
                report = genetics.chi_square(_numbers(a.get("observed")), a.get("ratio") or "", a.get("labels"))
            elif mode == "hardy_weinberg":
                report = genetics.hardy_weinberg(int(a.get("AA") or 0), int(a.get("Aa") or 0), int(a.get("aa") or 0))
            elif mode == "map_distance":
                report = genetics.map_distance(a.get("recombination"), a.get("recombinants"), a.get("total"))
            elif mode == "drift":
                report = genetics.drift(int(a.get("population") or 0), float(a.get("p0", 0.5)),
                                        int(a.get("generations") or 0), int(a.get("replicates") or 10),
                                        int(a.get("seed") if a.get("seed") is not None else 1))
            elif mode == "selection":
                report = genetics.selection(float(a.get("p0", 0.5)), float(a.get("w_AA", 1)), float(a.get("w_Aa", 1)),
                                            float(a.get("w_aa", 1)), int(a.get("generations") or 0))
            else:
                return ToolResult.failure("mode must be cross, chi_square, hardy_weinberg, map_distance, drift or "
                                          "selection")
        except (BiologyError, TypeError, ValueError) as exc:
            return self.failure(exc)
        return deliver(report, context, f"genetics_{mode}", "CarlEgid's genetics calculator (engine/biology/genetics.py)")
