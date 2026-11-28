"""The ElecComputeTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import _ElecTool, _json
from engine.domains.engineering.electronics.tools.tool_specs import COMPUTE_SPECS


# --------------------------------------------------------------------------- #
# elx_compute
# --------------------------------------------------------------------------- #

VALUE_ACTIONS = ("value", "nearest", "color_code", "capacitor_code", "smd_code")


class ElecComputeTool(_ElecTool):
    name = "elx_compute"
    group = "general"
    read_only = True
    description = (
        "Electronics calculations computed by CarlEgid's code with closed-form circuit formulas (never from memory): "
        "Ohm's law, dividers, LED resistors, RC / LC / 555 timing, op-amp gain, linear and buck regulators, battery "
        "life, LiPo packs, solar balance, zener, transistor switches, ADC, series / parallel, copper wire (AWG / mm2, "
        "drop), and component values (parse, nearest E6-E96 value, colour bands, capacitor and SMD codes). Give "
        "action and its inputs; values accept numbers or component strings (4k7, 100n, 2.2uF); inputs given at the "
        "top level are accepted too. Each action's inputs and units: find_tools 'elx_compute <action>'. Returns JSON "
        "with the results, the formula used and notes (standard part to buy, margins); offline, writes nothing. "
        "Ideal models: real parts deviate within their tolerances (measure to confirm). For power systems at "
        "mains / building scale use elec_compute (electrical agent).")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(COMPUTE_SPECS), "description": "The calculation"},
        "inputs": {"type": "object", "description": "The action's named inputs (find_tools 'elx_compute <action>')"}},
        "required": ["action"]}
    operations = COMPUTE_SPECS
    operation_key = "action"
    operation_args = "inputs"
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError, calc, values

        action = str(arguments.get("action") or "").strip()
        inputs = dict(arguments.get("inputs") or {})
        for key, value in arguments.items():                 # inputs given at the top level are accepted too
            if key not in ("action", "inputs"):
                inputs.setdefault(key, value)
        if action in calc.ACTIONS:
            result = calc.ACTIONS[action](inputs)
        elif action == "value":
            number = values.parse_value(inputs.get("text", inputs.get("value")))
            result = {"value": number, "readable": values.format_value(number, str(inputs.get("unit") or ""))}
        elif action == "nearest":
            result = values.nearest(values.parse_value(inputs.get("value")), str(inputs.get("series") or "E24"),
                                    str(inputs.get("mode") or "nearest"))
        elif action == "color_code":
            if inputs.get("bands"):
                bands = inputs["bands"]
                result = values.decode_bands(bands.replace(",", " ").split() if isinstance(bands, str) else bands)
            else:
                result = values.encode_bands(values.parse_value(inputs.get("ohms", inputs.get("value"))),
                                             int(inputs.get("band_count") or 4),
                                             float(inputs["tolerance_pct"]) if inputs.get("tolerance_pct") else None)
        elif action == "capacitor_code":
            result = values.capacitor_code(str(inputs.get("code") or ""))
        elif action == "smd_code":
            result = values.smd_resistor_code(str(inputs.get("code") or ""))
        else:
            raise ElectronicsError("action: " + ", ".join([*calc.ACTIONS, *VALUE_ACTIONS]))
        result["computed_by"] = "engine/electronics (exact formula)"
        return ToolResult(_json(result))
