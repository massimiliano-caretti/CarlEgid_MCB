"""The GraphicsIconsTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.graphics.tools.common import COLOUR, _DesignTool, _json, _load, _out_folder, _path


class GraphicsIconsTool(_DesignTool):
    name = "graphics_icons"
    description = (
        "App and site icon sets from one square logo / picture (an SVG or a picture of 1024 px works best), each set "
        "in a new folder of the chat's outputs (source unchanged): favicon (ICO, PNG sizes, site.webmanifest and "
        "the HTML <link> tags), android (mipmap launcher icons + 512 px Play Store icon), ios (AppIcon.appiconset "
        "with Contents.json, flattened on the background), macos (.icns), windows (.ico). Returns per set its "
        "files and notes (e.g. a small source enlarged, sizes under 32 px to check). Other sizes of a design: "
        "graphics_resize.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The logo / picture (SVG, PNG or any picture CarlEgid reads)"},
        "kinds": {"type": "array", "items": {"type": "string", "enum": ["favicon", "android", "ios", "macos",
                                                                         "windows"]},
                  "default": ["favicon"], "description": "The icon sets to write"},
        "name": {"type": "string", "description": "App / site name for the webmanifest (the file name otherwise)"},
        "background": {**COLOUR, "default": "#FFFFFF",
                       "description": "Background of the opaque icons (iOS, Apple touch icon)"}},
        "required": ["path"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import colour
        from engine.domains.arts.graphics.iconsets import write_set

        path = _path(arguments, context)
        image, note = await _load(path, context, width=1024)
        background = colour.parse(arguments.get("background") or "#FFFFFF")
        results = []
        for kind in arguments.get("kinds") or ["favicon"]:
            folder = _out_folder(context, f"{path.stem}_{kind}_icons")
            results.append(await asyncio.to_thread(write_set, image, str(kind), folder,
                                                   str(arguments.get("name") or path.stem), background))
        return ToolResult(_json({"source": note, "sets": results}))
