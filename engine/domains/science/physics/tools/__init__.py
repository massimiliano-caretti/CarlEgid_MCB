"""
Tools of the Physics domain agent (engine/domains/science/physics/agent.py). Every number is COMPUTED by engine/domains/science/physics
(numpy and the standard library in CarlEgid's process, or the free libraries of the agent's Python through the
sandboxed helper), never by the model; results carry their units, the CODATA source of the constants and, where a
second independent route exists, a "check" that must agree.

  phys_compute   (read-only) constants, units and dimensional analysis, relativity and particles, nuclear decays,
                 photons, optics, quantum mechanics, thermodynamics, electromagnetism, waves and acoustics, plasma,
                 biophysics, condensed matter, fluids, orbits, magnitudes, cosmology; numerical models (Schroedinger
                 1D, Ising, ray matrices, qubits, tight binding, diffraction); data analysis on given numbers (fits
                 with error bars, compatibility, weighted mean, outliers, propagation, rounding, experiment design)
  phys_analyze   (read-only) the user's files: fits of table columns, WAV recordings, photographed fringes, plot
                 digitizing, Tracker projects, FITS headers / data, the arrays of HDF5 / NeXus / netCDF / MATLAB /
                 Igor / Touchstone / ROOT files (helper)
  phys_extract   (writes NEW CSV files in the chat's outputs folder) video motion tracking (OpenCV), datasets of a
                 data file as a table
  phys_plot      (writes a NEW PNG in the outputs folder) data with error bars + fit + residuals, theory vs data,
                 functions, wavefunctions, diffraction patterns, FITS previews
  phys_check     (read-only) the independent check with the reference libraries of the agent's Python: pint
                 conversions, scipy.constants CODATA values, astropy cosmology
  phys_constant  (main loop, keyword-only) a CODATA constant without delegating
"""

from __future__ import annotations

# Split by responsibility into: common, analyze, check, compute, extract, plot, catalog, constant. Every name of the
# old module stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "typing": ("Any", "Callable"),
    "engine.core.i18n": ("msg",),
    "engine.tools.framework.base": ("ToolContext", "ToolResult"),
    "engine.domains.framework.domain_tool": ("DomainTool", "to_json"),
    "engine.domains.science.chemistry.tools": ("_call", "_existing", "_nested_paths", "_plain"),
    "engine.domains.science.physics": ("tool_specs",),
    "engine.tools.framework.definition": ("ToolAnnotations",),
    "engine.domains.framework.compute_catalogue": ("CATALOGUE", "ComputeCatalogue"),
    "engine.domains.science.physics.tools.common": (
        "ERRORS", "HELPER_DEPENDENCIES", "HELPER_FORMATS", "MAX_RESULT_CHARS", "RESULT_NOTE", "_agent",
        "_format_dependencies", "_helper_failure", "_is_helper_format", "_json", "_require", "_result", "_table_data",
    ),
    "engine.domains.science.physics.tools.analyze": (
        "ANALYZE_OPERATIONS", "PhysAnalyzeTool", "_analyze", "_columns_fit",
    ),
    "engine.domains.science.physics.tools.check": ("PhysCheckTool",),
    "engine.domains.science.physics.tools.compute": (
        "CATALOGUE_OF", "COMMON_OPERATIONS", "COMPUTE_OPERATIONS", "HINTS", "PhysComputeTool", "_operations",
    ),
    "engine.domains.science.physics.tools.extract": ("PhysExtractTool",),
    "engine.domains.science.physics.tools.plot": ("PLOT_OPERATIONS", "PhysPlotTool", "_grid", "_plot"),
    "engine.domains.science.physics.tools.catalog": ("AGENT_TOOLS",),
    "engine.domains.science.physics.tools.constant": ("PhysConstantTool",),
}, modules=("asyncio", "math", "numpy as np"))
