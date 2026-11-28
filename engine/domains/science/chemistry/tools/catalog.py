"""The lists of the tools (registration)."""

from __future__ import annotations




from engine.domains.science.chemistry.tools.analyze import ChemAnalyzeTool
from engine.domains.science.chemistry.tools.compute import ChemComputeTool
from engine.domains.science.chemistry.tools.molecule import ChemMoleculeTool
from engine.domains.science.chemistry.tools.plot import ChemPlotTool
from engine.domains.science.chemistry.tools.pub_chem import ChemPubChemTool
from engine.domains.science.chemistry.tools.structure_file import ChemStructureFileTool


AGENT_TOOLS = (ChemComputeTool, ChemAnalyzeTool, ChemPlotTool, ChemMoleculeTool, ChemStructureFileTool,
               ChemPubChemTool)
