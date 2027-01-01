"""The GraphicsBackgroundTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.arts.graphics.tools.common import (
    COLOUR, OUTPUTS_NOTE, _DesignTool, _json, _load, _outputs, _paths, _program, operation_args,
)

_PROPERTIES = {
    "action": {"type": "string", "enum": ["remove", "ecommerce"], "description": "What to do with each picture"},
    "paths": {"type": "array", "items": {"type": "string"},
              "description": "The pictures (several = a batch; the first 200 are used; an empty list does nothing)"},
    "size": {"type": "integer", "maximum": 10000, "default": 2000,
             "description": "ecommerce: side of the square result, px: 100-10000 (0 or omitted: 2000)"},
    "fill_percent": {"type": "number", "default": 85,
                     "description": "ecommerce: the product's longer side as a percent of the frame (clamped to 10-100; 0 or omitted: 85)"},
    "background": {**COLOUR, "default": "#FFFFFF", "description": "ecommerce: background colour"},
    "remove_first": {"type": "boolean", "default": False,
                     "description": "ecommerce: cut the product out with rembg first (otherwise it is trimmed on "
                                    "its own background, or by its transparency)"},
}


class GraphicsBackgroundTool(_DesignTool):
    name = "graphics_background"
    path_arguments = ("paths",)
    description = (
        "Product photo backgrounds: remove = a cut-out PNG made by rembg with its local U2-Net model (uses rembg "
        "when installed and its model is already on disk; availability: see doctor / capability discovery; runs "
        "offline, never downloads the model); ecommerce = the product trimmed (by transparency, or by the pixels "
        "unlike the corner colour) and centred on a square background (white unless given) at fill_percent of the "
        "frame, saved as JPEG, with the measured product share. Several paths = a batch. " + OUTPUTS_NOTE +
        " Returns one JSON row per picture. Fitting a design to several sizes: graphics_resize.")
    input_schema = {"type": "object", "properties": _PROPERTIES, "required": ["action", "paths"]}
    operation_key = "action"
    operations = {
        "remove": OperationSpec("Cut-out PNG of each picture by rembg (local model)",
                                operation_args(_PROPERTIES, ("paths",))),
        "ecommerce": OperationSpec("Each product trimmed and centred on a square background, JPEG",
                                   operation_args(_PROPERTIES, ("paths", "size", "fill_percent", "background",
                                                                "remove_first"))),
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import colour
        from engine.domains.arts.graphics.images import save
        from engine.domains.arts.graphics.layout import ecommerce
        from engine.domains.arts.graphics.programs import rembg_remove

        action = str(arguments.get("action"))
        need_rembg = action == "remove" or bool(arguments.get("remove_first"))
        program = ""
        if need_rembg:
            program, _key, problem = _program(context, "rembg")
            if problem:
                return ToolResult.failure(problem)
        written, rows = [], []
        for source in _paths(arguments, context):
            image, _note = await _load(source, context)
            if need_rembg:
                await context.status(f"rembg: {source.name}")
                image = await asyncio.to_thread(rembg_remove, program, image)
            if action == "remove":
                target = _outputs(context, f"{source.stem}_cutout", ".png")
                await asyncio.to_thread(save, image, target)
                rows.append({"source": source.name, "file": target.name, "method": "rembg (local U2-Net model)"})
            else:
                result, info = await asyncio.to_thread(ecommerce, image, int(arguments.get("size") or 2000),
                                                       float(arguments.get("fill_percent") or 85),
                                                       colour.parse(arguments.get("background") or "#FFFFFF"))
                target = _outputs(context, f"{source.stem}_ecommerce", ".jpg")
                await asyncio.to_thread(save, result, target, 95)
                rows.append({"source": source.name, "file": target.name, **info})
            written.append(target)
        return ToolResult(_json(rows), files=written[:20])
