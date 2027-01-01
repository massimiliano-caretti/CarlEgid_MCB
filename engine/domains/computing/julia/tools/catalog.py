"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.computing.julia.tools.check import JuliaCheckTool
from engine.domains.computing.julia.tools.perf import JuliaPerfTool
from engine.domains.computing.julia.tools.pkg import JuliaPkgTool
from engine.domains.computing.julia.tools.reference import JuliaReferenceTool
from engine.domains.computing.julia.tools.search import JuliaSearchTool
from engine.domains.computing.julia.tools.session import JuliaSessionTool


PACK_TOOLS = (JuliaSessionTool, JuliaPkgTool, JuliaCheckTool, JuliaPerfTool)
AGENT_TOOLS = (JuliaSearchTool, JuliaReferenceTool)
