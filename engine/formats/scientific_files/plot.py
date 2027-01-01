"""
Previews of the scientific readers, drawn with Pillow (no plotting library needed):

  line_plot    a spectrum / 1-D signal with axes, "nice" ticks, labels and numbered peak markers; the x axis may run
               from high to low (infrared wavenumbers are drawn decreasing left to right, as is standard); dense
               data is drawn as a min / max envelope per pixel column so narrow peaks survive
  save_image   an 8-bit grey or RGB numpy array saved as PNG, the longer side bounded
Files go to a folder given by the caller (the chat's outputs folder) under a name that never replaces a file.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from engine.storage import output_names

LEFT, RIGHT, TOP, BOTTOM = 90, 30, 46, 64
LINE = (31, 90, 160)
AXIS = (40, 40, 40)
GRID = (225, 225, 225)
MARK = (200, 60, 30)


def unique_output(folder: Path, stem: str, suffix: str) -> Path:
    """folder/stem.suffix, or stem_2, stem_3... so that no existing file is replaced."""
    return output_names.unique_output(folder, stem, suffix, fallback="preview", limit=80)


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                              # Pillow before 10.1
        return ImageFont.load_default()


def nice_ticks(low: float, high: float, count: int = 8) -> list[float]:
    if not (math.isfinite(low) and math.isfinite(high)) or high <= low:
        return [low]
    raw = (high - low) / max(1, count)
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    first = math.ceil(low / step) * step
    ticks = []
    value = first
    while value <= high + step * 1e-9 and len(ticks) < 50:
        ticks.append(round(value, 10))
        value += step
    return ticks


def _label(value: float) -> str:
    if value == 0:
        return "0"
    if abs(value) >= 1e5 or abs(value) < 1e-3:
        return f"{value:.2e}"
    return f"{value:.6g}"


def line_plot(x: np.ndarray, y: np.ndarray, target: Path, title: str = "", xlabel: str = "", ylabel: str = "",
              decreasing_x: bool = False, markers: list[tuple[float, float, str]] | None = None,
              width: int = 1400, height: int = 700) -> Path:
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    good = np.isfinite(x) & np.isfinite(y)
    x, y = x[good], y[good]
    if x.size < 2:
        raise ValueError("not enough finite points to plot")
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    font, small = _font(16), _font(13)
    x0, x1 = float(x.min()), float(x.max())
    y0, y1 = float(np.percentile(y, 0.1)), float(np.percentile(y, 99.9))
    if y1 <= y0:
        y0, y1 = y0 - 1, y1 + 1
    pad = (y1 - y0) * 0.06
    y0, y1 = y0 - pad, y1 + pad * (3 if markers else 1)
    plot_w, plot_h = width - LEFT - RIGHT, height - TOP - BOTTOM

    def px(value: float) -> float:
        share = (value - x0) / (x1 - x0) if x1 > x0 else 0.5
        return LEFT + (1 - share if decreasing_x else share) * plot_w

    def py(value: float) -> float:
        return TOP + (1 - (value - y0) / (y1 - y0)) * plot_h

    for tick in nice_ticks(x0, x1, 10):
        draw.line([(px(tick), TOP), (px(tick), TOP + plot_h)], fill=GRID)
        draw.text((px(tick), TOP + plot_h + 6), _label(tick), fill=AXIS, font=small, anchor="mt")
    for tick in nice_ticks(y0, y1, 6):
        draw.line([(LEFT, py(tick)), (LEFT + plot_w, py(tick))], fill=GRID)
        draw.text((LEFT - 8, py(tick)), _label(tick), fill=AXIS, font=small, anchor="rm")
    draw.rectangle([LEFT, TOP, LEFT + plot_w, TOP + plot_h], outline=AXIS)
    # one column per pixel: the min / max of the points falling in it (narrow peaks are not lost)
    columns = np.clip(((x - x0) / (x1 - x0 or 1) * (plot_w - 1)).astype(int), 0, plot_w - 1)
    order = np.argsort(columns, kind="stable")
    columns, values = columns[order], y[order]
    bounds = np.flatnonzero(np.diff(columns)) + 1
    starts = np.concatenate(([0], bounds))
    lows = np.minimum.reduceat(values, starts)
    highs = np.maximum.reduceat(values, starts)
    firsts = values[starts]
    cols = columns[starts]
    points = []
    for col, low, high, first in zip(cols, lows, highs, firsts):
        share = col / max(1, plot_w - 1)
        xp = LEFT + (1 - share if decreasing_x else share) * plot_w
        if high - low > 0 and (py(low) - py(high)) > 1:
            draw.line([(xp, py(low)), (xp, py(high))], fill=LINE)
        points.append((xp, py(first)))
    if len(points) > 1:
        draw.line(points, fill=LINE, width=2)
    for number, (mx, my, _text) in enumerate(markers or [], 1):
        draw.line([(px(mx), py(my) - 4), (px(mx), py(my) - 16)], fill=MARK, width=2)
        draw.text((px(mx), py(my) - 18), str(number), fill=MARK, font=small, anchor="mb")
    if title:
        draw.text((LEFT, 12), title[:140], fill=AXIS, font=font)
    if xlabel:
        draw.text((LEFT + plot_w / 2, height - 22), xlabel, fill=AXIS, font=font, anchor="mm")
    if ylabel:
        label = Image.new("RGBA", (plot_h, 24), (255, 255, 255, 0))
        ImageDraw.Draw(label).text((plot_h / 2, 12), ylabel, fill=AXIS, font=font, anchor="mm")
        image.paste(label.rotate(90, expand=True), (8, TOP), label.rotate(90, expand=True))
    image.save(target, "PNG", optimize=True)
    return target


def save_image(pixels: np.ndarray, target: Path, max_px: int = 1600) -> Path:
    array = np.asarray(pixels)
    if array.dtype != np.uint8:
        array = np.clip(array, 0, 255).astype(np.uint8)
    image = Image.fromarray(array)
    if max(image.size) > max_px:
        image.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
    image.save(target, "PNG", optimize=True)
    return target
