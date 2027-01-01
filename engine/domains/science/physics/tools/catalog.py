"""The lists of the tools (registration)."""

from __future__ import annotations




from engine.domains.science.physics.tools.analyze import PhysAnalyzeTool
from engine.domains.science.physics.tools.check import PhysCheckTool
from engine.domains.science.physics.tools.compute import PhysComputeTool
from engine.domains.science.physics.tools.extract import PhysExtractTool
from engine.domains.science.physics.tools.plot import PhysPlotTool


AGENT_TOOLS = (PhysComputeTool, PhysAnalyzeTool, PhysExtractTool, PhysPlotTool, PhysCheckTool)
