"""
Tools of the Astronautics domain agent (agent.py). Numbers are computed by this package (numpy, in-process, offline),
never by the model; results carry a "check" where one exists and "warnings" for absurd or unsafe values.
  space_compute (read-only) orbits, transfers, rockets, spacecraft design; space_plot (PNG charts); space_read /
  space_write (files of the field); space_online (CelesTrak, Launch Library 2: network); space_gmat (runs GMAT).
  Operation catalogues: tool_specs.py.
"""

from __future__ import annotations

# Split by responsibility into: common, compute, gmat, online, plot, read, write, catalog. Every name of the old
# module stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "typing": ("Any", "Callable"),
    "engine.core.i18n": ("msg",),
    "engine.tools.framework.base": ("ToolContext", "ToolResult", "truncate"),
    "engine.domains.engineering.astronautics": ("tool_specs",),
    "engine.domains.framework.compute_catalogue": ("CATALOGUE",),
    "engine.domains.framework.domain_tool": ("DomainTool",),
    "engine.domains.framework.operation_specs": ("catalogue_answer", "function_catalogue"),
    "engine.storage": ("output_names",),
    "engine.tools.framework.definition": ("ToolAnnotations",),
    "engine.domains.engineering.mechanics.main_tools": ("_call", "_clean", "_flags"),
    "engine.domains.engineering.astronautics.tools.common": (
        "MAX_RESULT_CHARS", "RESULT_NOTE", "_errors", "_result", "_settings",
    ),
    "engine.domains.engineering.astronautics.tools.compute": (
        "COMPUTE_OPERATIONS", "SpaceComputeTool", "_atmosphere", "_compute", "_operations",
    ),
    "engine.domains.engineering.astronautics.tools.gmat": ("SpaceGmatTool", "_agent"),
    "engine.domains.engineering.astronautics.tools.online": ("SpaceOnlineTool", "_service", "fetch"),
    "engine.domains.engineering.astronautics.tools.plot": ("PLOT_OPERATIONS", "SpacePlotTool", "_charts"),
    "engine.domains.engineering.astronautics.tools.read": ("READ_KINDS", "SpaceReadTool"),
    "engine.domains.engineering.astronautics.tools.write": ("SUFFIXES", "SpaceWriteTool", "WRITE_FORMATS", "_write"),
    "engine.domains.engineering.astronautics.tools.catalog": ("AGENT_TOOLS",),
}, modules=("asyncio", "json", "numpy as np"))
