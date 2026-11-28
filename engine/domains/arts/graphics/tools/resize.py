"""The GraphicsResizeTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.graphics.tools.common import COLOUR, OUTPUTS_NOTE, _DesignTool, _json, _load, _outputs, _paths


MAX_SIZES = 40


# --------------------------------------------------------------------------- #
# Writers
# --------------------------------------------------------------------------- #

def _size_list(values) -> list[tuple[str, int, int]]:
    from engine.domains.arts.graphics import DesignError, sizes

    out = []
    for value in (values or [])[:MAX_SIZES]:
        text = str(value).strip().lower()
        if "x" in text and text.replace("x", "", 1).isdigit():
            width, height = (int(part) for part in text.split("x", 1))
            out.append((f"{width}x{height}", width, height))
        else:
            entry = sizes.lookup(text)
            if entry["kind"] != "digital":
                raise DesignError(f"{text} is a print format: use graphics_print")
            out.append((entry["name"], entry["width_px"], entry["height_px"]))
    if not out:
        raise DesignError("sizes: format names (e.g. instagram_story) or WIDTHxHEIGHT")
    return out


class GraphicsResizeTool(_DesignTool):
    name = "graphics_resize"
    path_arguments = ("paths",)
    description = (
        "Fits designs / photos to many pixel sizes without distortion: sizes are digital format names from "
        "CarlEgid's table (instagram_story, youtube_thumbnail, banner_leaderboard...; see graphics_sizes) or "
        "WIDTHxHEIGHT; mode cover (fills the frame, cropped around focus), contain (fits inside, bars) or pad "
        "(contain with margin_percent). Several paths = a batch (up to 40 sizes each). " + OUTPUTS_NOTE + " Returns "
        "one row per file written. Print formats (mm, bleed, CMYK) belong to graphics_print; app icon sets to "
        "graphics_icons.")
    input_schema = {"type": "object", "properties": {
        "paths": {"type": "array", "items": {"type": "string"},
                  "description": "The pictures / designs (any picture or SVG; an empty list does nothing)"},
        "sizes": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                  "description": "Digital format names or WIDTHxHEIGHT in px, e.g. '1200x628' (the first 40 used)"},
        "mode": {"type": "string", "enum": ["cover", "contain", "pad"], "default": "cover",
                 "description": "How the picture fills each frame"},
        "focus": {"type": "array", "items": {"type": "number"}, "default": [0.5, 0.5],
                  "description": "cover: the point kept in view, [x, y], each clamped to 0-1 ([] or omitted: the centre)"},
        "background": {**COLOUR, "description": "Colour of the bars / margins; when omitted: transparent (JPEG: "
                                                "flattened on white)"},
        "margin_percent": {"type": "number", "default": 0,
                           "description": "pad: margin on each side, percent of the frame (clamped to 0-45)"},
        "format": {"type": "string", "enum": ["png", "jpg", "webp"], "default": "png", "description": "File format"}},
        "required": ["paths", "sizes"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import colour
        from engine.domains.arts.graphics.images import save
        from engine.domains.arts.graphics.layout import fit

        targets = _size_list(arguments.get("sizes"))
        sources = _paths(arguments, context)
        fmt = str(arguments.get("format") or "png").lower()
        background = colour.parse(arguments["background"]) if arguments.get("background") else None
        focus = tuple((arguments.get("focus") or [0.5, 0.5])[:2])
        written, rows = [], []
        for source in sources:
            image, _note = await _load(source, context)
            for label, width, height in targets:
                framed = await asyncio.to_thread(fit, image, width, height, str(arguments.get("mode") or "cover"),
                                                 focus, background, float(arguments.get("margin_percent") or 0))
                target = _outputs(context, f"{source.stem}_{label}", f".{fmt}")
                await asyncio.to_thread(save, framed, target)
                written.append(target)
                rows.append({"source": source.name, "size": label, "px": [width, height], "file": target.name})
        return ToolResult(_json({"written": rows, "folder": str(context.workspace / "outputs")}), files=written[:20])
