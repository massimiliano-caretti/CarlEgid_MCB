"""The GraphicsSimulateTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.graphics.tools.common import OUTPUTS_NOTE, _DesignTool, _json, _load, _outputs, _path


class GraphicsSimulateTool(_DesignTool):
    name = "graphics_simulate"
    description = (
        "Colour-vision simulation of a design computed by CarlEgid's code (Machado, Oliveira, Fernandes 2009, "
        "severity 1.0, in linear RGB; achromatopsia as greys): one PNG contact sheet with the original and the "
        "design as seen with protanopia, deuteranopia, tritanopia and achromatopsia. A simulation, not a "
        "diagnosis of every viewer. " + OUTPUTS_NOTE + " For colour values or confusable pairs of a palette use "
        "graphics_colour (colourblind).")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The design (any picture or SVG)"}}, "required": ["path"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics.colour import DEFICIENCIES, simulate_image
        from engine.formats.graphics.animation import contact_sheet

        path = _path(arguments, context)
        image, note = await _load(path, context, width=1200)
        image.thumbnail((1600, 1600))
        pictures = [image] + [await asyncio.to_thread(simulate_image, image, name) for name in DEFICIENCIES]
        sheet = await asyncio.to_thread(contact_sheet, pictures, ["original", *DEFICIENCIES], 360)
        target = _outputs(context, f"{path.stem}_colour_vision", ".png")
        sheet.save(target, "PNG")
        return ToolResult(_json({"source": note, "file": target.name, "views": ["original", *DEFICIENCIES],
                                 "method": "Machado, Oliveira, Fernandes 2009, severity 1.0, linear RGB"}),
                          files=[target])
