"""The lists of the tools (registration)."""

from __future__ import annotations




from engine.domains.engineering.astronautics.tools.compute import SpaceComputeTool
from engine.domains.engineering.astronautics.tools.gmat import SpaceGmatTool
from engine.domains.engineering.astronautics.tools.online import SpaceOnlineTool
from engine.domains.engineering.astronautics.tools.plot import SpacePlotTool
from engine.domains.engineering.astronautics.tools.read import SpaceReadTool
from engine.domains.engineering.astronautics.tools.write import SpaceWriteTool


AGENT_TOOLS = (SpaceComputeTool, SpacePlotTool, SpaceReadTool, SpaceWriteTool, SpaceOnlineTool, SpaceGmatTool)
