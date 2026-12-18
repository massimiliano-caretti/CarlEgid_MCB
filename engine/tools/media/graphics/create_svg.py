"""The CreateSvgTool tool."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media.graphics_schemas import (CREATE_SVG_DESCRIPTION, CREATE_SVG_SCHEMA)

from engine.tools.media.graphics.common import _stem, canvas_preview, free_target, graphics_settings, render_svg_file
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# create_svg
# --------------------------------------------------------------------------- #

class CreateSvgTool(Tool):
    name = "create_svg"
    visual_output = "image"                     # looked at before it is told (loop/visual_check.py)
    visual_repair = True
    group = "documents"
    path_scope = PATH_SCOPE_READ            # a source SVG is only read: the results go into the chat's outputs folder
    path_arguments = ("path",)
    description = CREATE_SVG_DESCRIPTION
    input_schema = CREATE_SVG_SCHEMA
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        source = "drawing" if arguments.get("drawing") is not None else "svg text" if arguments.get("svg") else \
            arguments.get("path") or "?"
        return f"create_svg: {arguments.get('filename') or 'drawing'} from {source}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.graphics import GraphicsError
        from engine.formats.graphics.svg import build_svg, parse_svg, read_svg_data, svg_bytes

        given = [key for key in ("drawing", "svg", "path") if arguments.get(key)]
        if len(given) != 1:
            return ToolResult.failure("give exactly one source: drawing (JSON), svg (SVG text) or path (an .svg file)")
        notes: list[str] = []
        try:
            if given[0] == "drawing":
                drawing = arguments["drawing"]
                if isinstance(drawing, str):
                    try:
                        drawing = json.loads(drawing)
                    except ValueError as exc:
                        raise GraphicsError(f"drawing is not valid JSON: {exc}") from exc
                text, notes = build_svg(drawing)
                name = str(drawing.get("title") or "drawing")
            elif given[0] == "svg":
                text = str(arguments["svg"])
                parse_svg(text)
                name = "drawing"
            else:
                source = resolve_target(str(arguments["path"]), self.path_base(context))
                if not source.is_file():
                    raise GraphicsError(f"file not found: {source}")
                text = (await asyncio.to_thread(svg_bytes, source)).decode("utf-8", errors="replace")
                name = source.stem
            info = read_svg_data(text.encode("utf-8"))
        except (GraphicsError, OSError) as exc:
            return ToolResult.failure(str(exc))
        stem = _stem(str(arguments.get("filename") or name))
        outputs = context.workspace / "outputs"
        await context.status(msg("Drawing {name}", name=stem))
        files: list[Path] = []
        lines: list[str] = []
        if given[0] != "path":
            svg_target = free_target(outputs, stem, ".svg")
            svg_target.write_text(text, encoding="utf-8")
            files.append(svg_target)
        else:
            svg_target = None
        png_target = free_target(outputs, stem, ".png")
        try:
            scale = float(arguments["scale"]) if arguments.get("scale") else None
            if scale is not None and not 0.01 <= scale <= 32:
                raise GraphicsError("scale must be between 0.01 and 32")
            rendered = await render_svg_file(text, png_target, context, scale, arguments.get("background") or None)
        except (GraphicsError, OSError, ValueError, MemoryError) as exc:
            return ToolResult.failure(f"PNG not drawn: {exc}")
        files.append(png_target)
        lines.append("SVG written: " + ", ".join(str(f) for f in files))
        lines.append(f"PNG {rendered.width}x{rendered.height} drawn by {rendered.renderer}.")
        lines += rendered.notes + notes
        lines.append(f"{info.width:g}x{info.height:g} px, {info.total} elements"
                     + (f"; text: {'; '.join(info.texts[:5])}" if info.texts else ""))
        if info.scripts or info.external_refs:
            lines.append("The SVG has scripts / external references: they were not run or loaded.")
        services: SettingsView = context.services
        result = ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars),
                            files=files)
        if graphics_settings(context).open_canvas:
            from engine.formats.graphics.svg import sanitized

            view = svg_target
            if view is None or info.scripts or info.external_refs or info.event_handlers:
                safe, _removed = sanitized(text)
                view = free_target(outputs, f"{stem}_view", ".svg")
                view.write_text(safe, encoding="utf-8")
            result.preview = canvas_preview(context, view, png_target, stem, [])
        return result
