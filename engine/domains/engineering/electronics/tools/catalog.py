"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.engineering.electronics.tools.bench import ElecBenchTool
from engine.domains.engineering.electronics.tools.board import ElecBoardTool
from engine.domains.engineering.electronics.tools.build import ElecBuildTool
from engine.domains.engineering.electronics.tools.compute import ElecComputeTool
from engine.domains.engineering.electronics.tools.datasheet import ElecDatasheetTool
from engine.domains.engineering.electronics.tools.inspect import ElecInspectTool
from engine.domains.engineering.electronics.tools.instrument import ElecInstrumentTool
from engine.domains.engineering.electronics.tools.packages import ElecPackagesTool
from engine.domains.engineering.electronics.tools.pcb import ElecPcbTool
from engine.domains.engineering.electronics.tools.review import ElecReviewTool
from engine.domains.engineering.electronics.tools.serial import ElecSerialTool
from engine.domains.engineering.electronics.tools.spice import ElecSpiceTool
from engine.domains.engineering.electronics.tools.upload import ElecUploadTool


AGENT_TOOLS = (ElecComputeTool, ElecBoardTool, ElecBuildTool, ElecPackagesTool, ElecUploadTool, ElecSerialTool,
               ElecSpiceTool, ElecReviewTool, ElecDatasheetTool, ElecPcbTool, ElecInspectTool, ElecInstrumentTool,
               ElecBenchTool)
