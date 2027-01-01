"""The BioLabTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.science.bioinformatics import tool_specs as specs

from engine.domains.science.bioinformatics.tools.common import OFFLINE, _BioTool, _answer, _args


# --------------------------------------------------------------------------- #
# Bench and statistics
# --------------------------------------------------------------------------- #

class BioLabTool(_BioTool):
    name = "bio_lab"
    read_only = True
    path_scope = None
    OPERATIONS = specs.LAB_OPERATIONS
    description = (
        "Bench calculations computed by CarlEgid's code (offline, writes nothing; quantities as numbers or text with "
        "units like '10 mM', '50 ng/µL', '2 µL'): dilution {c1, v1, c2, v2: three of them, mw}; serial_dilution "
        "{start, factor, steps, final_volume}; solution {volume, concentration | mass, mw, purity_percent}; "
        "nucleic_acid {length, kind dsDNA|ssDNA|RNA, mass | moles} (NEB formulas); ligation {vector_bp, insert_bp, "
        "vector_mass, ratio}; buffer {total_volume, components: [{name, final, stock | mw}]}; ddct {rows: [{sample, "
        "gene, ct}], reference_gene, control_sample, efficiencies} (Livak, or Pfaffl with efficiencies); "
        "plate_layout {samples, replicates, plate, controls, by row|column, randomise, seed, skip_edges}. args = "
        "the operation's keyword arguments, no others. Growth curves: the Biology agent; the layout as a CSV file: "
        "bio_export plate_layout."
    )
    input_schema = specs.args_schema(OPERATIONS, "bio_lab")
    operations = specs.LAB_SPECS
    annotations = OFFLINE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation == "growth_curve":
            return ToolResult.failure("growth curves belong to the Biology agent (its bio_growth tool): say so in "
                                      "the report")
        if operation not in self.OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(self.OPERATIONS)}")

        async def work():
            from engine.domains.science.bioinformatics import bench
            result = getattr(bench, operation)(**_args(arguments))
            return _answer(f"bio_lab {operation}", result, context)

        return await self.guarded(context, work)
