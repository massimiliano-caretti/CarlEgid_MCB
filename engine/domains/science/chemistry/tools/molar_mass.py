"""The ChemMolarMassTool tool."""

from __future__ import annotations



from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.chemistry import tool_specs
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.chemistry.tools.common import _result


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #

class ChemMolarMassTool(DomainTool):
    name = "chem_molar_mass"
    group = "science"
    read_only = True
    description = ("Molar mass (g/mol) and mass composition of chemical formulas, computed by CarlEgid's code from "
                   "the IUPAC conventional standard atomic weights (hydrates 'CuSO4·5H2O', groups 'Ca(OH)2', ions "
                   "'SO42-'); offline, writes nothing. Other chemistry: delegate to the Chemistry agent.")
    input_schema = tool_specs.MOLAR_MASS_SCHEMA
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.chemistry.formula import FormulaError, molar_mass

        formulas = arguments.get("formulas") or []
        if isinstance(formulas, str):
            formulas = [formulas]
        results = []
        for text in formulas[:50]:
            try:
                results.append(molar_mass(str(text)))
            except FormulaError as exc:
                results.append({"formula": text, "error": str(exc)})
        if not results:
            return ToolResult.failure("give at least one formula")
        return _result("molar mass", results)
