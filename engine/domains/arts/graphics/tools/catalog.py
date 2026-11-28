"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.arts.graphics.tools.common import _writing_tools
from engine.domains.arts.graphics.tools.animate import GraphicsAnimateTool
from engine.domains.arts.graphics.tools.background import GraphicsBackgroundTool
from engine.domains.arts.graphics.tools.batch import GraphicsBatchTool
from engine.domains.arts.graphics.tools.brand_kit import GraphicsBrandKitTool
from engine.domains.arts.graphics.tools.check import GraphicsCheckTool
from engine.domains.arts.graphics.tools.colour import GraphicsColourTool
from engine.domains.arts.graphics.tools.cutfile import GraphicsCutfileTool
from engine.domains.arts.graphics.tools.export import GraphicsExportTool
from engine.domains.arts.graphics.tools.icons import GraphicsIconsTool
from engine.domains.arts.graphics.tools.mockup import GraphicsMockupTool
from engine.domains.arts.graphics.tools.print import GraphicsPrintTool
from engine.domains.arts.graphics.tools.qr import GraphicsQrTool
from engine.domains.arts.graphics.tools.resize import GraphicsResizeTool
from engine.domains.arts.graphics.tools.simulate import GraphicsSimulateTool
from engine.domains.arts.graphics.tools.sizes import GraphicsSizesTool
from engine.domains.arts.graphics.tools.vector import GraphicsVectorTool


AGENT_TOOLS = (GraphicsColourTool, GraphicsSizesTool, GraphicsCheckTool, GraphicsResizeTool, GraphicsBatchTool,
               GraphicsIconsTool, GraphicsPrintTool, GraphicsCutfileTool, GraphicsVectorTool, GraphicsMockupTool,
               GraphicsQrTool, GraphicsAnimateTool, GraphicsBackgroundTool, GraphicsSimulateTool,
               GraphicsBrandKitTool, GraphicsExportTool, *_writing_tools())
