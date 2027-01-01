"""A set of fabrication files: the PNG preview of the layers, reading and describing any file."""

from __future__ import annotations

import math
from pathlib import Path

from engine.formats.cad.render import BoundingBox, Plot, padded

from engine.formats.cad.gerber.detection import GerberError, MAX_FILE_BYTES, detect
from engine.formats.cad.gerber.drill import DrillFile, describe_drill, read_excellon
from engine.formats.cad.gerber.photoplot import GerberLayer, describe_gerber, read_gerber


# --------------------------------------------------------------------------- #
# Previews
# --------------------------------------------------------------------------- #

FUNCTION_COLOURS = (("Copper, top", "#c83434"), ("Copper, L1", "#c83434"), ("Copper, bottom", "#3b6fd6"),
                    ("Bot", "#3b6fd6"), ("Copper", "#c2a000"), ("Legend", "#f1f3f5"), ("Soldermask", "#2f9e44"),
                    ("Solder mask", "#2f9e44"), ("Paste", "#adb5bd"), ("Profile", "#f2d22e"))


def layer_colour(layer: GerberLayer) -> str:
    for key, colour in FUNCTION_COLOURS:
        if key.lower() in layer.function.lower():
            return colour
    return "#e8590c"


def _plot_layer(plot: Plot, layer: GerberLayer, colour: str, background: str) -> None:
    f = layer.factor
    for shape in layer.shapes:
        paint = colour if shape[-1] else background
        if shape[0] == "line":
            points = [(x * f, y * f) for x, y in shape[1]]
            plot.line(points, paint, world_width=max(shape[2] * f, 0.02))
        elif shape[0] == "region":
            plot.polygon([(x * f, y * f) for x, y in shape[1]], fill=paint)
        else:
            _x, _y, aperture = shape[1] * f, shape[2] * f, shape[3]
            if aperture is None:
                continue
            p = [v * f for v in aperture.params]
            if aperture.template == "R" and len(p) >= 2:
                plot.rect(_x - p[0] / 2, _y - p[1] / 2, _x + p[0] / 2, _y + p[1] / 2, fill=paint)
            elif aperture.template == "O" and len(p) >= 2:
                if p[0] >= p[1]:
                    plot.line([(_x - (p[0] - p[1]) / 2, _y), (_x + (p[0] - p[1]) / 2, _y)], paint, world_width=p[1])
                else:
                    plot.line([(_x, _y - (p[1] - p[0]) / 2), (_x, _y + (p[1] - p[0]) / 2)], paint, world_width=p[0])
            elif aperture.template == "P" and len(p) >= 2:
                sides = max(3, min(12, int(aperture.params[1])))   # 3 to 12 vertices; count and degrees not scaled
                turn = math.radians(aperture.params[2] if len(p) > 2 else 0)   # by 25.4 for inch (review 2026-10-29)
                plot.polygon([(_x + p[0] / 2 * math.cos(turn + 2 * math.pi * k / sides),
                               _y + p[0] / 2 * math.sin(turn + 2 * math.pi * k / sides)) for k in range(sides)], fill=paint)
            else:
                plot.circle(_x, _y, max(aperture.size() * f, 0.05) / 2, fill=paint)


def _mm_box(layer: GerberLayer) -> BoundingBox:
    box = BoundingBox()
    if not layer.box.empty:
        box.add(layer.box.xmin * layer.factor, layer.box.ymin * layer.factor)
        box.add(layer.box.xmax * layer.factor, layer.box.ymax * layer.factor)
    return box


def render_set(layers: list[GerberLayer], drills: list[DrillFile], target: Path, width: int = 1200,
               title: str = "") -> Path:
    """One PNG of several layers over each other (outline on top, drills as holes)."""
    background = "#101418"
    box = BoundingBox()
    profile = [layer for layer in layers if "Profile" in layer.function]
    for layer in profile or layers:
        b = _mm_box(layer)
        if not b.empty:
            box.add(b.xmin, b.ymin)
            box.add(b.xmax, b.ymax)
    for drill in drills if not profile else []:
        if not drill.box.empty:
            box.add(drill.box.xmin, drill.box.ymin)
            box.add(drill.box.xmax, drill.box.ymax)
    size = box.size
    names = ", ".join([layer.name for layer in layers] + [d.name for d in drills])
    caption = (f"{size[0]:.2f} x {size[1]:.2f} mm. " if not box.empty else "") + \
        "Plotted by CarlEgid from the files, not a Gerber viewer: " + names
    plot = Plot(padded(box.tuple(), 0.04), width, title or "Gerber preview", caption[:180], y_up=True,
                background=background)
    def depth(layer: GerberLayer) -> int:              # bottom layers first, then top copper, legend, outline last
        function = layer.function.lower()
        if "profile" in function:
            return 4
        if "legend" in function:
            return 3
        return 0 if "bot" in function else 1

    order = sorted(layers, key=depth)
    for layer in order:
        _plot_layer(plot, layer, layer_colour(layer), background)
    for drill in drills:
        for x, y, diameter in drill.holes:
            plot.circle(x, y, max(diameter, 0.1) / 2, fill="#000000", outline="#d4a017")
        for x1, y1, x2, y2, diameter in drill.slots:
            plot.line([(x1, y1), (x2, y2)], "#000000", world_width=max(diameter, 0.1))
    return plot.save(target)


def read_any(path: Path, max_bytes: int = MAX_FILE_BYTES):
    kind = detect(path)
    if kind == "gerber":
        return read_gerber(path, max_bytes)
    if kind == "drill":
        return read_excellon(path, max_bytes)
    raise GerberError(f"{path.name} is not a Gerber or Excellon file")


def describe_any(item) -> str:
    return describe_gerber(item) if isinstance(item, GerberLayer) else describe_drill(item)


def short_description(path: Path, max_bytes: int = MAX_FILE_BYTES) -> str:
    item = read_any(path, max_bytes)
    if isinstance(item, DrillFile):
        return f"Excellon drill file: {len(item.holes)} holes, {len(item.slots)} slots, {len(item.tools)} tools"
    if item.rs274d:
        return "Gerber RS-274D (old format, apertures not inside)"
    width, height = item.size_mm()
    return f"Gerber layer ({item.function or 'function unknown'}): {width:.1f} x {height:.1f} mm, " \
           f"{len(item.apertures)} apertures"


def describe_set(paths: list[Path], max_bytes: int = MAX_FILE_BYTES):
    """(text, layers, drills) of a set of fabrication files (an unpacked Gerber zip)."""
    layers, drills, lines = [], [], []
    for path in paths:
        try:
            item = read_any(path, max_bytes)
        except (ValueError, OSError) as exc:            # GerberError, and any damage of one file of the set
            lines.append(f"- {path.name}: not read ({exc})")
            continue
        if isinstance(item, DrillFile):
            drills.append(item)
            lines.append(f"- {path.name}: drill, {len(item.holes)} holes, {len(item.tools)} tools")
        elif not item.rs274d:
            layers.append(item)
            width, height = item.size_mm()
            lines.append(f"- {path.name}: {item.function or 'function unknown'}, {width:.2f} x {height:.2f} mm")
    profile = [layer for layer in layers if "Profile" in layer.function]
    copper = [layer for layer in layers if layer.function.lower().startswith("copper")]
    head = [f"Gerber set: {len(layers)} layers ({len(copper)} copper), {len(drills)} drill files"]
    if profile:
        width, height = profile[0].board_size_mm()
        head.append(f"Board size (outline layer {profile[0].name}): {width:.2f} x {height:.2f} mm")
    elif layers:
        box = BoundingBox()
        for layer in layers:
            b = _mm_box(layer)
            if not b.empty:
                box.add(b.xmin, b.ymin)
                box.add(b.xmax, b.ymax)
        head.append(f"No outline layer: the layers together cover {box.size[0]:.2f} x {box.size[1]:.2f} mm")
    return "\n".join(head + lines), layers, drills
