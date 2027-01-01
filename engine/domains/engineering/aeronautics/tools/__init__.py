"""
Tools of the Aeronautics domain agent (engine/domains/engineering/aeronautics/agent.py). Every number is COMPUTED by
engine/domains/engineering/aeronautics (numpy and the standard library, in CarlEgid's process) or by the free programs the user installed,
never by the model; inputs are quantities with units (engine.domains.engineering.mechanics.units, shared with the Mechanics agent) and
results carry an independent "check" and "warnings" (the result helpers of the Mechanics tools are reused).

  aero_compute  (read-only) atmosphere, airfoils, wings, design, performance, stability, propulsion, rotors,
                navigation, METAR / TAF, drone rules, wind-tunnel corrections
  aero_file     (read-only) the user's aeronautical files (airfoils, polars, flight logs, tracks, airspace...)
  aero_write    (writes NEW files in the chat's outputs folder) airfoil .dat, AVL .avl, missions, KML, CSV
  aero_plot     (writes NEW PNG charts) the charts of aero_compute's results, logs and tracks
  (operation catalogues and argument schemas: tool_specs.py)
  aero_run      (runs a program the user installed: XFOIL, AVL or JSBSim; sandboxed, network off, in a new folder
                of the outputs) and parses its results; says which program it used, or what to install
  aero_metar    (main loop, keyword-only, read-only) decode a METAR / TAF, or fetch the latest ones of ICAO stations
                from the public NOAA Aviation Weather Center (declared before contacting it)
"""

from __future__ import annotations

# Split by responsibility into: common, compute, file, plot, run, write, catalog, metar. Every name of the old
# module stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "typing": ("Any", "Callable"),
    "engine.core.platform": ("processes",),
    "engine.core.i18n": ("msg",),
    "engine.tools.framework.base": ("PATH_SCOPE_READ", "ToolContext", "ToolResult", "resolve_target", "truncate"),
    "engine.domains.engineering.aeronautics": ("tool_specs",),
    "engine.domains.framework.compute_catalogue": ("CATALOGUE",),
    "engine.domains.framework.domain_tool": ("DomainTool",),
    "engine.domains.framework.operation_specs": ("catalogue_answer", "function_catalogue"),
    "engine.storage": ("output_names",),
    "engine.domains.engineering.mechanics.main_tools": ("_call", "_clean", "_flags"),
    "engine.tools.framework.definition": ("ToolAnnotations",),
    "engine.formats.common.budget": ("check_size",),
    "engine.domains.engineering.aeronautics.tools.common": (
        "MAX_RESULT_CHARS", "RESULT_NOTE", "TEXT_LIMIT", "_agent", "_errors", "_outputs", "_read_text", "_result",
        "_settings", "_track_points",
    ),
    "engine.domains.engineering.aeronautics.tools.compute": (
        "AeroComputeTool", "COMPUTE_OPERATIONS", "_compute", "_operations",
    ),
    "engine.domains.engineering.aeronautics.tools.file": ("AeroFileTool", "_read_file"),
    "engine.domains.engineering.aeronautics.tools.plot": ("AeroPlotTool", "PLOT_KINDS", "_need", "_plot"),
    "engine.domains.engineering.aeronautics.tools.run": (
        "AeroRunTool", "PROGRAMS", "_program", "_run_program", "_prefix", "_run",
    ),
    "engine.domains.engineering.aeronautics.tools.write": ("AeroWriteTool", "WRITE_KINDS", "_new_file", "_write"),
    "engine.domains.engineering.aeronautics.tools.catalog": ("AGENT_TOOLS",),
    "engine.domains.engineering.aeronautics.tools.metar": ("AeroMetarTool",),
}, modules=("asyncio", "csv", "io", "json", "re", "subprocess", "numpy as np"))
