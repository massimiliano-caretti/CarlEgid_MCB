"""
PNG images drawn with Pillow: a map preview of the geometries and line charts of an activity. Nothing is downloaded.

Map: a plain equirectangular projection (x = longitude x cos(mid latitude), y = latitude), which keeps shapes right
at the scale of a city or a ride; projected shapefiles are drawn in their own planar units. Polygons are filled,
lines and tracks drawn in turn colours (start green, end red), points as dots with their names when few; a graticule
with degree labels, a scale bar and a note that there is no background map. Charts: one panel per series (elevation,
heart rate, speed / pace, power, cadence) against distance or time, with min / max / mean labels.
Drawn at twice the size and reduced (anti-aliasing).
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from engine.formats.geodata.measure import EARTH_RADIUS_M, bbox
from engine.formats.geodata.model import GeoData

SUPERSAMPLE = 2
BACKGROUND = (248, 249, 251)
PALETTE = ((0, 121, 140), (209, 73, 91), (48, 99, 142), (237, 174, 73), (102, 161, 130), (141, 106, 159),
           (224, 122, 95), (61, 64, 91))
POLYGON_FILL = (120, 170, 220, 90)
MAX_DRAWN_POINTS = 400_000          # beyond this the lines are decimated (every n-th point) for drawing only
MAX_LABELLED_POINTS = 25


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                                    # Pillow < 10.1
        return ImageFont.load_default()


def _nice_step(span: float, target: int = 5) -> float:
    if span <= 0:
        return 1.0
    raw = span / target
    power = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 5, 10):
        if raw <= factor * power:
            return factor * power
    return 10 * power


class _Projection:
    def __init__(self, box, width: int, planar: bool):
        x0, y0, x1, y1 = box
        self.planar = planar
        if not planar:
            pad = max(x1 - x0, y1 - y0) * 0.06 or 0.002
            x0, x1, y0, y1 = x0 - pad, x1 + pad, max(-90.0, y0 - pad), min(90.0, y1 + pad)
        else:
            pad = max(x1 - x0, y1 - y0) * 0.06 or 10.0
            x0, x1, y0, y1 = x0 - pad, x1 + pad, y0 - pad, y1 + pad
        self.box = (x0, y0, x1, y1)
        self.kx = 1.0 if planar else max(0.05, math.cos(math.radians((y0 + y1) / 2)))
        span_x, span_y = (x1 - x0) * self.kx, (y1 - y0)
        self.margin = 46 * SUPERSAMPLE
        inner_w = width * SUPERSAMPLE - 2 * self.margin
        aspect = span_y / span_x if span_x else 1.0
        inner_h = int(min(max(inner_w * aspect, inner_w * 0.35), inner_w * 1.3))
        self.scale = min(inner_w / span_x if span_x else 1.0, inner_h / span_y if span_y else 1.0)
        self.width, self.height = width * SUPERSAMPLE, inner_h + 2 * self.margin + 24 * SUPERSAMPLE
        self.ox = self.margin + (inner_w - span_x * self.scale) / 2
        self.oy = self.margin + 20 * SUPERSAMPLE + (inner_h - span_y * self.scale) / 2

    def __call__(self, c) -> tuple[float, float]:
        x0, y0, x1, y1 = self.box
        return self.ox + (c[0] - x0) * self.kx * self.scale, self.oy + (y1 - c[1]) * self.scale

    def metres_per_pixel(self) -> float:
        per_unit = 1.0 if self.planar else math.radians(1) * EARTH_RADIUS_M
        return per_unit / self.scale * SUPERSAMPLE


def _decimate(points: list, total: int) -> list:
    if total <= MAX_DRAWN_POINTS or len(points) < 4:
        return points
    step = max(1, total // MAX_DRAWN_POINTS)
    return points[::step] + ([points[-1]] if (len(points) - 1) % step else [])


def map_preview(data: GeoData, target: Path, width: int = 1000, title: str = "") -> Path:
    box = bbox(data)
    if box is None:
        raise ValueError("nothing to draw: no coordinates")
    width = max(320, min(3000, int(width)))
    projection = _Projection(box, width, data.planar)
    image = Image.new("RGB", (projection.width, projection.height), BACKGROUND)
    draw = ImageDraw.Draw(image, "RGBA")
    font, small = _font(13 * SUPERSAMPLE), _font(11 * SUPERSAMPLE)
    _graticule(draw, projection, small)
    total = data.point_count()
    colour_index = 0
    labelled = []
    for feature in data.features:
        if feature.kind in ("Polygon", "MultiPolygon"):
            for polygon in ([feature.coords] if feature.kind == "Polygon" else feature.coords):
                for index, ring in enumerate(polygon):
                    xy = [projection(c) for c in _decimate(ring, total)]
                    if len(xy) >= 3:
                        draw.polygon(xy, fill=POLYGON_FILL if index == 0 else BACKGROUND + (255,),
                                     outline=(48, 99, 142, 255))
                        draw.line(xy + [xy[0]], fill=(48, 99, 142, 255), width=2 * SUPERSAMPLE)
    for feature in data.features:
        if feature.kind in ("LineString", "MultiLineString"):
            colour = PALETTE[colour_index % len(PALETTE)]
            colour_index += 1
            for line in ([feature.coords] if feature.kind == "LineString" else feature.coords):
                xy = [projection(c) for c in _decimate(line, total)]
                if len(xy) >= 2:
                    draw.line(xy, fill=colour, width=3 * SUPERSAMPLE, joint="curve")
    for track in data.tracks:
        colour = PALETTE[colour_index % len(PALETTE)]
        colour_index += 1
        for segment in track.segments:
            xy = [projection((p.lon, p.lat)) for p in _decimate(segment, total)]
            if len(xy) >= 2:
                draw.line(xy, fill=colour, width=3 * SUPERSAMPLE, joint="curve")
        points = track.points
        if points:
            _dot(draw, projection((points[0].lon, points[0].lat)), (46, 160, 67), 6)
            x, y = projection((points[-1].lon, points[-1].lat))
            r = 6 * SUPERSAMPLE
            draw.rectangle((x - r, y - r, x + r, y + r), fill=(209, 50, 60), outline=(255, 255, 255))
    for feature in data.features:
        if feature.kind in ("Point", "MultiPoint"):
            for c in ([feature.coords] if feature.kind == "Point" else feature.coords):
                xy = projection(c)
                _dot(draw, xy, (209, 73, 91), 5)
                if feature.name and len(labelled) < MAX_LABELLED_POINTS:
                    labelled.append((xy, feature.name))
    for (x, y), name in labelled:
        draw.text((x + 8 * SUPERSAMPLE, y - 7 * SUPERSAMPLE), name[:40], fill=(30, 30, 30), font=small)
    _scale_bar(draw, projection, small)
    heading = title or data.name or data.source_format
    note = "planar coordinates" + (f" ({data.crs})" if data.crs else "") if data.planar else \
        "plain equirectangular projection, no background map"
    draw.text((projection.margin, 10 * SUPERSAMPLE), f"{heading}  -  {note}"[:150], fill=(40, 40, 40), font=font)
    result = image.resize((projection.width // SUPERSAMPLE, projection.height // SUPERSAMPLE), Image.LANCZOS)
    target.parent.mkdir(parents=True, exist_ok=True)
    result.save(target, "PNG", optimize=True)
    return target


def _dot(draw, xy, colour, radius: int) -> None:
    r = radius * SUPERSAMPLE
    draw.ellipse((xy[0] - r, xy[1] - r, xy[0] + r, xy[1] + r), fill=colour, outline=(255, 255, 255), width=SUPERSAMPLE)


def _graticule(draw, projection: _Projection, font) -> None:
    x0, y0, x1, y1 = projection.box
    for axis, (low, high) in (("x", (x0, x1)), ("y", (y0, y1))):
        step = _nice_step(high - low)
        value = math.ceil(low / step) * step
        while value <= high:
            if axis == "x":
                ax, top = projection((value, y1))
                _, bottom = projection((value, y0))
                draw.line((ax, top, ax, bottom), fill=(222, 225, 230), width=SUPERSAMPLE)
                draw.text((ax + 3, bottom + 4), _label(value, step, "EW", projection.planar), fill=(120, 120, 120), font=font)
            else:
                left, ay = projection((x0, value))
                right, _ = projection((x1, value))
                draw.line((left, ay, right, ay), fill=(222, 225, 230), width=SUPERSAMPLE)
                draw.text((left + 3, ay + 2), _label(value, step, "NS", projection.planar), fill=(120, 120, 120), font=font)
            value += step


def _label(value: float, step: float, hemispheres: str, planar: bool) -> str:
    decimals = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
    if planar:
        return f"{value:.{decimals}f}"
    side = hemispheres[0] if value >= 0 else hemispheres[1]
    return f"{abs(value):.{decimals}f}°{side}"


def _scale_bar(draw, projection: _Projection, font) -> None:
    per_px = projection.metres_per_pixel()
    target_px = 140
    length = _nice_step(per_px * target_px, 1)
    px = length / per_px * SUPERSAMPLE
    x = projection.margin
    y = projection.height - 18 * SUPERSAMPLE
    draw.rectangle((x, y, x + px, y + 4 * SUPERSAMPLE), fill=(40, 40, 40))
    unit = "" if projection.planar else ("km" if length >= 1000 else "m")
    shown = length / 1000 if unit == "km" else length
    draw.text((x + px + 8 * SUPERSAMPLE, y - 6 * SUPERSAMPLE), f"{shown:g} {unit}".strip() + (" units" if projection.planar else ""),
              fill=(40, 40, 40), font=font)


def line_charts(panels: list[tuple[str, list[float], list[float | None]]], x_label: str, target: Path,
                width: int = 1000, title: str = "", x_ticks: list[tuple[float, str]] | None = None) -> Path:
    """
    panels = [(label with unit, xs, ys)], one stacked panel each (None values break the line). x_label names the
    common horizontal axis (e.g. "distance (km)"). x_ticks = [(x, label)] replaces the five numeric ticks (e.g. one
    label per day, with a faint vertical line through every panel).
    """
    panels = [p for p in panels if any(v is not None for v in p[2])]
    if not panels:
        raise ValueError("no series to draw")
    width = max(320, min(3000, int(width))) * SUPERSAMPLE
    panel_h, top, left, right, bottom = 150 * SUPERSAMPLE, 34 * SUPERSAMPLE, 70 * SUPERSAMPLE, 20 * SUPERSAMPLE, 34 * SUPERSAMPLE
    height = top + len(panels) * panel_h + bottom
    image = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    font, small = _font(13 * SUPERSAMPLE), _font(11 * SUPERSAMPLE)
    if title:
        draw.text((left, 10 * SUPERSAMPLE), title[:150], fill=(40, 40, 40), font=font)
    all_x = [x for _, xs, _ in panels for x in xs]
    x_min, x_max = min(all_x), max(all_x)
    x_span = (x_max - x_min) or 1.0
    for index, (label, xs, ys) in enumerate(panels):
        y_top = top + index * panel_h + 8 * SUPERSAMPLE
        y_bottom = top + (index + 1) * panel_h - 16 * SUPERSAMPLE
        values = [v for v in ys if v is not None]
        low, high = min(values), max(values)
        if high - low < 1e-9:
            low, high = low - 1, high + 1
        draw.rectangle((left, y_top, width - right, y_bottom), outline=(210, 214, 220), fill=(255, 255, 255))
        colour = PALETTE[index % len(PALETTE)]
        line: list[tuple[float, float]] = []
        for x, y in zip(xs, ys):
            if y is None:
                if len(line) >= 2:
                    draw.line(line, fill=colour, width=2 * SUPERSAMPLE)
                line = []
                continue
            px = left + (x - x_min) / x_span * (width - left - right)
            py = y_bottom - (y - low) / (high - low) * (y_bottom - y_top)
            line.append((px, py))
        if len(line) >= 2:
            draw.line(line, fill=colour, width=2 * SUPERSAMPLE)
        mean = sum(values) / len(values)
        draw.text((8 * SUPERSAMPLE, y_top), f"{high:.0f}", fill=(110, 110, 110), font=small)
        draw.text((8 * SUPERSAMPLE, y_bottom - 12 * SUPERSAMPLE), f"{low:.0f}", fill=(110, 110, 110), font=small)
        draw.text((left + 6 * SUPERSAMPLE, y_top + 4 * SUPERSAMPLE),
                  f"{label}   min {min(values):.1f}  mean {mean:.1f}  max {max(values):.1f}", fill=(40, 40, 40), font=small)
    if x_ticks:
        for value, text in x_ticks:
            if not x_min <= value <= x_max:
                continue
            px = left + (value - x_min) / x_span * (width - left - right)
            draw.line([(px, top), (px, height - bottom)], fill=(225, 228, 232), width=SUPERSAMPLE)
            draw.text((px + 3 * SUPERSAMPLE, height - bottom + 6 * SUPERSAMPLE), str(text)[:12],
                      fill=(110, 110, 110), font=small)
    decimals = 0 if x_span >= 50 else 1 if x_span >= 2 else 2 if x_span >= 0.2 else 3
    for fraction in (() if x_ticks else (0, 0.25, 0.5, 0.75, 1)):
        value = x_min + fraction * x_span
        px = left + fraction * (width - left - right)
        draw.text((px - 10 * SUPERSAMPLE, height - bottom + 6 * SUPERSAMPLE), f"{value:.{decimals}f}",
                  fill=(110, 110, 110), font=small)
    draw.text((width // 2 - 40 * SUPERSAMPLE, height - 16 * SUPERSAMPLE), x_label, fill=(60, 60, 60), font=small)
    result = image.resize((width // SUPERSAMPLE, height // SUPERSAMPLE), Image.LANCZOS)
    target.parent.mkdir(parents=True, exist_ok=True)
    result.save(target, "PNG", optimize=True)
    return target

