"""The ElecReviewTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import _ElecTool, _json, _path


# --------------------------------------------------------------------------- #
# elx_review, elx_datasheet
# --------------------------------------------------------------------------- #

class ElecReviewTool(_ElecTool):
    name = "elx_review"
    group = "documents"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    description = (
        "Rule-based review of a schematic (KiCad .kicad_sch or Fritzing .fzz / .fz) from its netlist, by CarlEgid's "
        "code: LEDs without a resistor, decoupling, I2C pull-ups, floating inputs, reverse polarity, flyback "
        "diodes, loads on pins, 5 V into 3.3 V parts, mains, grounds. With loads_ma it adds a power budget per "
        "supply net (and the margin against supplies_ma; over 80 % of a supply is flagged). Heuristic checks from "
        "part names and nets: findings to verify, not a proof of correctness. Returns JSON findings; offline, "
        "writes nothing. KiCad ERC / DRC: elx_pcb; one part's datasheet limits: elx_datasheet.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The .kicad_sch, .fzz or .fz schematic"},
        "loads_ma": {"type": "object", "additionalProperties": {"type": ["number", "string"]},
                     "description": "Current drawn by each part, {reference: mA}, e.g. {\"U1\": 45, \"D1\": 10}"},
        "supplies_ma": {"type": "object", "additionalProperties": {"type": ["number", "string"]},
                        "description": "Current each supply net can give, {net: mA}, e.g. {\"+5V\": 500}"}},
        "required": ["path"]}
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import review

        circuit = review.load(_path(arguments, context))
        return ToolResult(_json(review.review(circuit, arguments.get("loads_ma") or None,
                                              arguments.get("supplies_ma") or None)))
