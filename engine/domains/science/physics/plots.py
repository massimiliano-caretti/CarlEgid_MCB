"""
Charts of the Physics agent, drawn with Pillow (engine/formats/scientific_files/plot.py's ticks and fonts; no plotting library in the
engine): data points WITH ERROR BARS (x and y), fitted or theory curves, and an optional residual panel under the
main one (normalised residuals with the +-1 / +-2 sigma bands), a legend, axis labels. Written into the chat's
outputs folder under a name that replaces nothing. Publication figures (matplotlib, gnuplot) are made with
run_python when those are installed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

import numpy as np
from PIL import Image, ImageDraw

from engine.domains.science.chemistry.plots import COLOURS
from engine.formats.scientific_files.plot import AXIS, GRID, _font, _label, nice_ticks, unique_output

LEFT, RIGHT, TOP = 96, 30, 46


def _range(values: list[np.ndarray], pad: float = 0.06) -> tuple[float, float]:
    finite = np.concatenate([v[np.isfinite(v)] for v in values if v.size]) if values else np.array([])
    if finite.size == 0:
        return 0.0, 1.0
    low, high = float(finite.min()), float(finite.max())
    if high <= low:
        low, high = low - 1, high + 1
    span = high - low
    return low - pad * span, high + pad * span


def _panel(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], x_range, y_range, series: Sequence[dict],
           small, xlabels: bool, bands: bool = False) -> None:
    left, top, right, bottom = box
    x0, x1 = x_range
    y0, y1 = y_range

    def px(v):
        return left + (v - x0) / (x1 - x0) * (right - left)

    def py(v):
        return bottom - (v - y0) / (y1 - y0) * (bottom - top)

    for tick in nice_ticks(x0, x1, 10):
        draw.line([(px(tick), top), (px(tick), bottom)], fill=GRID)
        if xlabels:
            draw.text((px(tick), bottom + 6), _label(tick), fill=AXIS, font=small, anchor="mt")
    for tick in nice_ticks(y0, y1, 6 if not bands else 4):
        draw.line([(left, py(tick)), (right, py(tick))], fill=GRID)
        draw.text((left - 8, py(tick)), _label(tick), fill=AXIS, font=small, anchor="rm")
    if bands:
        for level, colour in ((2, (240, 228, 200)), (1, (220, 235, 220))):
            if y0 < level and -level < y1:
                draw.rectangle([left, py(min(level, y1)), right, py(max(-level, y0))], fill=colour)
        draw.line([(left, py(0)), (right, py(0))], fill=AXIS)
    draw.rectangle([left, top, right, bottom], outline=AXIS)
    for number, item in enumerate(series):
        colour = COLOURS[item.get("colour", number) % len(COLOURS)]
        x, y = np.asarray(item["x"], float), np.asarray(item["y"], float)
        good = np.isfinite(x) & np.isfinite(y)
        if item.get("style") == "points":
            sy = np.broadcast_to(np.asarray(item.get("sy", 0.0), float), x.shape)
            sx = np.broadcast_to(np.asarray(item.get("sx", 0.0), float), x.shape)
            for a, b, ea, eb in zip(x[good], y[good], sx[good], sy[good]):
                if eb > 0:
                    draw.line([(px(a), py(b - eb)), (px(a), py(b + eb))], fill=colour, width=2)
                    draw.line([(px(a) - 4, py(b - eb)), (px(a) + 4, py(b - eb))], fill=colour, width=2)
                    draw.line([(px(a) - 4, py(b + eb)), (px(a) + 4, py(b + eb))], fill=colour, width=2)
                if ea > 0:
                    draw.line([(px(a - ea), py(b)), (px(a + ea), py(b))], fill=colour, width=2)
                draw.ellipse([px(a) - 4, py(b) - 4, px(a) + 4, py(b) + 4], fill="white", outline=colour, width=2)
        else:
            order = np.argsort(x[good], kind="stable")
            points = [(px(a), py(b)) for a, b in zip(x[good][order], y[good][order])]
            if len(points) > 1:
                draw.line(points, fill=colour, width=2)


def chart(series: Sequence[dict], folder: Path, stem: str, title: str = "", xlabel: str = "", ylabel: str = "",
          residuals: dict | None = None, width: int = 1400, height: int = 860) -> Path:
    """
    series: [{"x", "y", "label", "style": "points" | "line", "sy", "sx"}]; residuals: {"x", "r"} normalised
    residuals drawn under the main panel.
    """
    usable = [s for s in series if np.size(s.get("x")) and np.size(s.get("y"))]
    if not usable:
        raise ValueError("nothing to plot")
    xs = [np.asarray(s["x"], float) for s in usable]
    ys = []
    for s in usable:
        y = np.asarray(s["y"], float)
        sy = np.broadcast_to(np.asarray(s.get("sy", 0.0), float), y.shape)
        ys += [y - sy, y + sy]
    x_range, y_range = _range(xs, 0.03), _range(ys)
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    font, small = _font(16), _font(13)
    labelled = [s for s in usable if s.get("label")]
    legend_h = 22 * ((len(labelled) + 3) // 4) if labelled else 0
    bottom_space = 64 + legend_h
    right = width - RIGHT
    if residuals is not None:
        split = int((height - TOP - bottom_space) * 0.72)
        main = (LEFT, TOP, right, TOP + split - 10)
        lower = (LEFT, TOP + split + 6, right, height - bottom_space)
    else:
        main, lower = (LEFT, TOP, right, height - bottom_space), None
    _panel(draw, main, x_range, y_range, usable, small, xlabels=lower is None)
    if lower is not None:
        r = np.asarray(residuals["r"], float)
        span = max(3.0, float(np.nanmax(np.abs(r))) * 1.15 if r.size else 3.0)
        _panel(draw, lower, x_range, (-span, span), [{"x": residuals["x"], "y": r, "style": "points", "colour": 0}],
               small, xlabels=True, bands=True)
        draw.text((LEFT + 6, lower[1] + 4), "normalised residuals (bands: 1 and 2 sigma)", fill=AXIS, font=small)
    for number, item in enumerate(labelled):
        column, row = number % 4, number // 4
        lx, ly = LEFT + column * ((right - LEFT) / 4), height - legend_h - 26 + row * 22
        colour = COLOURS[usable.index(item) % len(COLOURS)]
        draw.rectangle([lx, ly + 4, lx + 18, ly + 12], fill=colour)
        draw.text((lx + 24, ly), str(item["label"])[:44], fill=AXIS, font=small)
    if title:
        draw.text((LEFT, 12), title[:140], fill=AXIS, font=font)
    if xlabel:
        draw.text((LEFT + (right - LEFT) / 2, height - legend_h - 46), xlabel, fill=AXIS, font=font, anchor="mm")
    if ylabel:
        label = Image.new("RGBA", (main[3] - main[1], 24), (255, 255, 255, 0))
        ImageDraw.Draw(label).text(((main[3] - main[1]) / 2, 12), ylabel, fill=AXIS, font=font, anchor="mm")
        rotated = label.rotate(90, expand=True)
        image.paste(rotated, (8, main[1]), rotated)
    target = unique_output(folder, stem, ".png")
    image.save(target, "PNG", optimize=True)
    return target
