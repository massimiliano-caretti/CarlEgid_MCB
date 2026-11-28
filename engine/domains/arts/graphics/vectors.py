"""
Vector work on SVG: raster -> SVG tracing, optimisation and recolouring. Every SVG written here goes through the
sanitiser of engine/formats/graphics/svg/sanitize.py first (no scripts, no external references).

Tracing (the best free tracer for the job, chosen at run time and named in the result):
- colour artwork: vtracer (Python binding, MIT; stacked colour regions, spline curves);
- black-and-white line art, lettering, signatures: potrace (GPL; the reference for smooth monochrome curves),
  else vtracer in binary mode.

Optimisation: Scour when installed (the result says so); otherwise CarlEgid's own conservative pass — editor
metadata (Inkscape / Sodipodi / Illustrator namespaces, <metadata>), comments and empty groups removed, numbers in
geometry rounded to `precision` decimals. Both are checked by drawing the original and the result with the built-in
rasterizer and measuring the mean pixel difference.

Recolouring: every solid paint (attributes, inline styles, <style> sheets) mapped by a function: one colour (mono),
white (reverse, for dark backgrounds), the grey of equal luminance (greyscale), or an explicit mapping whose keys
match within a CIEDE2000 tolerance.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path
from typing import Callable
from xml.etree import ElementTree

from engine.domains.arts.graphics import DesignError, colour

EDITOR_NAMESPACES = ("inkscape.org", "sodipodi", "ns.adobe.com", "purl.org/dc", "creativecommons.org/ns",
                     "www.w3.org/1999/02/22-rdf-syntax-ns", "sketch", "figma", "serif.com", "vectornator")
GEOMETRY_ATTRIBUTES = ("d", "points", "x", "y", "width", "height", "cx", "cy", "r", "rx", "ry", "x1", "y1", "x2", "y2",
                       "transform", "stroke-width", "viewBox", "offset", "font-size")
NUMBER = re.compile(r"-?(?:\d+\.\d+|\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")
PAINT_ATTRIBUTES = ("fill", "stroke", "stop-color", "color", "flood-color", "lighting-color")
CSS_PAINT = re.compile(r"((?:fill|stroke|stop-color|color|flood-color)\s*:\s*)([^;}\"]+)", re.IGNORECASE)
RECOLOUR_MODES = ("mono", "reverse", "greyscale", "map")


def _serialise(root) -> str:
    from engine.formats.graphics.svg import SVG_NS, XLINK_NS, sanitize_tree

    sanitize_tree(root)
    ElementTree.register_namespace("inkscape", "http://www.inkscape.org/namespaces/inkscape")
    ElementTree.register_namespace("sodipodi", "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd")
    ElementTree.register_namespace("", SVG_NS)
    ElementTree.register_namespace("xlink", XLINK_NS)
    return ElementTree.tostring(root, encoding="unicode")


def _parse(data: bytes | str):
    from engine.formats.graphics import GraphicsError
    from engine.formats.graphics.svg import parse_svg

    try:
        return parse_svg(data)
    except GraphicsError as exc:
        raise DesignError(str(exc)) from exc


def difference(first: bytes | str, second: bytes | str, size: int = 256) -> float:
    """Mean absolute RGBA difference (0-255) of two SVGs drawn by the built-in rasterizer at the same size."""
    import numpy as np

    from engine.formats.graphics.svg import natural_size, rasterize

    width, height = natural_size(_parse(first))
    factor = size / max(width, height, 1e-6)
    w, h = max(1, round(width * factor)), max(1, round(height * factor))
    a, _ = rasterize(first, w, h, None)
    b, _ = rasterize(second, w, h, None)
    return float(np.abs(np.asarray(a, dtype=np.int16) - np.asarray(b, dtype=np.int16)).mean())


# --------------------------------------------------------------------------- #
# Optimisation
# --------------------------------------------------------------------------- #

def _editor(name: str) -> bool:
    return name.startswith("{") and any(ns in name.split("}")[0] for ns in EDITOR_NAMESPACES)


def optimise_builtin(data: bytes | str, precision: int = 3) -> tuple[str, dict]:
    from engine.formats.graphics.svg import local

    precision = max(0, min(8, int(precision)))
    root = _parse(data)
    removed = {"elements": 0, "attributes": 0, "empty_groups": 0}
    for parent in list(root.iter()):
        for child in list(parent):
            if not isinstance(child.tag, str) or _editor(child.tag) or local(child.tag) == "metadata":
                parent.remove(child)
                removed["elements"] += 1
    for element in root.iter():
        for attribute in list(element.attrib):
            if _editor(attribute):
                del element.attrib[attribute]
                removed["attributes"] += 1
            elif local(attribute) in GEOMETRY_ATTRIBUTES:
                # arc flags may be written together ("a5 5 0 011 10"): a number-wise rounding merges them, so
                # a path with arcs keeps its numbers (review 2026-10-29)
                if local(attribute) == "d" and re.search(r"[aA]", element.get(attribute)):
                    continue
                element.set(attribute, _round_numbers(element.get(attribute), precision))
    changed = True
    while changed:
        changed = False
        for parent in list(root.iter()):
            for child in list(parent):
                if local(child.tag) == "g" and len(child) == 0 and not (child.text or "").strip():
                    parent.remove(child)
                    removed["empty_groups"] += 1
                    changed = True
    return _serialise(root), removed


def _round_numbers(text: str, precision: int) -> str:
    def shorten(match):
        value = float(match.group(0))
        rounded = f"{value:.{precision}f}".rstrip("0").rstrip(".") if precision else str(int(round(value)))
        return "0" if rounded in ("-0", "") else rounded

    return NUMBER.sub(shorten, text)


def optimise_with_scour(source: Path, program: str, precision: int = 5) -> str:
    from engine.formats.common.programs import ConversionFailed, run_program

    with tempfile.TemporaryDirectory(prefix="carlegid-scour-") as folder:
        work = Path(folder)
        local_source = work / "in.svg"
        shutil.copyfile(source, local_source)
        target = work / "out.svg"
        try:
            run_program([program, "-i", str(local_source), "-o", str(target), "--enable-viewboxing",
                         "--enable-id-stripping", "--shorten-ids", "--remove-metadata", "--strip-xml-prolog",
                         f"--set-precision={max(3, int(precision))}"], work, timeout_s=120, readable=[work])
        except ConversionFailed as exc:
            raise DesignError(f"Scour failed: {exc}") from exc
        text = target.read_text(encoding="utf-8")
    return _serialise(_parse(text))


# --------------------------------------------------------------------------- #
# Recolouring
# --------------------------------------------------------------------------- #

def _replace_paint(value: str, change: Callable[[tuple], tuple]) -> str:
    text = value.strip()
    if text.lower() in ("none", "transparent", "currentcolor", "inherit") or text.lower().startswith(("url(", "var(")):
        return value
    try:
        rgb = colour.parse(text.split("!")[0].strip())
    except DesignError:
        return value
    return colour.hex_of(change(rgb))


def recolour(data: bytes | str, mode: str, target=None, mapping: dict | None = None,
             tolerance: float = 3.0) -> tuple[str, dict]:
    """(recoloured SVG, {colours changed: count})."""
    from engine.formats.graphics.svg import local

    if mode not in RECOLOUR_MODES:
        raise DesignError(f"mode: one of {', '.join(RECOLOUR_MODES)}")
    counts: dict[str, int] = {}
    if mode == "mono":
        fixed = colour.parse(target or "#000000")

        def change(rgb):
            return fixed
    elif mode == "reverse":
        fixed = colour.parse(target or "#FFFFFF")

        def change(rgb):
            return fixed
    elif mode == "greyscale":
        def change(rgb):
            grey = colour.from_linear(colour.relative_luminance(rgb))
            return grey, grey, grey
    else:
        if not mapping:
            raise DesignError("mapping: {\"#from\": \"#to\", ...}")
        pairs = [(colour.parse(source), colour.parse(goal)) for source, goal in mapping.items()]

        def change(rgb):
            best = min(pairs, key=lambda pair: colour.delta_e_2000(rgb, pair[0]))
            return best[1] if colour.delta_e_2000(rgb, best[0]) <= tolerance else rgb

    def counted(rgb):
        new = change(rgb)
        if tuple(new) != tuple(rgb):
            key = f"{colour.hex_of(rgb)} -> {colour.hex_of(new)}"
            counts[key] = counts.get(key, 0) + 1
        return new

    def css(text: str) -> str:
        return CSS_PAINT.sub(lambda m: m.group(1) + _replace_paint(m.group(2), counted), text)

    root = _parse(data)
    for element in root.iter():
        for name in PAINT_ATTRIBUTES:
            if element.get(name) is not None:
                element.set(name, _replace_paint(element.get(name), counted))
        if element.get("style"):
            element.set("style", css(element.get("style")))
        if local(element.tag) == "style" and element.text:
            element.text = css(element.text)
    if mode in ("mono", "reverse"):
        # shapes without any paint are drawn black by default: give the root the target fill
        if root.get("fill") is None:
            root.set("fill", colour.hex_of(fixed))
    return _serialise(root), counts


# --------------------------------------------------------------------------- #
# Tracing
# --------------------------------------------------------------------------- #

def trace_vtracer(image, mode: str = "color", detail: int = 6, speckle: int = 4) -> str:
    """SVG text traced by vtracer's Python binding (colour or binary)."""
    import vtracer

    with tempfile.TemporaryDirectory(prefix="carlegid-vtracer-") as folder:
        source = Path(folder) / "in.png"
        target = Path(folder) / "out.svg"
        image.convert("RGBA").save(source, "PNG")
        vtracer.convert_image_to_svg_py(str(source), str(target), colormode="binary" if mode == "mono" else "color",
                                        hierarchical="stacked", mode="spline", filter_speckle=int(speckle),
                                        color_precision=max(1, min(8, int(detail))), layer_difference=16,
                                        corner_threshold=60, length_threshold=4.0, max_iterations=10,
                                        splice_threshold=45, path_precision=3)
        return target.read_text(encoding="utf-8")


def trace_potrace(image, program: str, threshold: int = 128, speckle: int = 2) -> str:
    """SVG text traced by potrace from the picture thresholded to black and white (dark / opaque = ink)."""
    from PIL import Image

    from engine.formats.common.programs import ConversionFailed, run_program

    rgba = image.convert("RGBA")
    white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    white.alpha_composite(rgba)
    bitmap = white.convert("L").point(lambda v: 0 if v < int(threshold) else 255).convert("1")
    with tempfile.TemporaryDirectory(prefix="carlegid-potrace-") as folder:
        work = Path(folder)
        source, target = work / "in.bmp", work / "out.svg"
        bitmap.save(source, "BMP")
        try:
            run_program([program, str(source), "-s", "-o", str(target), "--turdsize", str(int(speckle)),
                         "--alphamax", "1", "--opttolerance", "0.2"], work, timeout_s=180, readable=[work])
        except ConversionFailed as exc:
            raise DesignError(f"potrace failed: {exc}") from exc
        return target.read_text(encoding="utf-8")


def finish_trace(svg_text: str) -> tuple[str, dict]:
    """The traced SVG sanitised, with its path count and colours."""
    from engine.domains.arts.graphics.checks import svg_colours

    root = _parse(svg_text)
    paths = sum(1 for element in root.iter() if element.tag.endswith("path"))
    return _serialise(root), {"paths": paths, "colours": len(svg_colours(root))}
