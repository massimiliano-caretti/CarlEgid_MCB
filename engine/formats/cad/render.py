"""
Plotting of CAD drawings (Pillow for PNG, plain text for SVG): world coordinates in the file's units mapped onto an
image that keeps the aspect ratio. KiCad's Y axis points down, Gerber's and DXF's up: `y_up` flips it.

The pictures are CarlEgid's own drawing of the geometry (outlines, tracks, pads, lines, arcs...), not the rendering
of KiCad, a Gerber viewer or a CAD program; the callers write that in the caption.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

MAX_PIXELS = 4000
MAX_SHAPES = 400_000               # beyond this the drawing stops (the caption says so)
FAR = 100_000.0                    # pixel coordinates are clamped here: far off the image, still a C int for Pillow


def font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                                    # Pillow < 10.1
        return ImageFont.load_default()


def arc_points(cx: float, cy: float, radius: float, start_deg: float, end_deg: float, ccw: bool = True,
               segments: int = 48) -> list[tuple[float, float]]:
    """Points of an arc from start to end angle (degrees, counter-clockwise in a Y-up frame when ccw)."""
    if ccw:
        sweep = (end_deg - start_deg) % 360 or 360.0
    else:
        sweep = -((start_deg - end_deg) % 360 or 360.0)
    steps = max(2, int(abs(sweep) / 360 * segments) + 1)
    return [(cx + radius * math.cos(math.radians(start_deg + sweep * k / steps)),
             cy + radius * math.sin(math.radians(start_deg + sweep * k / steps))) for k in range(steps + 1)]


class Plot:
    """A canvas over the world box (xmin, ymin, xmax, ymax) with a title band on top."""

    def __init__(self, box: tuple[float, float, float, float], width: int, title: str, caption: str,
                 y_up: bool = True, background: str = "white"):
        xmin, ymin, xmax, ymax = box
        span_x = max(xmax - xmin, 1e-9)
        span_y = max(ymax - ymin, 1e-9)
        if span_x < 1e-6 and span_y < 1e-6:
            span_x = span_y = 1.0
        self.width = max(300, min(MAX_PIXELS, int(width)))
        margin = 30
        self.top = 62
        self.scale = (self.width - 2 * margin) / max(span_x, span_y * 0.25)
        drawing_h = span_y * self.scale
        if drawing_h > MAX_PIXELS:                     # a very tall drawing: fit the height instead
            self.scale = (MAX_PIXELS - self.top - margin) / span_y
            drawing_h = span_y * self.scale
        self.height = int(self.top + drawing_h + margin)
        self.box, self.y_up, self.margin = box, y_up, margin
        self.offset_x = margin + ((self.width - 2 * margin) - span_x * self.scale) / 2
        self.image = Image.new("RGB", (self.width, self.height), background)
        self.draw = ImageDraw.Draw(self.image)
        self.shapes = 0
        dark = background != "white"
        self.draw.text((14, 10), title[:140], fill="#eeeeee" if dark else "#222222", font=font(17))
        self.draw.text((14, 36), caption[:180], fill="#aaaaaa" if dark else "#666666", font=font(12))

    def point(self, x: float, y: float) -> tuple[float, float]:
        xmin, ymin, _xmax, ymax = self.box
        px = self.offset_x + (x - xmin) * self.scale
        py = self.top + ((ymax - y) if self.y_up else (y - ymin)) * self.scale
        return _clamp(px), _clamp(py)

    def length(self, value: float) -> float:
        """A world length in pixels, bounded (an absurd aperture or track width would make Pillow draw for ever)."""
        return _clamp(value * self.scale, 0.0, 2.0 * max(self.width, self.height))

    def _count(self) -> bool:
        self.shapes += 1
        return self.shapes <= MAX_SHAPES

    def line(self, points, colour: str, width: float = 1.0, world_width: float | None = None) -> None:
        if len(points) < 2 or not self._count():
            return
        pixels = [self.point(x, y) for x, y in points]
        thickness = max(1, int(round(self.length(world_width)))) if world_width else max(1, int(width))
        self.draw.line(pixels, fill=colour, width=thickness, joint="curve" if thickness > 2 else None)
        if thickness > 3:                              # round ends, as plotted by a round aperture
            r = thickness / 2
            for px, py in (pixels[0], pixels[-1]):
                self.draw.ellipse((px - r, py - r, px + r, py + r), fill=colour)

    def polygon(self, points, fill: str | None, outline: str | None = None) -> None:
        if len(points) < 3 or not self._count():
            return
        self.draw.polygon([self.point(x, y) for x, y in points], fill=fill, outline=outline)

    def circle(self, x: float, y: float, radius: float, outline: str | None = None, fill: str | None = None,
               width: int = 1) -> None:
        if not self._count():
            return
        px, py = self.point(x, y)
        r = max(0.8, self.length(radius))
        self.draw.ellipse((px - r, py - r, px + r, py + r), outline=outline, fill=fill, width=width)

    def dot(self, x: float, y: float, pixels: float, fill: str) -> None:
        """A marker of a fixed size on screen (pins, junctions), whatever the zoom."""
        if not self._count():
            return
        px, py = self.point(x, y)
        self.draw.ellipse((px - pixels, py - pixels, px + pixels, py + pixels), fill=fill)

    def rect(self, x0: float, y0: float, x1: float, y1: float, outline: str | None = None, fill: str | None = None,
             width: int = 1) -> None:
        if not self._count():
            return
        ax, ay = self.point(x0, y0)
        bx, by = self.point(x1, y1)
        box = (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))
        if box[2] - box[0] < 1 and box[3] - box[1] < 1:
            box = (box[0] - 0.5, box[1] - 0.5, box[0] + 0.5, box[1] + 0.5)
        self.draw.rectangle(box, outline=outline, fill=fill, width=width)

    def text(self, x: float, y: float, text: str, colour: str = "#333333", size: int = 11) -> None:
        if not text or not self._count():
            return
        self.draw.text(self.point(x, y), str(text)[:60], fill=colour, font=font(size))

    def save(self, target: Path) -> Path:
        target.parent.mkdir(parents=True, exist_ok=True)
        if self.shapes > MAX_SHAPES:
            self.draw.text((14, self.height - 22), f"(drawing stopped after {MAX_SHAPES:,} shapes)", fill="#aa0000",
                           font=font(12))
        self.image.save(target)
        return target


def _clamp(value: float, low: float = -FAR, high: float = FAR) -> float:
    """value within [low, high]; NaN becomes high (off the image)."""
    return high if value != value else max(low, min(high, value))


def padded(box: tuple[float, float, float, float], fraction: float = 0.03) -> tuple[float, float, float, float]:
    xmin, ymin, xmax, ymax = box
    pad = max(xmax - xmin, ymax - ymin, 1e-6) * fraction
    return xmin - pad, ymin - pad, xmax + pad, ymax + pad


class BoundingBox:
    def __init__(self):
        self.xmin = self.ymin = math.inf
        self.xmax = self.ymax = -math.inf

    def add(self, x: float, y: float) -> None:
        if not (math.isfinite(x) and math.isfinite(y)):
            return
        self.xmin, self.xmax = min(self.xmin, x), max(self.xmax, x)
        self.ymin, self.ymax = min(self.ymin, y), max(self.ymax, y)

    def add_circle(self, x: float, y: float, radius: float) -> None:
        self.add(x - radius, y - radius)
        self.add(x + radius, y + radius)

    @property
    def empty(self) -> bool:
        return self.xmin == math.inf

    def tuple(self) -> tuple[float, float, float, float]:
        return (self.xmin, self.ymin, self.xmax, self.ymax) if not self.empty else (0.0, 0.0, 1.0, 1.0)

    @property
    def size(self) -> tuple[float, float]:
        return (0.0, 0.0) if self.empty else (self.xmax - self.xmin, self.ymax - self.ymin)
