"""The BioQuickTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.science.bioinformatics import tool_specs as specs

from engine.domains.science.bioinformatics.tools.common import OFFLINE, _BioTool
from engine.domains.science.bioinformatics.tools.sequence import BioSequenceTool


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

class BioQuickTool(_BioTool):
    """Main-loop tool (keyword-only): the simple sequence questions stay available without delegating."""
    name = "bio_quick"
    read_only = True
    path_scope = None
    OPERATIONS = specs.QUICK_OPERATIONS
    description = ("Quick answers on a short sequence, computed by CarlEgid's code (offline): reverse_complement, "
                   "translate (standard code, frame 1), gc, tm (nearest neighbour, 50 mM Na+, 25 nM primer), "
                   "protein_properties (mass, pI, extinction coefficient, GRAVY). Files, other codes and options: "
                   "delegate to the Bioinformatics agent.")
    input_schema = specs.QUICK_SCHEMA
    annotations = OFFLINE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "")
        if operation not in self.OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(self.OPERATIONS)}")
        return await BioSequenceTool().run({"operation": operation, "sequence": arguments.get("sequence")}, context)
