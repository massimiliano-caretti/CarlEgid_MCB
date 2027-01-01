"""The lists of the tools (registration)."""

from __future__ import annotations




from engine.domains.engineering.aeronautics.tools.compute import AeroComputeTool
from engine.domains.engineering.aeronautics.tools.file import AeroFileTool
from engine.domains.engineering.aeronautics.tools.plot import AeroPlotTool
from engine.domains.engineering.aeronautics.tools.run import AeroRunTool
from engine.domains.engineering.aeronautics.tools.write import AeroWriteTool


AGENT_TOOLS = (AeroComputeTool, AeroFileTool, AeroWriteTool, AeroPlotTool, AeroRunTool)
