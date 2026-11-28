"""The ElecDatasheetTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import _ElecTool, _json, _path


class ElecDatasheetTool(_ElecTool):
    name = "elx_datasheet"
    group = "documents"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = (
        "Read a component datasheet PDF (text PDFs; scanned pages need analyze_image): the Absolute Maximum Ratings, "
        "Recommended Operating Conditions, Electrical Characteristics and pin description sections with their page, "
        "and the absolute maximum limits parsed from their text by CarlEgid's code (pattern matching: verify them "
        "against the PDF). With circuit (your circuit's values in SI units) it marks each value as ok, within 10 % "
        "of the limit, or EXCEEDS the absolute maximum, and says when no limit was found. Returns JSON; offline, "
        "writes nothing. For a whole schematic use elx_review.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The datasheet PDF"},
        "circuit": {"type": "object", "description": "Values of your circuit to check against the limits",
                    "properties": {
                        "supply_voltage": {"type": "number", "description": "Supply voltage (V); also resolves "
                                                                            "limits given as VCC + x V"},
                        "pin_voltage": {"type": "number", "description": "Voltage on a pin (V)"},
                        "pin_current": {"type": "number", "description": "Current per pin (A)"},
                        "total_current": {"type": "number", "description": "Total supply / ground current (A)"},
                        "power": {"type": "number", "description": "Power dissipation (W)"},
                        "junction_temperature": {"type": "number", "description": "Junction temperature (degC)"},
                        "operating_temperature": {"type": "number", "description": "Ambient temperature (degC)"}}}},
        "required": ["path"]}
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import datasheet

        result = datasheet.read(_path(arguments, context))
        if arguments.get("circuit"):
            result["check"] = datasheet.check(result.get("limits", []), dict(arguments["circuit"]))
        return ToolResult(_json(result))
