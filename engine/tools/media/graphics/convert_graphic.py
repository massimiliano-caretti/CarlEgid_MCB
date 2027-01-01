"""The ConvertGraphicTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.formats.graphics import GraphicsError
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, path_list, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media.graphics_schemas import (CONVERT_GRAPHIC_DESCRIPTION, CONVERT_GRAPHIC_SCHEMA,
                                                 FORMAT_ALIASES,
                                                 IMAGE_FORMATS, OUTPUT_FORMATS)

from engine.tools.media.graphics.common import _stem, agent_python, free_target, graphics_settings, render_svg_file
from engine.core.service_views import SettingsView

SUFFIXES = {"png": ".png", "jpeg": ".jpg", "webp": ".webp", "tiff": ".tif", "jxl": ".jxl", "gif": ".gif",
            "apng": ".png", "ora": ".ora", "kra": ".kra", "psd": ".psd", "ico": ".ico", "icns": ".icns", "gpl": ".gpl",
            "ase": ".ase", "aco": ".aco", "pdf": ".pdf", "sample": ".png"}
MAX_INPUTS = 200


# --------------------------------------------------------------------------- #
# convert_graphic
# --------------------------------------------------------------------------- #

class ConvertGraphicTool(Tool):
    name = "convert_graphic"
    group = "documents"
    path_scope = PATH_SCOPE_READ           # sources are only read: the results go into the chat's outputs folder
    path_arguments = ("path", "paths")
    description = CONVERT_GRAPHIC_DESCRIPTION
    input_schema = CONVERT_GRAPHIC_SCHEMA
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        sources = arguments.get("path") or ", ".join(str(p) for p in (arguments.get("paths") or [])[:3]) or (
            "colours" if arguments.get("colours") else "?")
        return f"convert_graphic: {sources} -> {arguments.get('format')}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.graphics import GraphicsError

        fmt = str(arguments.get("format") or "").lower().lstrip(".")
        fmt = FORMAT_ALIASES.get(fmt, fmt)
        if fmt not in OUTPUT_FORMATS:
            return ToolResult.failure(f"unknown format {fmt!r}: {', '.join(OUTPUT_FORMATS)}")
        base = self.path_base(context)
        path = resolve_target(str(arguments["path"]), base) if arguments.get("path") else None
        paths = [resolve_target(p, base) for p in path_list(arguments.get("paths"))]
        if sum(bool(x) for x in (path, paths, arguments.get("colours"))) != 1:
            return ToolResult.failure("give exactly one source: path, paths or colours")
        if len(paths) > MAX_INPUTS:
            return ToolResult.failure(f"at most {MAX_INPUTS} source files")
        for source in ([path] if path else paths):
            if not source.is_file():
                return ToolResult.failure(f"file not found: {source}")
        stem = _stem(str(arguments.get("filename") or (path.stem if path else paths[0].stem if paths else "palette")))
        outputs = context.workspace / "outputs"
        await context.status(msg("Converting {name}", name=stem))
        job = _Job(arguments, context, fmt, stem, outputs)
        try:
            if arguments.get("colours"):
                await job.palette_from_colours()
            elif paths:
                await job.from_images(paths)
            else:
                await job.from_file(path)
        except (GraphicsError, OSError, ValueError, MemoryError) as exc:
            return ToolResult.failure(f"not converted: {exc}")
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(job.lines), services.settings.agent.max_tool_output_chars),
                          files=job.files)


class _Job:
    """One convert_graphic call: the sources read, the results written (lines + files)."""

    def __init__(self, arguments: dict, context: ToolContext, fmt: str, stem: str, outputs: Path):
        self.arguments = arguments
        self.context = context
        self.fmt = fmt
        self.stem = stem
        self.outputs = outputs
        self.settings = graphics_settings(context)
        self.lines: list[str] = []
        self.files: list[Path] = []
        self.max_px = int(arguments.get("max_px") or 0)

    def target(self, suffix: str, stem: str | None = None) -> Path:
        path = free_target(self.outputs, stem or self.stem, suffix)
        self.files.append(path)
        return path

    def fit(self, image):
        from PIL import Image

        if self.max_px and max(image.size) > self.max_px:
            image = image.copy()
            image.thumbnail((self.max_px, self.max_px), Image.Resampling.LANCZOS)
        return image

    def frame_index(self) -> int:
        return max(0, int(self.arguments.get("frame") or 1) - 1)

    def durations(self, default_ms: int = 100) -> int:
        fps = self.arguments.get("fps")
        return max(10, int(round(1000 / float(fps)))) if fps else default_ms

    # -- writers ------------------------------------------------------------- #

    async def save_image(self, image, note: str) -> None:
        from engine.formats.graphics import GraphicsError
        from engine.formats.graphics.animation import jxl_available

        fmt = self.fmt if self.fmt != "sample" else "png"
        if fmt not in IMAGE_FORMATS:
            raise GraphicsError(f"format {self.fmt} does not apply to this source")
        if fmt == "jxl" and not jxl_available():
            raise GraphicsError("JPEG XL needs pillow-jxl-plugin in CarlEgid's Python (not installed)")
        image = self.fit(image)
        target = self.target(SUFFIXES[fmt])

        def write():
            if fmt == "jxl":
                import pillow_jxl  # noqa: F401
                image.save(target, "JXL", quality=90)
            elif fmt == "jpeg":
                image.convert("RGB").save(target, "JPEG", quality=92)
            elif fmt == "png":
                image.save(target, "PNG")
            else:
                image.save(target, fmt.upper())

        await asyncio.to_thread(write)
        self.lines.append(f"Saved {target} ({image.width}x{image.height}, {note}).")

    async def save_animation(self, images: list, durations, note: str) -> None:
        from engine.formats.graphics.animation import write_animation

        fmt = "webp" if self.fmt == "webp" else self.fmt
        target = self.target(SUFFIXES.get(fmt, ".webp") if fmt != "apng" else ".png")
        loop = int(self.arguments.get("loop") or 0)
        await asyncio.to_thread(write_animation, images, target, fmt, durations, loop, self.max_px or None)
        self.lines.append(f"Saved {target} ({len(images)} frames, {fmt.upper()}, "
                          f"{'loops forever' if loop == 0 else f'repeats {loop} times'}, {note}).")

    async def save_frames(self, images: list, labels: list[str], what: str) -> None:
        self.lines.append(f"{len(images)} {what} saved as PNG:")
        for image, label in zip(images, labels):
            target = self.target(".png", f"{self.stem}_{_stem(label)[:50]}")
            await asyncio.to_thread(self.fit(image).save, target, "PNG")
            self.lines.append(f"  - {target.name} ({image.width}x{image.height})")

    async def save_palette(self, palette) -> None:
        from engine.formats.graphics import GraphicsError
        from engine.formats.graphics.palettes import hex_of, swatch_image, write_palette

        if self.fmt in IMAGE_FORMATS:
            await self.save_image(swatch_image(palette), "the palette's swatches")
            return
        if self.fmt not in ("gpl", "ase", "aco"):
            raise GraphicsError("a palette converts to gpl, ase, aco or an image (png...)")
        target = self.target(SUFFIXES[self.fmt])
        target.write_bytes(write_palette(palette, self.fmt))
        self.lines.append(f"Saved {target} ({len(palette.swatches)} colours: "
                          + " ".join(hex_of(s.rgb) for s in palette.swatches[:16])
                          + (" ..." if len(palette.swatches) > 16 else "") + ").")

    async def save_layered(self, layers: list, width: int, height: int, note: str, plan=None) -> None:
        """plan: an XCF's KritaPlan (engine/formats/graphics/xcf_krita.py): document space, GIMP's merged image."""
        from engine.formats.graphics.layered import write_kra, write_ora

        target = self.target(SUFFIXES[self.fmt])
        merged = plan.merged if plan is not None else None
        if self.fmt == "ora":
            await asyncio.to_thread(write_ora, target, layers, width, height, merged)
        else:
            linear = bool(plan is not None and plan.linear)
            description = "; ".join(plan.notes) if plan is not None else ""
            await asyncio.to_thread(write_kra, target, layers, width, height, self.stem, linear, merged, description)
            if linear:
                note += "; a 16-bit linear-light document, where Krita composites like GIMP's 2.10+ modes"
        self.lines.append(f"Saved {target} ({'OpenRaster' if self.fmt == 'ora' else 'Krita'}, {width}x{height}, "
                          f"{len(layers)} layers, merged image included; {note}).")
        if plan is not None:
            self.lines += plan.notes

    async def save_icon(self, image) -> None:
        from engine.formats.graphics.icons import write_icon

        target = self.target(SUFFIXES[self.fmt])
        sizes = await asyncio.to_thread(write_icon, image, target, self.fmt, self.arguments.get("sizes"))
        self.lines.append(f"Saved {target} ({self.fmt.upper()}, sizes {', '.join(str(s) for s in sizes)}).")

    # -- sources ------------------------------------------------------------- #

    async def picture(self, path: Path):
        """(RGBA image, note) of any source the image outputs accept."""
        from PIL import Image

        from engine.formats.graphics import GraphicsError, graphic_family

        family = graphic_family(path)
        if family == "svg":
            import tempfile

            from engine.formats.graphics.svg import svg_bytes

            with tempfile.TemporaryDirectory(prefix="carlegid-svg-") as folder:
                rendered = await render_svg_file(await asyncio.to_thread(svg_bytes, path), Path(folder) / "s.png",
                                                 self.context)
                image = Image.open(rendered.path)
                image.load()
                return image.convert("RGBA"), f"drawn by {rendered.renderer}"
        if family in ("animation", "tiff", "jxl"):
            from engine.formats.graphics.animation import frames

            images = await asyncio.to_thread(frames, path, self.frame_index(), 1)
            return images[0], f"frame {self.frame_index() + 1}"
        if family is not None:
            from engine.formats.graphics.formats import preview

            return await asyncio.to_thread(preview, path, self.settings, agent_python(self.context),
                                           max(self.max_px, 2000))
        from engine.formats.photos import is_photo_file

        if is_photo_file(path):
            from engine.formats.photos.convert import preview_image

            return await asyncio.to_thread(preview_image, path)

        def open_plain():
            from engine.formats.graphics import check_pixels

            try:
                with Image.open(path) as image:
                    check_pixels(*image.size)
                    image.load()
                    return image.convert("RGBA")
            except (OSError, SyntaxError) as exc:
                raise GraphicsError(f"{path.name} is not an image CarlEgid can read: {exc}") from exc

        return await asyncio.to_thread(open_plain), "the image"

    async def from_images(self, paths: list[Path]) -> None:
        from engine.formats.graphics import GraphicsError
        from engine.formats.graphics.layered import Layer

        pictures = [(await self.picture(p))[0] for p in paths]
        names = self.arguments.get("names") or []
        if self.fmt in ("gif", "apng") or (self.fmt == "webp" and len(pictures) > 1):
            await self.save_animation(pictures, self.durations(), f"{len(pictures)} images")
        elif self.fmt in ("ora", "kra"):
            layers = [Layer(str(names[i]) if i < len(names) else p.stem, image=image)
                      for i, (p, image) in enumerate(zip(paths, pictures))]
            await self.save_layered(layers, None, None, "first image = top layer")
        elif self.fmt == "tiff" and len(pictures) > 1:
            from engine.formats.graphics.animation import write_pages

            target = self.target(".tif")
            await asyncio.to_thread(write_pages, [self.fit(p) for p in pictures], target)
            self.lines.append(f"Saved {target} ({len(pictures)} pages, Deflate compression).")
        elif self.fmt == "ico":
            from engine.formats.graphics.icons import write_icon

            target = self.target(".ico")
            largest = max(pictures, key=lambda p: p.width * p.height)
            sizes = await asyncio.to_thread(write_icon, largest, target, "ico",
                                            self.arguments.get("sizes") or sorted({min(256, p.width) for p in pictures}))
            self.lines.append(f"Saved {target} (sizes {', '.join(str(s) for s in sizes)}, from the largest image).")
        elif len(pictures) == 1:
            await self.from_picture(pictures[0], "the image", paths[0])
        else:
            raise GraphicsError(f"several images make gif, apng, webp, ora, kra, tiff or ico, not {self.fmt}")

    async def from_picture(self, image, note: str, path: Path) -> None:
        """Outputs made from one picture: images, icons, a palette of its colours, a one-layer file."""
        from engine.formats.graphics.layered import Layer

        if self.fmt in ("ico", "icns"):
            await self.save_icon(image)
        elif self.fmt in ("gpl", "ase", "aco"):
            from engine.formats.graphics.palettes import palette_from_image

            await self.save_palette(palette_from_image(image, int(self.arguments.get("count") or 16), path.stem))
        elif self.fmt in ("ora", "kra"):
            await self.save_layered([Layer(path.stem, image=image)], image.width, image.height, note)
        else:
            await self.save_image(image, note)

    async def palette_from_colours(self) -> None:
        from engine.formats.graphics import GraphicsError
        from engine.formats.graphics.palettes import palette_from_colours

        if self.fmt not in ("gpl", "ase", "aco") + IMAGE_FORMATS:
            raise GraphicsError("colours make a palette: gpl, ase, aco (or png swatches)")
        palette = palette_from_colours(list(self.arguments.get("colours") or []), self.stem,
                                       self.arguments.get("names"))
        await self.save_palette(palette)

    async def from_file(self, path: Path) -> None:
        from engine.formats.graphics import GraphicsError, graphic_family

        family = graphic_family(path)
        handler = {"layered": self.layered, "font": self.font, "palette": self.palette, "icon": self.icon,
                   "animation": self.animated, "tiff": self.animated, "jxl": self.animated, "lottie": self.lottie,
                   "vector": self.vector}.get(family)
        if handler is not None:
            await handler(path)
            return
        if self.fmt in ("frames", "layers", "pdf", "ttf", "sample", "psd"):
            raise GraphicsError(f"format {self.fmt} does not apply to {path.suffix or 'this file'}")
        image, note = await self.picture(path)
        if self.fmt in ("gif", "apng"):
            await self.save_animation([image], 100, "a single frame")
            return
        await self.from_picture(image, note, path)

    async def layered(self, path: Path) -> None:
        from engine.formats.graphics.formats import layered_composite
        from engine.formats.graphics.layered import read_layered

        engine = str(self.arguments.get("engine") or "auto").lower()
        if path.suffix.lower() == ".xcf" and engine != "builtin" and self.fmt in ("png", "jpeg", "tiff", "webp", "psd"):
            from engine.formats.graphics.xcf import find_gimp, gimp_export

            failure = "GIMP is not installed (or graphics.gimp is off)"
            if find_gimp(self.settings):
                target = free_target(self.outputs, self.stem, SUFFIXES[self.fmt])
                try:
                    program = await asyncio.to_thread(gimp_export, path, target, self.settings, self.fmt != "psd")
                except (GraphicsError, ValueError, OSError) as exc:      # ConversionFailed is a ValueError
                    failure = f"GIMP's export failed ({str(exc)[-300:]})"
                else:
                    self.files.append(target)
                    self.lines.append(f"Saved {target} (exported by {program}: GIMP's own rendering of every layer "
                                      "mode).")
                    if self.max_px:
                        self.lines.append("(max_px is not applied to GIMP's export.)")
                    return
            if engine == "gimp" or self.fmt == "psd":
                raise GraphicsError(failure)
            self.lines.append(f"{failure}: CarlEgid's own composite is used.")
        if self.fmt in ("layers", "frames", "ora", "kra"):
            image = await asyncio.to_thread(read_layered, path, True)
            layers = [layer for layer in image.layers if layer.kind != "group" and layer.image is not None]
            if self.fmt in ("ora", "kra"):
                for layer in layers:
                    layer.visible = layer.visible and not layer.hidden_by_group
                    layer.opacity *= layer.group_opacity
                    layer.hidden_by_group, layer.group_opacity = False, 1.0      # folded in: not counted twice
                plan = None
                if path.suffix.lower() == ".xcf":           # GIMP's modes the way Krita draws them (T44)
                    from engine.formats.graphics.xcf_krita import plan_for_krita

                    plan = await asyncio.to_thread(plan_for_krita, image.width, image.height, layers, self.fmt)
                await self.save_layered(layers, image.width, image.height,
                                        f"from {image.format}; groups flattened into their layers", plan)
            else:
                await self.save_frames([layer.image for layer in layers],
                                       [f"layer{n:02d}_{layer.name}" for n, layer in enumerate(layers, 1)], "layers")
                for layer in layers:
                    self.lines.append(f"  {layer.name}: at ({layer.x}, {layer.y}), {layer.blend}, "
                                      f"opacity {round(layer.opacity * 100)}%" + ("" if layer.visible else ", hidden"))
            self.lines += image.notes[:10]
            return
        image, note = await asyncio.to_thread(layered_composite, path)
        await self.from_picture(image, note, path)

    async def font(self, path: Path) -> None:
        from engine.formats.graphics import GraphicsError, fonts

        font = await asyncio.to_thread(fonts.read_font, path, agent_python(self.context))
        if self.fmt == "ttf":
            if not font.sfnt or font.kind == "sfnt":
                raise GraphicsError("ttf unpacks a WOFF / WOFF2 web font; this file is already TrueType / OpenType")
            cff = font.fonts and font.fonts[0].outlines.startswith("CFF")
            target = self.target(".otf" if cff else ".ttf")
            target.write_bytes(font.sfnt)
            self.lines.append(f"Saved {target} (the {font.kind.upper()} unpacked, {len(font.sfnt):,} bytes).")
            return
        if self.fmt not in ("sample",) + IMAGE_FORMATS:
            raise GraphicsError("a font converts to sample (a PNG sheet), png / jpeg / webp, or ttf (from WOFF)")
        sheet = await asyncio.to_thread(fonts.sample_sheet, font, self.frame_index(), str(self.arguments.get("text") or ""))
        await self.save_image(sheet, "sample sheet drawn in the font")

    async def palette(self, path: Path) -> None:
        from engine.formats.graphics.palettes import read_palette

        await self.save_palette(await asyncio.to_thread(read_palette, path))

    async def icon(self, path: Path) -> None:
        from engine.formats.graphics.icons import icon_images

        images = await asyncio.to_thread(icon_images, path)
        if self.fmt == "frames":
            await self.save_frames(images, [f"{i.width}x{i.height}" for i in images], "icon sizes")
        else:
            await self.from_picture(images[0], f"the largest size ({images[0].width}x{images[0].height})", path)

    async def animated(self, path: Path) -> None:
        from engine.formats.graphics.animation import frames, read_multi

        info = await asyncio.to_thread(read_multi, path)
        kind = "pages" if info.format == "TIFF" else "frames"
        if self.fmt == "frames":
            images = await asyncio.to_thread(frames, path)
            await self.save_frames(images, [f"{kind[:-1]}{i:03d}" for i in range(1, len(images) + 1)], kind)
        elif self.fmt in ("gif", "apng") or (self.fmt == "webp" and info.frame_count > 1):
            images = await asyncio.to_thread(frames, path)
            durations = [frame.duration_ms or 100 for frame in info.frames][:len(images)]
            if self.arguments.get("fps"):
                durations = self.durations()
            await self.save_animation(images, durations, f"from the {info.format}")
        else:
            image, note = await self.picture(path)
            await self.from_picture(image, f"{kind[:-1]} {self.frame_index() + 1} of {info.frame_count}", path)

    async def lottie(self, path: Path) -> None:
        from engine.formats.graphics import lottie

        movie = await asyncio.to_thread(lottie.read_lottie, path)
        size = self.max_px or 512
        if self.fmt in ("gif", "apng", "webp", "frames"):
            fps = float(self.arguments.get("fps") or min(movie.fps or 25, 25))
            count = max(1, int(round(movie.duration_s * fps))) if movie.duration_s else movie.frame_count
            numbers = lottie.frame_numbers(movie, count)
            images = await asyncio.to_thread(lambda: [lottie.render_frame(movie, n, size) for n in numbers])
            if self.fmt == "frames":
                await self.save_frames(images, [f"frame{n:07.2f}" for n in numbers], "frames")
            else:
                await self.save_animation(images, max(10, int(round(1000 / fps))),
                                          f"drawn by CarlEgid's Lottie renderer at {fps:g} fps")
        else:
            frame = movie.in_point + self.frame_index()
            image = await asyncio.to_thread(lottie.render_frame, movie, frame, size)
            await self.from_picture(image, f"frame {frame:g} drawn by CarlEgid's Lottie renderer", path)
        missing = lottie.unsupported(movie)
        if missing:
            self.lines.append("Not drawn: " + ", ".join(missing))

    async def vector(self, path: Path) -> None:
        from engine.formats.graphics import GraphicsError, vector

        if self.fmt == "pdf":
            data = await asyncio.to_thread(vector.pdf_bytes, path)
            target = self.target(".pdf")
            target.write_bytes(data)
            self.lines.append(f"Saved {target} (the PDF inside the Illustrator file, {len(data):,} bytes).")
            return
        if self.fmt in ("frames", "layers", "ttf", "sample"):
            raise GraphicsError(f"format {self.fmt} does not apply to {path.suffix}")
        image, note = await asyncio.to_thread(vector.render, path, self.frame_index() + 1, self.max_px or 2000,
                                              self.settings)
        await self.from_picture(image, note, path)
