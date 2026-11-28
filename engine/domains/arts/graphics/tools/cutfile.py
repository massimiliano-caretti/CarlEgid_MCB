"""The GraphicsCutfileTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.graphics.tools.common import OUTPUTS_NOTE, _DesignTool, _json, _load, _outputs, _path


class GraphicsCutfileTool(_DesignTool):
    name = "graphics_cutfile"
    description = (
        "Cut paths for vinyl plotters, die-cut stickers and knife / laser cutters, computed by CarlEgid's code: from "
        "an SVG, its shapes flattened to polylines in mm (text and <use> clones are not cut: convert them to paths "
        "first); from a picture, the outline of its opaque area (marching squares, Douglas-Peucker simplification) "
        "grown by offset_mm for a sticker border (an octagonal approximation of a round offset). Formats: svg (mm, "
        "hairline stroke), dxf (R12, mm), plt (HPGL). " + OUTPUTS_NOTE + " Returns the size in mm, the cut "
        "length and the file names. Raster -> SVG artwork tracing is graphics_vector.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "An SVG, or a picture with transparency / a plain background"},
        "width_mm": {"type": "number", "minimum": 0,
                     "description": "Final width in mm: required for a picture; for an SVG it scales the drawing "
                                    "(0 or omitted: the SVG's own size at 96 px per inch)"},
        "offset_mm": {"type": "number", "minimum": 0, "default": 0,
                      "description": "Pictures: border around the design, mm"},
        "tolerance_mm": {"type": "number", "minimum": 0, "default": 0.1,
                         "description": "Pictures: simplification tolerance, mm (0 or omitted: 0.1)"},
        "holes": {"type": "boolean", "default": False, "description": "Pictures: also cut the inner contours"},
        "formats": {"type": "array", "items": {"type": "string", "enum": ["svg", "dxf", "plt"]},
                    "default": ["svg", "dxf"], "description": "Files to write"}},
        "required": ["path"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import DesignError, cutpaths
        from engine.domains.arts.graphics.images import is_svg
        from engine.formats.graphics.svg import svg_bytes

        path = _path(arguments, context)
        if path is None or not path.is_file():
            raise DesignError(f"file not found: {path}")
        width = arguments.get("width_mm")
        if is_svg(path):
            polylines, info = await asyncio.to_thread(cutpaths.svg_polylines, svg_bytes(path),
                                                      float(width) if width else None)
        else:
            if not width:
                raise DesignError("width_mm: the printed width of the picture")
            image, _note = await _load(path, context)
            polylines, info = await asyncio.to_thread(cutpaths.outline, image, float(width),
                                                      float(arguments.get("offset_mm") or 0),
                                                      float(arguments.get("tolerance_mm") or 0.1),
                                                      not arguments.get("holes"))
        written = []
        writers = {"svg": cutpaths.to_svg, "dxf": cutpaths.to_dxf, "plt": cutpaths.to_hpgl}
        for fmt in arguments.get("formats") or ["svg", "dxf"]:
            if fmt not in writers:
                raise DesignError("formats: svg, dxf, plt")
            target = _outputs(context, f"{path.stem}_cut", f".{fmt}")
            target.write_text(writers[fmt](polylines), encoding="ascii" if fmt != "svg" else "utf-8")
            written.append(target)
        info["files"] = [p.name for p in written]
        return ToolResult(_json(info), files=written)
