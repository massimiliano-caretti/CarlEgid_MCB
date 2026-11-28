"""The GraphicsAnimateTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.arts.graphics.tools.common import (
    COLOUR, OUTPUTS_NOTE, _DesignTool, _json, _load, _outputs, _path, _program,
)

PRESETS = ["fade_in", "pop", "slide_left", "slide_right", "slide_up", "slide_down", "spin", "wipe", "pulse",
           "bounce", "typewriter", "words", "draw"]


class GraphicsAnimateTool(_DesignTool):
    name = "graphics_animate"
    description = (
        "Motion graphics made by CarlEgid's code: an animated logo / picture (path) or kinetic typography (text), "
        "written as GIF / APNG / WebP / MP4 / WebM frames, Lottie JSON or a CSS-animated SVG. Picture presets: fade_in, pop, slide_left / right / up / down, spin, wipe, pulse, "
        "bounce; text presets: typewriter, words. Formats: gif, apng, webp (Pillow), mp4 / webm (uses FFmpeg when "
        "installed; availability: see doctor / capability discovery), lottie (a JSON animation of a picture: not "
        "wipe, not text), css (the SVG at path animated with CSS keyframes, no script: fade_in, pop, slide_*, spin, "
        "pulse, draw). Frames = duration_s x fps, 2-1000 for the frame formats. " + OUTPUTS_NOTE + " Returns the preset, canvas, frame "
        "count and file names (a missing FFmpeg is reported per format). Still pictures in other sizes: "
        "graphics_resize.")
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "The logo / picture to animate (SVG for css; any picture "
                                                  "otherwise); needed by the picture presets and lottie / css"},
        "text": {"type": "string", "description": "typewriter / words: the text (1-400 characters once spaces are "
                                                  "collapsed)"},
        "preset": {"type": "string", "enum": PRESETS, "description": "The animation (see the description for which "
                                                                     "preset fits which input and format)"},
        "formats": {"type": "array", "items": {"type": "string", "enum": ["gif", "apng", "webp", "mp4", "webm",
                                                                           "lottie", "css"]},
                    "default": ["gif"], "description": "Files to write (APNG is written as .png)"},
        "width": {"type": "integer", "maximum": 3840, "default": 800,
                  "description": "Canvas width, px: 16-3840 (0 or omitted: 800; 1-15 refused by the tool)"},
        "height": {"type": "integer", "maximum": 3840, "default": 800,
                   "description": "Canvas height, px: 16-3840 (0 or omitted: 800; 1-15 refused by the tool)"},
        "duration_s": {"type": "number", "default": 2.0,
                       "description": "Length in seconds, 0 or omitted: 2 (css: 0.1-60)"},
        "fps": {"type": "integer", "default": 25, "description": "Frames per second (0 or omitted: 25)"},
        "background": {**COLOUR, "description": "Background colour; when omitted: transparent (videos are "
                                                "flattened on white)"},
        "colour": {**COLOUR, "default": "#000000", "description": "Text colour"},
        "font": {"type": "string", "description": "TTF / OTF font file for the text (a system bold font otherwise)"},
        "scale_percent": {"type": "number", "default": 60,
                          "description": "Picture size in the frame, percent of the canvas (clamped to 5-100; 0 or omitted: 60)"},
        "loop": {"type": "boolean", "default": False,
                 "description": "css: repeat forever (pulse repeats anyway); the GIF / APNG / WebP files loop "
                                "regardless"}},
        "required": ["preset"]}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)
    path_arguments = ("path", "font")

    async def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.graphics import DesignError, colour, motion
        from engine.domains.arts.graphics.images import is_svg
        from engine.formats.graphics.animation import write_animation

        get = arguments.get
        preset = str(get("preset") or "")
        formats = [str(f).lower() for f in (get("formats") or ["gif"])]
        canvas = (int(get("width") or 800), int(get("height") or 800))
        if not (16 <= canvas[0] <= 3840 and 16 <= canvas[1] <= 3840):
            raise DesignError("width and height: 16-3840 px")
        duration, fps = float(get("duration_s") or 2.0), int(get("fps") or 25)
        background = colour.parse(get("background")) if get("background") else None
        path = _path(arguments, context) if get("path") else None
        stem = path.stem if path else "kinetic_text"
        written, report = [], {"preset": preset, "canvas": list(canvas), "duration_s": duration, "fps": fps}
        if "css" in formats:
            if path is None or not is_svg(path):
                raise DesignError("css output needs an SVG path")
            from engine.formats.graphics.svg import svg_bytes

            target = _outputs(context, f"{stem}_{preset}_animated", ".svg")
            target.write_text(motion.css_svg(svg_bytes(path), preset, duration, bool(get("loop"))), encoding="utf-8")
            written.append(target)
        frame_formats = [f for f in formats if f in ("gif", "apng", "webp", "mp4", "webm")]
        art = None
        if path is not None and (frame_formats or "lottie" in formats):
            art, report["source"] = await _load(path, context, width=max(canvas))
        if frame_formats:
            if preset in motion.TEXT_PRESETS:
                frames = await asyncio.to_thread(motion.text_frames, str(get("text") or ""), preset, canvas, duration,
                                                 fps, background, colour.parse(get("colour") or "#000000"),
                                                 str(_path(arguments, context, "font")) if get("font") else None)
            else:
                if art is None:
                    raise DesignError("image presets need a path (or use typewriter / words with text)")
                frames = await asyncio.to_thread(motion.image_frames, art, preset, canvas, duration, fps, background,
                                                 float(get("scale_percent") or 60))
            report["frames"] = len(frames)
            for fmt in frame_formats:
                if fmt in ("mp4", "webm"):
                    program, _key, problem = _program(context, "ffmpeg")
                    if problem:
                        report[fmt] = problem
                        continue
                    target = _outputs(context, f"{stem}_{preset}", f".{fmt}")
                    report[fmt] = await asyncio.to_thread(motion.write_video, frames, target, fps, program)
                else:
                    target = _outputs(context, f"{stem}_{preset}", f".{'png' if fmt == 'apng' else fmt}")
                    await asyncio.to_thread(write_animation, frames, target, fmt, round(1000 / fps), 0)
                written.append(target)
        if "lottie" in formats:
            if art is None:
                raise DesignError("lottie output needs a picture path")
            data = await asyncio.to_thread(motion.lottie_json, art, preset, canvas, duration, fps,
                                           float(get("scale_percent") or 60), 0.7, stem)
            target = _outputs(context, f"{stem}_{preset}_lottie", ".json")
            target.write_text(motion.lottie_text(data), encoding="utf-8")
            written.append(target)
        report["files"] = [p.name for p in written]
        return ToolResult(_json(report), files=written)
