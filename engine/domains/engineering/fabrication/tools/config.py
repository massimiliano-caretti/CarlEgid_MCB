"""The FabConfigTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.fabrication.tools.common import _FabTool, _json, _path


# --------------------------------------------------------------------------- #
# fab_config
# --------------------------------------------------------------------------- #

class FabConfigTool(_FabTool):
    name = "fab_config"
    group = "files"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = ("Read and check a machine or slicer configuration file and summarise it: Klipper printer.cfg "
                   "(kinematics, steppers, extruder, heaters, input shaper, probe, macros), Marlin Configuration.h / "
                   "Configuration_adv.h (disabled THERMAL_PROTECTION_* reported as a critical problem), slicer "
                   "profiles (PrusaSlicer / SuperSlicer .ini, Cura .inst.cfg / .curaprofile, OrcaSlicer / Bambu "
                   "Studio .json: the usual keys under common names), LinuxCNC tool tables (.tbl). The format is "
                   "chosen from the file name and content. Read only: the file is not edited and nothing is written. "
                   "To keep the user's machines and tool library use fab_workshop.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The configuration file (workspace-relative or absolute path)"}},
        "required": ["path"]}
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import configs

        return ToolResult(_json(configs.summary(_path(arguments, context))))
