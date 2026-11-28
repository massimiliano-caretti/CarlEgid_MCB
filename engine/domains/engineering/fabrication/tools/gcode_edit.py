"""The FabGcodeEditTool tool."""

from __future__ import annotations


from engine.domains.framework.operation_specs import obj
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.engineering.fabrication.tools.common import _FabTool, _json, _output, _path


# --------------------------------------------------------------------------- #
# fab_gcode_edit
# --------------------------------------------------------------------------- #

TOWER_TEMPLATES = {"temperature": "M104 S{value}", "pressure_advance_klipper": "SET_PRESSURE_ADVANCE ADVANCE={value}",
                   "pressure_advance_marlin": "M900 K{value}", "retraction_firmware": "M207 S{value}",
                   "fan": "M106 S{value}", "flow": "M221 S{value}", "speed": "M220 S{value}"}


class FabGcodeEditTool(_FabTool):
    name = "fab_gcode_edit"
    group = "documents"
    path_scope = "file_read"
    description = ("Calibration tower from a sliced G-code: writes a NEW G-code to the chat's outputs where a "
                   "command is inserted at the first layer change at or above each band's height: temperature "
                   "(M104), pressure advance (Klipper SET_PRESSURE_ADVANCE / Marlin M900), firmware retraction "
                   "(M207), fan (M106), flow (M221), speed (M220), or a custom template with {value}. Band values: "
                   "start + step x band index (1-100 bands); temperature bands above 300 C are refused. The source "
                   "file is not changed. The band plan without a file, and the value at the best height after "
                   "printing: fab_compute action=tower / tower_value.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The sliced G-code (workspace-relative or absolute path)"},
        "tower": {"type": "string", "enum": [*TOWER_TEMPLATES, "custom"],
                  "description": "The command inserted per band ('custom': give template)"},
        "template": {"type": "string", "description": "tower=custom: the command with {value}, e.g. 'M104 S{value}'"},
        "start": {"type": "number", "description": "Value of the first band (e.g. 230 for 230 C)"},
        "step": {"type": "number", "description": "Value change per band (negative to go down)"},
        "count": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Number of bands (1-100)"},
        "band_height_mm": {"type": "number", "exclusiveMinimum": 0, "description": "Height of each band, mm"},
        "first_z_mm": {"type": "number", "default": 0.0, "description": "Height where the first band starts, mm"}},
        "required": ["path", "tower", "start", "step", "count", "band_height_mm"]}
    operation_key = "tower"
    operations = {**{name: OperationSpec(f"Inserts '{template}' per band", obj())
                     for name, template in TOWER_TEMPLATES.items()},
                  "custom": OperationSpec("Inserts the given template per band", obj({}, ("template",)))}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import FabricationError, gcode

        path = _path(arguments, context)
        tower = str(arguments.get("tower") or "")
        template = str(arguments.get("template") or "") if tower == "custom" else TOWER_TEMPLATES.get(tower, "")
        if not template:
            raise FabricationError(f"tower must be one of {', '.join(TOWER_TEMPLATES)} or custom with a template")
        values = gcode.band_values(float(arguments["start"]), float(arguments["step"]), int(arguments["count"]))
        if tower == "temperature" and max(values) > gcode.HOTEND_LIMIT_C:
            raise FabricationError(f"a band above {gcode.HOTEND_LIMIT_C} C: check the hotend rating first")
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        new_lines, placed = gcode.insert_bands(lines, float(arguments.get("first_z_mm") or 0.0),
                                               float(arguments["band_height_mm"]), values, template)
        target = _output(context, f"{path.stem}_{tower}_tower", path.suffix or ".gcode")
        target.write_text("".join(new_lines), encoding="utf-8")
        return ToolResult(_json({"written": str(target), "bands": placed, "template": template,
                                 "next": "print it, then read the best band's height and compute the value with "
                                         "fab_compute action=tower_value"}), files=[target])
