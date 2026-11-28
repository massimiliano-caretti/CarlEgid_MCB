"""The GraphicsColourTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.arts.graphics.tools.common import COLOUR, _DesignTool, _json, operation_args


def _colours(values) -> list:
    from engine.domains.arts.graphics import DesignError, colour

    if not isinstance(values, list) or not values:
        raise DesignError("colours: a list of #RRGGBB / [r, g, b] / names")
    return [colour.parse(value) for value in values[:64]]


_PROPERTIES = {
    "action": {"type": "string", "enum": ["describe", "contrast", "palette", "harmony", "tints", "colourblind",
                                          "nearest"], "default": "describe", "description": "What to compute"},
    "colours": {"type": "array", "items": COLOUR, "minItems": 1,
                "description": "The colours (the first 64 are used); contrast: [foreground, background]; harmony "
                               "and tints use the first one"},
    "brand": {"type": "array", "items": COLOUR, "minItems": 1, "description": "nearest: the brand palette"},
    "harmony": {"type": "string", "enum": ["complementary", "analogous", "triadic", "split-complementary",
                                           "tetradic", "square"], "default": "complementary",
                "description": "harmony: the hue rotation scheme (HSL colour wheel)"},
    "steps": {"type": "integer", "default": 4,
              "description": "tints: how many tints and how many shades (clamped to 1-12; 0 or omitted: 4)"},
}
_COLOURS = ("colours",)
_OPERATIONS = {
    "describe": OperationSpec("Every representation of each colour", operation_args(_PROPERTIES, _COLOURS)),
    "contrast": OperationSpec("WCAG contrast ratio and AA / AAA passes of [foreground, background]",
                              operation_args(_PROPERTIES, (), ("colours",), colours={
                                  "type": "array", "items": COLOUR, "minItems": 2,
                                  "description": "[foreground, background] (further colours are ignored)"})),
    "palette": OperationSpec("WCAG contrast of every pair of the colours", operation_args(_PROPERTIES, _COLOURS)),
    "harmony": OperationSpec("Harmony of the first colour by HSL hue rotation",
                             operation_args(_PROPERTIES, ("colours", "harmony"))),
    "tints": OperationSpec("Tints and shades of the first colour", operation_args(_PROPERTIES, ("colours", "steps"))),
    "colourblind": OperationSpec("Each colour simulated for protanopia / deuteranopia / tritanopia / achromatopsia, "
                                 "and the confusable pairs", operation_args(_PROPERTIES, _COLOURS)),
    "nearest": OperationSpec("Closest brand colour of each colour (CIEDE2000)",
                             operation_args(_PROPERTIES, ("colours", "brand"), ("colours", "brand"))),
}


# --------------------------------------------------------------------------- #
# Read-only computations
# --------------------------------------------------------------------------- #

class GraphicsColourTool(_DesignTool):
    name = "graphics_colour"
    group = "general"
    path_scope = None
    path_arguments = ()
    read_only = True
    description = (
        "Colour maths computed by CarlEgid's code (deterministic, sRGB): colour values, WCAG contrast, harmonies, "
        "tints / shades, colour-vision confusions, nearest brand colour. Actions: describe (HEX, RGB, HSL, CIE Lab "
        "D65, OKLCH, naive uncalibrated CMYK, luminance, contrast on white / black), contrast (WCAG 2.2 ratio and AA "
        "/ AAA passes of foreground on background), palette (ratio of every pair, best first), harmony (HSL hue "
        "rotation of the first colour), tints (tints and shades at even OKLab lightness steps), colourblind "
        "(Machado 2009 simulation, severity 1.0; pairs under CIEDE2000 10 flagged as confusable), nearest (closest "
        "brand colour by CIEDE2000). Returns JSON; reads and writes no file. A whole picture as seen with "
        "colour-vision deficiencies: graphics_simulate; a design file against a brand palette: graphics_check; "
        "colour-managed CMYK for print: graphics_print.")
    input_schema = {"type": "object", "properties": _PROPERTIES, "required": ["colours"]}
    operation_key = "action"
    operations = _OPERATIONS
    annotations = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import DesignError, colour

        action = str(arguments.get("action") or "describe")
        values = _colours(arguments.get("colours"))
        if action == "describe":
            return ToolResult(_json([colour.describe(rgb) for rgb in values]))
        if action == "contrast":
            if len(values) < 2:
                raise DesignError("contrast: [foreground, background]")
            report = colour.contrast_report(values[0], values[1])
            report["thresholds"] = colour.WCAG_LEVELS
            return ToolResult(_json(report))
        if action == "palette":
            return ToolResult(_json({"pairs": colour.contrast_matrix(values), "thresholds": colour.WCAG_LEVELS}))
        if action == "harmony":
            kind = str(arguments.get("harmony") or "complementary")
            return ToolResult(_json({"base": colour.hex_of(values[0]), "harmony": kind, "model": "HSL hue rotation",
                                     "colours": [colour.describe(rgb) for rgb in colour.harmony(values[0], kind)]}))
        if action == "tints":
            result = colour.tints_and_shades(values[0], int(arguments.get("steps") or 4))
            return ToolResult(_json({"base": colour.hex_of(values[0]),
                                     "tints": [colour.describe(rgb) for rgb in result["tints"]],
                                     "shades": [colour.describe(rgb) for rgb in result["shades"]]}))
        if action == "colourblind":
            simulated = {name: [colour.hex_of(colour.simulate(rgb, name)) for rgb in values]
                         for name in colour.DEFICIENCIES}
            return ToolResult(_json({"colours": [colour.hex_of(rgb) for rgb in values], "simulated": simulated,
                                     "confusable_pairs": colour.confusions(values),
                                     "method": "Machado 2009, severity 1.0; confusable = CIEDE2000 under 10"}))
        if action == "nearest":
            brand = _colours(arguments.get("brand"))
            rows = []
            for rgb in values:
                index, distance = colour.nearest(rgb, brand)
                rows.append({"colour": colour.hex_of(rgb), "nearest_brand": colour.hex_of(brand[index]),
                             "delta_e_2000": round(distance, 2)})
            return ToolResult(_json(rows))
        raise DesignError(f"unknown action {action}")
