"""The GraphicsMockupTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.graphics.tools.common import OUTPUTS_NOTE, _DesignTool, _json, _load, _outputs, _path


class GraphicsMockupTool(_DesignTool):
    name = "graphics_mockup"
    path_arguments = ("path", "photo")
    description = (
        "Mockup: places a design on a photo (T-shirt, sign, screen, box side) by a perspective warp into the "
        "quadrilateral given by corners in photo pixels (the corners come from the user or from looking at the "
        "photo: the tool does not find them). Blend multiply lets fabric / paper shading show through, normal lays "
        "the design over (screens, signs), screen lightens. " + OUTPUTS_NOTE + " Writes a JPEG; returns the "
        "corners used, blend, opacity, sizes and the share of the photo covered.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The design (any picture or SVG)"},
        "photo": {"type": "string", "description": "The photo to place it on"},
        "corners": {"type": "array", "minItems": 4, "maxItems": 4,
                    "items": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                    "description": "[[x, y] x 4] in photo pixels: top-left, top-right, bottom-right, bottom-left"},
        "blend": {"type": "string", "enum": ["multiply", "normal", "screen"], "default": "multiply",
                  "description": "How the design mixes with the photo"},
        "opacity": {"type": "number", "default": 1,
                    "description": "Design opacity, 0-1 (clamped)"}},
        "required": ["path", "photo", "corners"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics.images import save
        from engine.domains.arts.graphics.mockup import place

        design, _ = await _load(_path(arguments, context), context)
        photo, _ = await _load(_path(arguments, context, "photo"), context)
        result, info = await asyncio.to_thread(place, photo, design, arguments.get("corners") or [],
                                               str(arguments.get("blend") or "multiply"),
                                               float(1 if arguments.get("opacity") is None else arguments["opacity"]))
        target = _outputs(context, f"{_path(arguments, context).stem}_mockup", ".jpg")
        await asyncio.to_thread(save, result, target)
        info["file"] = target.name
        return ToolResult(_json(info), files=[target])
