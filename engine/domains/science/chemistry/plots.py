"""
Charts of the chemistry computations, drawn with Pillow (engine/formats/scientific_files/plot.py's axes, ticks and fonts; no plotting
library needed in the engine): several series per chart (speciation diagrams, titration curves with their end
points, calibration points with the fitted line), lines or points, a legend, optional vertical markers. Written into
the chat's outputs folder under a name that replaces nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

import numpy as np
from PIL import Image, ImageDraw

from engine.formats.scientific_files.plot import AXIS, BOTTOM, GRID, LEFT, RIGHT, TOP, _font, _label, nice_ticks, unique_output

COLOURS = ((31, 90, 160), (200, 60, 30), (40, 140, 70), (150, 70, 160), (220, 150, 20), (20, 150, 160),
           (120, 120, 120), (180, 40, 110))


def chart(series: Sequence[dict], folder: Path, stem: str, title: str = "", xlabel: str = "", ylabel: str = "",
          reverse_x: bool = False, vlines: Sequence[tuple[float, str]] = (), width: int = 1400,
          height: int = 760) -> Path:
    """series: [{"x", "y", "label", "style": "line" | "points"}]; vlines: [(x, label)]."""
    clean = []
    for item in series:
        x = np.asarray(item["x"], dtype=float)
        y = np.asarray(item["y"], dtype=float)
        good = np.isfinite(x) & np.isfinite(y)
        if good.sum():
            clean.append((x[good], y[good], str(item.get("label") or ""), item.get("style", "line")))
    if not clean:
        raise ValueError("nothing to plot")
    x0 = min(float(x.min()) for x, *_ in clean)
    x1 = max(float(x.max()) for x, *_ in clean)
    y0 = min(float(y.min()) for _, y, *_ in clean)
    y1 = max(float(y.max()) for _, y, *_ in clean)
    if x1 <= x0:
        x0, x1 = x0 - 1, x1 + 1
    if y1 <= y0:
        y0, y1 = y0 - 1, y1 + 1
    pad = (y1 - y0) * 0.06
    y0, y1 = y0 - pad, y1 + pad
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    font, small = _font(16), _font(13)
    legend_h = 22 * ((len(clean) + 3) // 4) if any(label for _, _, label, _ in clean) else 0
    plot_w, plot_h = width - LEFT - RIGHT, height - TOP - BOTTOM - legend_h

    def px(value: float) -> float:
        share = (value - x0) / (x1 - x0)
        return LEFT + (1 - share if reverse_x else share) * plot_w

    def py(value: float) -> float:
        return TOP + (1 - (value - y0) / (y1 - y0)) * plot_h

    for tick in nice_ticks(x0, x1, 10):
        draw.line([(px(tick), TOP), (px(tick), TOP + plot_h)], fill=GRID)
        draw.text((px(tick), TOP + plot_h + 6), _label(tick), fill=AXIS, font=small, anchor="mt")
    for tick in nice_ticks(y0, y1, 6):
        draw.line([(LEFT, py(tick)), (LEFT + plot_w, py(tick))], fill=GRID)
        draw.text((LEFT - 8, py(tick)), _label(tick), fill=AXIS, font=small, anchor="rm")
    draw.rectangle([LEFT, TOP, LEFT + plot_w, TOP + plot_h], outline=AXIS)
    for value, label in vlines:
        if x0 <= value <= x1:
            draw.line([(px(value), TOP), (px(value), TOP + plot_h)], fill=(200, 60, 30), width=1)
            draw.text((px(value) + 4, TOP + 4), label[:40], fill=(200, 60, 30), font=small)
    for number, (x, y, label, style) in enumerate(clean):
        colour = COLOURS[number % len(COLOURS)]
        order = np.argsort(x, kind="stable")
        points = [(px(a), py(b)) for a, b in zip(x[order], y[order])]
        if style == "points":
            for a, b in points:
                draw.ellipse([a - 4, b - 4, a + 4, b + 4], outline=colour, width=2)
        elif len(points) > 1:
            draw.line(points, fill=colour, width=2)
    if legend_h:
        for number, (_, _, label, _) in enumerate(clean):
            if not label:
                continue
            column, row = number % 4, number // 4
            lx, ly = LEFT + column * (plot_w / 4), TOP + plot_h + 34 + row * 22
            draw.rectangle([lx, ly + 4, lx + 18, ly + 12], fill=COLOURS[number % len(COLOURS)])
            draw.text((lx + 24, ly), label[:40], fill=AXIS, font=small)
    if title:
        draw.text((LEFT, 12), title[:140], fill=AXIS, font=font)
    if xlabel:
        draw.text((LEFT + plot_w / 2, height - 20), xlabel, fill=AXIS, font=font, anchor="mm")
    if ylabel:
        label = Image.new("RGBA", (plot_h, 24), (255, 255, 255, 0))
        ImageDraw.Draw(label).text((plot_h / 2, 12), ylabel, fill=AXIS, font=font, anchor="mm")
        rotated = label.rotate(90, expand=True)
        image.paste(rotated, (8, TOP), rotated)
    target = unique_output(folder, stem, ".png")
    image.save(target, "PNG", optimize=True)
    return target
