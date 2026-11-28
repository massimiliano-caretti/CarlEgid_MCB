"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.engineering.fabrication.tools.cam import FabCamTool
from engine.domains.engineering.fabrication.tools.compute import FabComputeTool
from engine.domains.engineering.fabrication.tools.config import FabConfigTool
from engine.domains.engineering.fabrication.tools.gcode import FabGcodeTool
from engine.domains.engineering.fabrication.tools.gcode_edit import FabGcodeEditTool
from engine.domains.engineering.fabrication.tools.machine import FabMachineTool
from engine.domains.engineering.fabrication.tools.machine_control import FabMachineControlTool
from engine.domains.engineering.fabrication.tools.model import FabModelTool
from engine.domains.engineering.fabrication.tools.slice import FabSliceTool
from engine.domains.engineering.fabrication.tools.workshop import FabWorkshopTool


AGENT_TOOLS = (FabComputeTool, FabGcodeTool, FabGcodeEditTool, FabModelTool, FabSliceTool, FabCamTool, FabConfigTool,
               FabWorkshopTool, FabMachineTool, FabMachineControlTool)
