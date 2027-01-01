"""The GraphicsVectorTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.arts.graphics.tools.common import (
    COLOUR, OUTPUTS_NOTE, _DesignTool, _json, _load, _outputs, _path, _program, _require, operation_args,
)

_PROPERTIES = {
    "action": {"type": "string", "enum": ["trace", "optimise", "recolour"], "description": "What to do"},
    "path": {"type": "string", "description": "trace: a picture; optimise / recolour: an SVG"},
    "mode": {"type": "string", "description": "trace: color (or colour) | mono, when omitted color; recolour: mono | "
                                              "reverse | greyscale | map, when omitted mono"},
    "colour": {**COLOUR, "description": "recolour mono / reverse: the target colour (when omitted: #000000 for "
                                        "mono, #FFFFFF for reverse)"},
    "mapping": {"type": "object", "additionalProperties": COLOUR,
                "description": "recolour map: {\"#from\": \"#to\", ...}; every paint within tolerance of a key "
                               "becomes its value"},
    "tolerance": {"type": "number", "minimum": 0, "default": 3,
                  "description": "recolour map: match tolerance, CIEDE2000 delta E (0 or omitted: 3)"},
    "precision": {"type": "integer", "default": 3,
                  "description": "optimise: decimals kept in the geometry (clamped to 0-8 by the built-in cleanup, at least 3 with Scour; 0 or omitted: 3)"},
    "detail": {"type": "integer", "default": 6,
               "description": "trace with vtracer: colour precision (clamped to 1-8; 0 or omitted: 6)"},
    "threshold": {"type": "integer", "minimum": 0, "maximum": 255, "default": 128,
                  "description": "trace mono with potrace: grey level below which a pixel is ink (0 or omitted: 128)"},
}


class GraphicsVectorTool(_DesignTool):
    name = "graphics_vector"
    description = (
        "Vector work on logos and artwork. trace: picture -> SVG (mode color by vtracer; mono by potrace when "
        "installed, else vtracer in binary mode; each used when installed, availability: see doctor / capability "
        "discovery; the result names the tracer). optimise: an SVG made smaller by Scour when installed, else by "
        "CarlEgid's conservative cleanup (editor metadata, comments, empty groups, rounded numbers), with the size "
        "saved and the mean pixel difference of the two drawings. recolour: an SVG's solid paints set to one colour "
        "(mono), white (reverse), equal-luminance greys (greyscale) or a {from: to} mapping (map) for logo "
        "variants. " + OUTPUTS_NOTE + " Returns JSON about the new SVG. Cut paths for plotters: graphics_cutfile; "
        "a full brand kit with variants: graphics_brand_kit.")
    input_schema = {"type": "object", "properties": _PROPERTIES, "required": ["action", "path"]}
    operation_key = "action"
    operations = {
        "trace": OperationSpec("Picture -> SVG (vtracer / potrace)", operation_args(
            _PROPERTIES, ("path", "detail", "threshold"), ("path",), mode={
                "type": "string", "enum": ["color", "colour", "mono"], "default": "color",
                "description": "color = colour regions; mono = black-and-white line art"})),
        "optimise": OperationSpec("A smaller SVG (Scour or CarlEgid's cleanup), checked by drawing both",
                                  operation_args(_PROPERTIES, ("path", "precision"), ("path",))),
        "recolour": OperationSpec("The SVG's solid paints recoloured", operation_args(
            _PROPERTIES, ("path", "colour", "mapping", "tolerance"), ("path",), mode={
                "type": "string", "enum": ["mono", "reverse", "greyscale", "map"], "default": "mono",
                "description": "map needs mapping"})),
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import DesignError, vectors
        from engine.formats.graphics.svg import svg_bytes

        path = _path(arguments, context)
        if path is None or not path.is_file():
            raise DesignError(f"file not found: {path}")
        action = str(arguments.get("action"))
        if action == "trace":
            mode = "mono" if str(arguments.get("mode") or "color").lower() == "mono" else "color"
            image, note = await _load(path, context)
            tool_used = ""
            if mode == "mono":
                program, _key, problem = _program(context, "potrace")
                if program:
                    text = await asyncio.to_thread(vectors.trace_potrace, image, program,
                                                   int(arguments.get("threshold") or 128))
                    tool_used = "potrace"
            if not tool_used:
                problem = _require(context, ["vtracer"])
                if problem:
                    return ToolResult.failure(problem)
                text = await asyncio.to_thread(vectors.trace_vtracer, image, mode, int(arguments.get("detail") or 6))
                tool_used = "vtracer" + (" (binary mode)" if mode == "mono" else "")
            svg, info = await asyncio.to_thread(vectors.finish_trace, text)
            target = _outputs(context, f"{path.stem}_traced", ".svg")
            target.write_text(svg, encoding="utf-8")
            info.update({"tracer": tool_used, "source": note, "file": target.name, "bytes": target.stat().st_size})
            return ToolResult(_json(info), files=[target])
        data = svg_bytes(path)
        if action == "optimise":
            program, _key, _problem = _program(context, "scour")
            precision = int(arguments.get("precision") or 3)
            if program:
                text = await asyncio.to_thread(vectors.optimise_with_scour, path, program, precision + 2)
                info = {"optimiser": "Scour"}
            else:
                text, removed = await asyncio.to_thread(vectors.optimise_builtin, data, precision)
                info = {"optimiser": "CarlEgid built-in (Scour not installed)", "removed": removed}
            target = _outputs(context, f"{path.stem}_optimised", ".svg")
            target.write_text(text, encoding="utf-8")
            info.update({"bytes_before": len(data), "bytes_after": target.stat().st_size,
                         "saved_percent": round(100 * (1 - target.stat().st_size / max(1, len(data))), 1),
                         "mean_pixel_difference": round(await asyncio.to_thread(vectors.difference, data, text), 3),
                         "file": target.name})
            return ToolResult(_json(info), files=[target])
        if action == "recolour":
            mode = str(arguments.get("mode") or "mono")
            text, counts = await asyncio.to_thread(vectors.recolour, data, mode, arguments.get("colour"),
                                                   arguments.get("mapping"), float(arguments.get("tolerance") or 3))
            target = _outputs(context, f"{path.stem}_{mode}", ".svg")
            target.write_text(text, encoding="utf-8")
            return ToolResult(_json({"mode": mode, "changed": counts, "file": target.name}), files=[target])
        raise DesignError("action: trace, optimise or recolour")
