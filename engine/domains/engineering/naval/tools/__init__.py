"""
Tools of the "Naval Architecture" domain agent (engine/domains/engineering/naval/agent.py). Every number is COMPUTED by
engine/domains/engineering/naval (numpy and the standard library, in CarlEgid's own process), never by the model: inputs are quantities
with units (engine/domains/engineering/mechanics/units.py: a wrong unit is refused, a bare number is SI and the tool says so), results
carry an independent "check" where one exists and "warnings" when a method is used outside its range or a vessel
fails a criterion.

  naval_compute   (read-only) hulls, hydrostatics, stability (IMO criteria), resistance and power, sailing, structure,
                  seakeeping, practice sums, plate development; reads an offsets CSV given as `path`. Operation
                  catalogues of the three operation tools: tool_specs.py
  naval_plot      (writes PNG charts in the chat's outputs folder) hydrostatic curves, Bonjean curves, GZ curve,
                  resistance and power curves, wave spectrum, lines plan views, any x-y series
  naval_files     (writes files in the outputs folder) lines plan DXF + offsets CSV; developed and nested plates
                  as DXF (create_dxf machinery, checked closed outlines) + true-scale SVG for the CNC
  naval_trial     (read-only) sea trial analysis of an NMEA 0183 log or a GPX track: runs, reciprocal pairs
  naval_hull_speed (main loop, keyword-only, read-only) hull speed and Froude number without delegating
"""

from __future__ import annotations

# Split by responsibility into: common, compute, files, plot, trial, catalog, hull_speed. Every name of the old
# module stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "typing": ("Any", "Callable"),
    "engine.core.i18n": ("msg",),
    "engine.tools.framework.base": ("ToolContext", "ToolResult", "truncate"),
    "engine.domains.engineering.naval": ("tool_specs",),
    "engine.domains.framework.compute_catalogue": ("CATALOGUE",),
    "engine.domains.framework.domain_tool": ("DomainTool",),
    "engine.domains.framework.operation_specs": ("catalogue_answer",),
    "engine.formats.common.budget": ("check_size",),
    "engine.tools.framework.definition": ("ToolAnnotations",),
    "engine.domains.engineering.naval.tools.common": (
        "HULL_OPERATIONS", "MAX_FILE_BYTES", "MAX_RESULT_CHARS", "NMEA_SUFFIXES", "RESULT_NOTE", "_angles", "_call",
        "_drafts", "_errors", "_failing_criteria", "_hull", "_input_path", "_loaded_hull", "_plain_operations", "_q",
        "_read_text", "_result", "_rho", "compute", "op_bonjean", "op_curves", "op_damage", "op_equilibrium", "op_gz",
        "op_hull", "op_hydrostatics", "op_lines", "op_loading",
    ),
    "engine.domains.engineering.naval.tools.compute": ("COMPUTE_OPERATIONS", "NavalComputeTool"),
    "engine.domains.engineering.naval.tools.files": ("NavalFilesTool", "_lines_entities"),
    "engine.domains.engineering.naval.tools.plot": ("NavalPlotTool", "PLOT_OPERATIONS", "_charts"),
    "engine.domains.engineering.naval.tools.trial": ("N2K_SUFFIXES", "NavalTrialTool", "_agent"),
    "engine.domains.engineering.naval.tools.catalog": ("AGENT_TOOLS",),
    "engine.domains.engineering.naval.tools.hull_speed": ("NavalHullSpeedTool",),
}, modules=("asyncio", "inspect", "json", "numpy as np"))
