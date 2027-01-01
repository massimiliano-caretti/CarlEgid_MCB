"""The lists of the tools (registration)."""

from __future__ import annotations




from engine.domains.engineering.naval.tools.compute import NavalComputeTool
from engine.domains.engineering.naval.tools.files import NavalFilesTool
from engine.domains.engineering.naval.tools.plot import NavalPlotTool
from engine.domains.engineering.naval.tools.trial import NavalTrialTool


AGENT_TOOLS = (NavalComputeTool, NavalPlotTool, NavalFilesTool, NavalTrialTool)
