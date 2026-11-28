"""
Charts of the Astronautics agent drawn with Pillow (no matplotlib in CarlEgid's process): a heat map with a colour
bar for porkchop plots (C3 / arrival v-infinity over departure date x flight time), the orbit seen in two
projections, and ground tracks on the plain map preview of engine/formats/geodata/render.py. Line charts use the shared
engine/domains/science/chemistry/plots.py chart(). Files are always NEW (engine/formats/scientific_files/plot.py unique_output).
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from engine.formats.scientific_files.plot import AXIS, _font, _label, nice_ticks, unique_output

LEFT, RIGHT, TOP, BOTTOM = 110, 150, 60, 80


def _colour(share: float) -> tuple[int, int, int]:
    """Perceptually ordered ramp (dark blue -> teal -> yellow), share 0..1."""
    stops = ((0.0, (40, 30, 110)), (0.35, (30, 120, 160)), (0.7, (90, 190, 110)), (1.0, (250, 230, 60)))
    share = min(1.0, max(0.0, share))
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if share <= b:
            t = (share - a) / (b - a)
            return tuple(int(round(x + (y - x) * t)) for x, y in zip(ca, cb))
    return stops[-1][1]


def heatmap(z: np.ndarray, xs: np.ndarray, ys: np.ndarray, folder: Path, stem: str, title: str, xlabel: str,
            ylabel: str, unit: str, cap: float | None = None, mark: tuple[float, float] | None = None,
            width: int = 1300, height: int = 820) -> Path:
    """z[j, i] over xs[i], ys[j]; values above `cap` (and NaN) drawn white; `mark` = (x, y) of the optimum."""
    values = np.array(z, dtype=float)
    finite = values[np.isfinite(values)]
    if not finite.size:
        raise ValueError("nothing to plot")
    low = float(finite.min())
    high = float(min(cap, finite.max())) if cap else float(np.percentile(finite, 90))
    if high <= low:
        high = low + 1
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    font, small = _font(16), _font(13)
    pw, ph = width - LEFT - RIGHT, height - TOP - BOTTOM
    nx, ny = len(xs), len(ys)
    cw, ch = pw / nx, ph / ny
    for j in range(ny):
        for i in range(nx):
            v = values[j, i]
            if not math.isfinite(v) or v > high:
                continue
            x0, y0 = LEFT + i * cw, TOP + ph - (j + 1) * ch
            draw.rectangle([x0, y0, x0 + cw + 1, y0 + ch + 1], fill=_colour((v - low) / (high - low)))
    draw.rectangle([LEFT, TOP, LEFT + pw, TOP + ph], outline=AXIS)

    def px(value: float) -> float:
        return LEFT + (value - xs[0]) / (xs[-1] - xs[0]) * pw if xs[-1] != xs[0] else LEFT

    def py(value: float) -> float:
        return TOP + ph - (value - ys[0]) / (ys[-1] - ys[0]) * ph if ys[-1] != ys[0] else TOP + ph

    for tick in nice_ticks(float(xs[0]), float(xs[-1]), 8):
        draw.line([(px(tick), TOP + ph), (px(tick), TOP + ph + 6)], fill=AXIS)
        draw.text((px(tick), TOP + ph + 10), _label(tick), fill=AXIS, font=small, anchor="mt")
    for tick in nice_ticks(float(ys[0]), float(ys[-1]), 8):
        draw.line([(LEFT - 6, py(tick)), (LEFT, py(tick))], fill=AXIS)
        draw.text((LEFT - 10, py(tick)), _label(tick), fill=AXIS, font=small, anchor="rm")
    if mark is not None:
        mx, my = px(mark[0]), py(mark[1])
        draw.ellipse([mx - 7, my - 7, mx + 7, my + 7], outline=(220, 30, 30), width=3)
    # colour bar
    bx = LEFT + pw + 40
    for k in range(ph):
        share = 1 - k / ph
        draw.line([(bx, TOP + k), (bx + 24, TOP + k)], fill=_colour(share))
    draw.rectangle([bx, TOP, bx + 24, TOP + ph], outline=AXIS)
    for tick in nice_ticks(low, high, 6):
        y = TOP + ph - (tick - low) / (high - low) * ph
        draw.text((bx + 30, y), _label(tick), fill=AXIS, font=small, anchor="lm")
    draw.text((bx, TOP - 20), unit, fill=AXIS, font=small)
    draw.text((LEFT, 18), title[:140], fill=AXIS, font=font)
    draw.text((LEFT + pw / 2, height - 24), xlabel, fill=AXIS, font=font, anchor="mm")
    draw.text((16, TOP + ph / 2), ylabel, fill=AXIS, font=font, anchor="lm")
    target = unique_output(folder, stem, ".png")
    image.save(target)
    return target
