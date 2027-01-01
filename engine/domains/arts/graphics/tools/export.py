"""The GraphicsExportTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.arts.graphics.tools.common import OUTPUTS_NOTE, _DesignTool, _json, _path, _program, operation_args

_PROPERTIES = {
    "program": {"type": "string", "enum": ["inkscape", "synfig", "blender", "fontforge", "subset"],
                "description": "The program to run (subset = fontTools' pyftsubset)"},
    "path": {"type": "string", "description": "The source file (a .ufo font source may be a folder)"},
    "format": {"type": "string", "enum": ["png", "pdf", "eps", "svg", "gif", "mp4", "ttf", "otf", "woff", "woff2"],
               "description": "Output format (each program's own list is in the description); when omitted: png "
                              "(inkscape), gif (synfig), otf (fontforge), woff2 (subset); blender writes PNG"},
    "dpi": {"type": "number", "minimum": 0,
            "description": "inkscape: export resolution, dpi (0 or omitted: Inkscape's own)"},
    "text_to_path": {"type": "boolean", "default": False, "description": "inkscape: convert text to outlines"},
    "width": {"type": "integer", "minimum": 0,
              "description": "synfig: render width in px (with height; 0 or omitted: the file's own)"},
    "height": {"type": "integer", "minimum": 0, "description": "synfig: render height in px (with width)"},
    "fps": {"type": "number", "minimum": 0,
            "description": "synfig: frames per second (0 or omitted: the file's own)"},
    "frame": {"type": "integer", "minimum": 0, "default": 1,
              "description": "blender: the frame to render; 0 = the whole animation"},
    "text": {"type": "string", "description": "subset: the characters to keep"},
    "unicodes": {"type": "string", "description": "subset: Unicode ranges to keep, e.g. U+0020-007E,U+00C0-00FF"},
}


def _format(values: list[str], default: str) -> dict:
    return {"type": "string", "enum": values, "default": default, "description": "Output format"}


_OPERATIONS = {
    "inkscape": OperationSpec("Inkscape export of an SVG / PDF / EPS / AI / CDR file",
                              operation_args(_PROPERTIES, ("path", "dpi", "text_to_path"), ("path",),
                                             format=_format(["png", "pdf", "eps", "svg"], "png"))),
    "synfig": OperationSpec("Synfig render of a .sif / .sifz / .sfg animation",
                            operation_args(_PROPERTIES, ("path", "width", "height", "fps"), ("path",),
                                           format=_format(["gif", "mp4", "png"], "gif"))),
    "blender": OperationSpec("Blender render of a .blend file to PNG frames with the scene's own settings (scripts "
                             "in the file are not run)", operation_args(_PROPERTIES, ("path", "frame"), ("path",))),
    "fontforge": OperationSpec("FontForge conversion of a font source (.sfd, .ufo, .ttf, .otf)",
                               operation_args(_PROPERTIES, ("path",), ("path",),
                                              format=_format(["ttf", "otf", "woff", "woff2"], "otf"))),
    "subset": OperationSpec("A font cut to the given characters / Unicode ranges (text or unicodes needed)",
                            operation_args(_PROPERTIES, ("path", "text", "unicodes"), ("path",),
                                           format=_format(["woff2", "woff", "ttf"], "woff2"))),
}


class GraphicsExportTool(_DesignTool):
    name = "graphics_export"
    path_arguments = ("path",)
    description = (
        "Runs a design program headless on a copy of a file: inkscape (SVG / PDF / EPS / AI / "
        "CDR -> png, pdf, eps or plain svg; text_to_path, dpi), synfig (animation -> gif, mp4 or png frames), "
        "blender (.blend -> PNG of one frame or the whole animation), fontforge (font source -> ttf, otf, woff, "
        "woff2), subset (a font cut to text / unicodes by fontTools' pyftsubset -> woff2, woff, ttf). Uses each "
        "program when installed (availability: see doctor / capability discovery; a missing one is reported, never "
        "installed). " + OUTPUTS_NOTE + " Returns the program, a note and the file names. Built-in alternatives without these programs: "
        "graphics_resize, graphics_vector, graphics_animate.")
    input_schema = {"type": "object", "properties": _PROPERTIES, "required": ["program", "path"]}
    operation_key = "program"
    operations = _OPERATIONS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import DesignError, programs

        path = _path(arguments, context)
        if path is None or not path.exists():
            raise DesignError(f"file not found: {path}")
        get = arguments.get
        which = str(get("program"))
        keys = {"inkscape": "inkscape", "synfig": "synfig", "blender": "blender", "fontforge": "fontforge",
                "subset": "pyftsubset"}
        if which not in keys:
            raise DesignError("program: inkscape, synfig, blender, fontforge or subset")
        program, _key, problem = _program(context, keys[which])
        if problem:
            return ToolResult.failure(problem)
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        await context.status(f"{which}: {path.name}")
        if which == "inkscape":
            files, note = await asyncio.to_thread(programs.inkscape_export, program, path, str(get("format") or "png"),
                                                  outputs, get("dpi"), bool(get("text_to_path")))
        elif which == "synfig":
            files, note = await asyncio.to_thread(programs.synfig_render, program, path, str(get("format") or "gif"),
                                                  outputs, get("width"), get("height"), get("fps"))
        elif which == "blender":
            frame = get("frame")
            files, note = await asyncio.to_thread(programs.blender_render, program, path, outputs,
                                                  None if frame == 0 else int(frame or 1))
        elif which == "fontforge":
            files, note = await asyncio.to_thread(programs.fontforge_generate, program, path,
                                                  str(get("format") or "otf"), outputs)
        else:
            files, note = await asyncio.to_thread(programs.font_subset, program, path, outputs, str(get("text") or ""),
                                                  str(get("unicodes") or ""), str(get("format") or "woff2"))
        return ToolResult(_json({"program": which, "found": program, "note": note,
                                 "files": [str(p.name) for p in files]}), files=files[:12])
