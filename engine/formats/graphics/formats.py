"""
One entry point of the graphics formats for the rest of CarlEgid.

  describe()          the full text of inspect_file / summarize_document
  short_description() one line (the note saved with an uploaded file)
  preview()           (PIL image, note): what inspect_file attaches — the composite of a layered file, a font's
                      sample sheet, a palette's swatches, an icon's sizes, the frames / pages of an animation or a
                      TIFF (contact sheet), Lottie frames, the drawing of an .ai / EPS. SVG is drawn asynchronously
                      by svg.render_png (the headless browser), so it is not here.
`python` is the agent's interpreter (WOFF2 tables are read by fontTools there); without it a WOFF2 shows its header.
"""

from __future__ import annotations

from pathlib import Path

from engine.formats.graphics import GraphicsError, graphic_family, guarded, limits

LOTTIE_SHEET_FRAMES = 12


@guarded
def describe(path: Path, python=None) -> str:
    family = graphic_family(path)
    if family == "svg":
        from engine.formats.graphics import svg

        return svg.describe(path)
    if family == "layered":
        return describe_layered(path)
    if family == "font":
        from engine.formats.graphics import fonts

        return fonts.describe(path, fonts.read_font(path, python))
    if family == "palette":
        from engine.formats.graphics import palettes

        return palettes.describe(path, palettes.read_palette(path))
    if family == "icon":
        from engine.formats.graphics import icons

        return icons.describe(path, icons.read_icon(path))
    if family in ("animation", "tiff", "jxl"):
        from engine.formats.graphics import animation

        return animation.describe(path, animation.read_multi(path))
    if family == "lottie":
        from engine.formats.graphics import lottie

        return lottie.describe(path, lottie.read_lottie(path))
    if family == "vector":
        from engine.formats.graphics import vector

        return vector.describe(path, vector.read_vector(path))
    raise GraphicsError("not a graphics format handled here")


def describe_layered(path: Path) -> str:
    from engine.formats.graphics.layered import read_layered

    image = read_layered(path, load_pixels=False)
    info = ", ".join(f"{k} {v}" for k, v in image.info.items() if v not in ("", None, False))
    lines = [f"{image.format} file {Path(path).name}: {image.width}x{image.height} pixels, "
             f"{len(image.pixel_layers)} layers, {len(image.layers) - len(image.pixel_layers)} groups"
             + (f" ({info})" if info else "") + "."]
    if image.layers:
        lines.append("Layers (top first):")
    for layer in image.layers[:300]:
        parts = [layer.kind]
        if layer.kind != "group" and (layer.width or layer.height):
            parts.append(f"{layer.width}x{layer.height} at ({layer.x}, {layer.y})")
        parts.append(layer.blend + (" (legacy)" if layer.extra.get("legacy mode") else ""))     # GIMP's names
        parts.append(f"opacity {round(layer.opacity * 100)}%")
        if not layer.visible:
            parts.append("hidden")
        for key in ("masks", "mask"):
            if layer.extra.get(key):
                parts.append("mask" if key == "mask" else f"masks: {', '.join(layer.extra[key])}")
        if layer.extra.get("colorspace") and layer.extra["colorspace"] != image.info.get("colour space"):
            parts.append(layer.extra["colorspace"])
        lines.append(f"{'  ' * (layer.depth + 1)}- {layer.name or '(unnamed)'}: {', '.join(parts)}")
    if len(image.layers) > 300:
        lines.append(f"  ... {len(image.layers) - 300} more")
    merged = "a merged image is stored" if image.merged is not None else (
        "no merged image is stored (XCF never has one): CarlEgid composites the layers"
        if image.format == "GIMP XCF" else "no merged image is stored")
    lines.append(merged + ".")
    lines += image.notes[:10]
    return "\n".join(lines)


@guarded
def short_description(path: Path) -> str:
    family = graphic_family(path)
    if family == "layered":
        from engine.formats.graphics.layered import read_layered

        image = read_layered(path, load_pixels=False)
        return f"{image.format} {image.width}x{image.height}, {len(image.pixel_layers)} layers"
    module = {"svg": "svg", "font": "fonts", "palette": "palettes", "icon": "icons", "animation": "animation",
              "tiff": "animation", "jxl": "animation", "lottie": "lottie", "vector": "vector"}.get(family)
    if module is None:
        raise GraphicsError("not a graphics format handled here")
    import importlib

    return importlib.import_module(f"engine.formats.graphics.{module}").short_description(path)


@guarded
def preview(path: Path, settings=None, python=None, max_px: int = 1600):
    """(RGB(A) PIL image, note) for inspect_file (not SVG: see svg.render_png)."""
    family = graphic_family(path)
    if family == "layered":
        return layered_composite(path)
    if family == "font":
        from engine.formats.graphics import fonts

        font = fonts.read_font(path, python)
        return fonts.sample_sheet(font), "sample sheet drawn in the font"
    if family == "palette":
        from engine.formats.graphics import palettes

        return palettes.swatch_image(palettes.read_palette(path)), "the palette's swatches"
    if family == "icon":
        from engine.formats.graphics import animation, icons

        images = icons.icon_images(path)
        return animation.contact_sheet(images, [f"{i.width}x{i.height}" for i in images], cell=160), \
            "every size of the icon"
    if family in ("animation", "tiff", "jxl"):
        from engine.formats.graphics import animation

        info = animation.read_multi(path)
        if info.frame_count <= 1:
            return animation.frames(path, 0, 1)[0], f"the {info.format} image"
        kind = "page" if info.format == "TIFF" else "frame"
        # Only the frames the sheet shows are decoded (all of them could be gigabytes of pixels)
        shown = animation.sheet_indices(min(info.frame_count, limits().max_frames))
        images = animation.frames_at(path, shown)
        return animation.contact_sheet(images, [f"{kind} {i + 1}" for i in shown]), \
            f"contact sheet of the {kind}s"
    if family == "lottie":
        from engine.formats.graphics import animation, lottie

        movie = lottie.read_lottie(path)
        numbers = lottie.frame_numbers(movie, LOTTIE_SHEET_FRAMES)
        images = [lottie.render_frame(movie, n, 480) for n in numbers]
        return animation.contact_sheet(images, [f"frame {n:g}" for n in numbers]), \
            "frames drawn by CarlEgid's Lottie renderer (shapes, solids, transforms)"
    if family == "vector":
        from engine.formats.graphics import vector

        return vector.render(path, 1, max_px, settings)
    raise GraphicsError("no preview for this format here")


def layered_composite(path: Path):
    """(RGBA image, note) of a .kra / .ora (stored merged image, else composited) or .xcf (composited)."""
    from engine.formats.graphics.layered import composite_image, read_layered

    if Path(path).suffix.lower() == ".xcf":
        from engine.formats.graphics.xcf import xcf_composite

        return xcf_composite(read_layered(path, load_pixels=True))
    image = read_layered(path, load_pixels=False)          # the stored merged image needs no layer decoding
    return composite_image(image if image.merged is not None else read_layered(path, load_pixels=True))
