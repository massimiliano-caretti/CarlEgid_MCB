"""Helpers shared by the tools."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.storage.output_names import clean_stem, free_file
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.core.service_views import SettingsView



def _stem(text: str) -> str:
    return clean_stem(text, "graphic", limit=80, dots=False)


def free_target(folder: Path, stem: str, suffix: str) -> Path:
    """folder/<stem><suffix>, or <stem>_2... when it exists: an earlier result is never overwritten."""
    return free_file(folder, stem, suffix)


def graphics_settings(context_or_settings):
    from engine.core.settings import GraphicsSettings

    services = getattr(context_or_settings, "services", None)
    settings = services.settings if services is not None else context_or_settings
    return getattr(settings, "graphics", None) or GraphicsSettings()


def agent_python(context: ToolContext) -> str | None:
    services: SettingsView = context.services
    return str(getattr(services.settings.agent, "python_executable", "") or "") or None


def canvas_preview(context: ToolContext, svg: Path, png: Path | None, title: str, files: list[Path]) -> dict | None:
    """The right canvas panel's SVG view (the diagram view of the web interface: sanitised, zoomable, downloads)."""
    from engine.core.ids import new_id

    store = getattr(context.services, "files", None)
    if store is None or not svg.is_file():
        return None
    preview = {"id": new_id(), "kind": "preview", "preview_kind": "diagram", "title": title,
               "svg_id": store.register(context.conversation_id, svg, origin="generated")["id"], "files": []}
    if png is not None and png.is_file():
        preview["png_id"] = store.register(context.conversation_id, png, origin="generated")["id"]
    for path in files:
        info = store.register(context.conversation_id, path, origin="generated")
        preview["files"].append({"id": info["id"], "name": path.name, "format": path.suffix.lstrip(".")})
    return preview


async def render_svg_file(data: bytes | str, target: Path, context: ToolContext, scale: float | None = None,
                          background: str | None = None):
    from engine.formats.graphics.svg import render_png

    settings = graphics_settings(context)
    return await render_png(data, target, renderer=settings.svg_renderer, max_px=max(256, int(settings.preview_px) * 2),
                            scale=scale, background=background)


async def inspect_graphic(path: Path, context: ToolContext, preview: bool = True) -> ToolResult:
    """Description + preview of a graphics file (inspect_file, summarize_document)."""
    from engine.formats.graphics import GraphicsError, graphic_family
    from engine.formats.graphics.formats import describe, preview as preview_image

    family = graphic_family(path)
    python = agent_python(context)
    try:
        text = await asyncio.to_thread(describe, path, python)
    except (GraphicsError, OSError, ValueError, MemoryError) as exc:
        return ToolResult.failure(f"graphics file not read: {exc}")
    result = ToolResult("")
    if preview:
        outputs = context.workspace / "outputs"
        settings = graphics_settings(context)
        try:
            if family == "svg":
                from engine.formats.graphics.svg import sanitized, svg_bytes

                data = await asyncio.to_thread(svg_bytes, path)
                target = free_target(outputs, f"{_stem(path.stem)}_preview", ".png")
                rendered = await render_svg_file(data, target, context)
                result.files.append(target)
                text += f"\nPNG ({rendered.width}x{rendered.height}, drawn by {rendered.renderer}): {target}"
                text += "".join(f"\n({note})" for note in rendered.notes)
                if settings.open_canvas:
                    safe, _removed = sanitized(data)
                    view = free_target(outputs, f"{_stem(path.stem)}_view", ".svg")
                    view.write_text(safe, encoding="utf-8")
                    result.preview = canvas_preview(context, view, target, path.name, [])
            else:
                image, note = await asyncio.to_thread(preview_image, path, settings, python, int(settings.preview_px))
                image = image.copy()
                limit = int(settings.preview_px)
                if max(image.size) > limit * 2:
                    image.thumbnail((limit * 2, limit * 2))
                target = free_target(outputs, f"{_stem(path.stem)}_preview", ".png")
                await asyncio.to_thread(image.save, target, "PNG")
                result.files.append(target)
                text += f"\nPreview ({note}): {target}"
        except (GraphicsError, OSError, ValueError, MemoryError) as exc:
            text += f"\n(No preview image: {exc})"
    services: SettingsView = context.services
    result.output = truncate(text, services.settings.agent.max_tool_output_chars)
    return result
