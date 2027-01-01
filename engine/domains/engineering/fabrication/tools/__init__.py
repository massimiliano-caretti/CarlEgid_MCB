"""
Tools of the "fabrication" domain agent (engine/domains/engineering/fabrication/agent.py): 3D printing (filament and
resin) and CNC machining. Every time, cost, feed, speed, calibration value and toolpath is computed by
engine/domains/engineering/fabrication (or by a free program the user installed: a slicer, UVtools, trimesh), never by the model.

  fab_compute          material data, feeds and speeds, laser settings, print / job cost, calibration formulas,
                       fits for printed parts, split plans (read only; also a keyword-only main-loop tool)
  fab_gcode            G-code analysis: time (firmware planner), filament, cost, layers, bounds, safety checks
                       of CNC / laser files, with a toolpath picture; .ufp packages; resin files through UVtools
  fab_gcode_edit       calibration towers: a NEW G-code with a command inserted at each height band
  fab_model            print checks of a mesh, best orientation (a turned STL written), repair and split
                       (trimesh, optional)
  fab_slice            slicing with the slicer's command line (PrusaSlicer / OrcaSlicer / CuraEngine), profile and
                       per-part overrides, then the analysis of the G-code
  fab_cam              2.5D CAM from DXF / SVG: profile, pocket, drill, engrave, laser; post-processor of the user's
                       controller; checked before it is saved; a toolpath picture
  fab_config           Klipper printer.cfg, Marlin Configuration.h (thermal protection checked), slicer profiles,
                       LinuxCNC tool tables (read only)
  fab_workshop         the user's machines, filament / resin inventory, maintenance calendar, CNC tool library
                       (CarlEgid's data, per user)
  fab_machine          a printer's status and a camera snapshot over the local network (read only)
  fab_machine_control  start / pause / resume / cancel / print a file: ALWAYS confirmed by the user, call by call
                       (full access and "always allow" do not apply), only in a turn where the user is present

Reads never change the source; writes go to the chat's outputs folder with names that replace nothing; programs
run in the task sandbox with the network off.
"""

from __future__ import annotations

# Split by responsibility into: common, cam, compute, config, gcode, gcode_edit, machine, machine_control, model,
# slice, workshop, catalog. Every name of the old module stays importable from here: its imports, then its
# definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "engine.core.i18n": ("msg",),
    "engine.tools.framework.base": ("Tool", "ToolContext", "ToolResult", "truncate"),
    "engine.domains.engineering.fabrication.tools.common": (
        "MAX_RESULT_CHARS", "_FabTool", "_agent", "_gcode_machine", "_json", "_machine", "_output", "_outputs",
        "_path", "_picture", "_require", "_session", "_workshop", "_workshop_path", "fabrication_settings",
        "_sandboxed",
    ),
    "engine.domains.engineering.fabrication.tools.cam": ("FabCamTool",),
    "engine.domains.engineering.fabrication.tools.compute": ("COMPUTE_ACTIONS", "FITS", "FabComputeTool"),
    "engine.domains.engineering.fabrication.tools.config": ("FabConfigTool",),
    "engine.domains.engineering.fabrication.tools.gcode": (
        "FabGcodeTool", "GCODE_SUFFIXES", "RESIN_SUFFIXES", "_is_ufp_like", "_ufp_gcode",
    ),
    "engine.domains.engineering.fabrication.tools.gcode_edit": ("FabGcodeEditTool", "TOWER_TEMPLATES"),
    "engine.domains.engineering.fabrication.tools.machine": ("FabMachineTool",),
    "engine.domains.engineering.fabrication.tools.machine_control": ("FabMachineControlTool", "print_preflight"),
    "engine.domains.engineering.fabrication.tools.model": ("FabModelTool", "MESH_FOR_PRINT"),
    "engine.domains.engineering.fabrication.tools.slice": ("CURA_OVERRIDES", "FabSliceTool", "PRUSA_OVERRIDES"),
    "engine.domains.engineering.fabrication.tools.workshop": ("FabWorkshopTool", "WORKSHOP_ACTIONS"),
    "engine.domains.engineering.fabrication.tools.catalog": ("AGENT_TOOLS",),
}, modules=("asyncio", "json", "zipfile"))
