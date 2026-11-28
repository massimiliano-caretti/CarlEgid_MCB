"""
The floor plan of a home, drawn by CarlEgid: rooms (filled, with name and area), walls (their footprint), doors (leaf
and swing arc) and windows (thin double line) marked D1 / W1, furniture outlines with the name inside (a number when
it does not fit), labels and the compass' north, and under each level a legend of the numbers and marks. One panel per
level, stacked top to bottom, as an SVG in centimetres and a PNG (Pillow). Sweet Home 3D's plan has Y pointing down,
which is also the SVG and image axis.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from engine.formats.cad.render import Plot
from engine.formats.cad.render import font as default_font
from engine.formats.cad.sh3d.describe import CM2, bounds
from engine.formats.cad.sh3d.model import Home, Piece, centroid
from engine.formats.cad.sh3d.openings import cut_out, door_strokes, is_door, placement, window_strokes

ROOM_FILL, ROOM_LINE = "#f1ead9", "#b9a77f"
WALL_FILL, WALL_LINE = "#5c5f66", "#2b2d31"
OPENING = "#1c7ed6"
FURNITURE = "#8a6d3b"
TEXT = "#222222"
MAX_PIECES_DRAWN = 5000
CAPTION = "Drawn by CarlEgid from the file's plan, not Sweet Home 3D's rendering."
LEGEND_ROW_PX = 17
LEGEND_COLUMN_PX = 330


@lru_cache(maxsize=64)
def font(size: int):
    """DejaVu Sans when the system has it (accents, m²), else Pillow's default font."""
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size)
    except OSError:
        return default_font(size)


@dataclass
class Mark:
    piece: Piece
    code: str          # "3", "D1", "W2"
    legend: str        # the legend line ("" when the name is written inside the piece)


def _marks(home: Home, level_id: str | None) -> list[Mark]:
    """Numbers for the furniture, D / W marks for the doors and windows of a level."""
    pieces = [piece for piece in home.on_level(home.pieces, level_id) if piece.visible][:MAX_PIECES_DRAWN]
    marks, counts = [], {"": 0, "D": 0, "W": 0}
    for piece in pieces:
        prefix = ("D" if is_door(piece) else "W") if piece.door_or_window else ""
        counts[prefix] += 1
        code = f"{prefix}{counts[prefix]}"
        legend = f"{code} {piece.name}: {placement(home, piece)}" if prefix else f"{code} {piece.name}"
        marks.append(Mark(piece, code, legend))
    return marks


def _xml(text: str) -> str:
    text = "".join(ch for ch in text if ch in "\t\n\r" or ord(ch) >= 32)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _box(home: Home) -> tuple[float, float, float, float]:
    box = bounds(home) or (0.0, 0.0, 100.0, 100.0)
    pad = max(box[2] - box[0], box[3] - box[1], 1.0) * 0.04
    return box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad


def _title(home: Home, level_id: str | None) -> str:
    name = home.level_name(level_id)
    return f"{home.path.name}{' - level ' + name if name else ''}"


def _labels_on(home: Home, level_id: str | None):
    return [(text, point) for text, point, level in home.labels if home.normal_level(level) == level_id]


def _north(home: Home) -> tuple[float, float, float, float] | None:
    """(x, y, tip_x, tip_y) of the compass' north arrow, in cm."""
    compass = home.compass
    if compass is None or not compass.visible:
        return None
    radius = max(compass.diameter, 1.0) / 2
    return (compass.x, compass.y, compass.x + radius * math.sin(compass.north_direction),
            compass.y - radius * math.cos(compass.north_direction))


def _strokes(piece: Piece) -> list[list[tuple[float, float]]]:
    return door_strokes(piece) if is_door(piece) else window_strokes(piece)


# --------------------------------------------------------------------------- #
# PNG
# --------------------------------------------------------------------------- #

def _centred(draw: ImageDraw.ImageDraw, at: tuple[float, float], text: str, size: int, colour: str) -> None:
    face = font(size)
    left, top, right, bottom = draw.textbbox((0, 0), text, font=face)
    draw.text((at[0] - (right - left) / 2 - left, at[1] - (bottom - top) / 2 - top), text, fill=colour, font=face)


def _fitting_size(draw: ImageDraw.ImageDraw, text: str, room: tuple[float, float], largest: int) -> int | None:
    """The largest font size (down to 8 px) at which the text fits the pixel box, or None."""
    for size in range(largest, 7, -1):
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font(size))
        if right - left <= room[0] - 4 and bottom - top <= room[1] - 2:
            return size
    return None


def _piece_box_px(plot: Plot, piece: Piece) -> tuple[tuple[float, float], tuple[float, float]]:
    """(centre, (width, height)) of the piece's axis-aligned box in pixels."""
    points = [plot.point(x, y) for x, y in piece.corners()]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return plot.point(piece.x, piece.y), (max(xs) - min(xs), max(ys) - min(ys))


def _panel(home: Home, level_id: str | None, box, width: int) -> Image.Image:
    rooms = home.on_level(home.rooms, level_id)
    area = sum(room.area for room in rooms) * CM2
    plot = Plot(box, width, _title(home, level_id), f"{len(rooms)} rooms, {area:.2f} m2. {CAPTION}", y_up=False)
    marks = _marks(home, level_id)
    for room in rooms:
        if room.floor_visible and len(room.points) >= 3:
            plot.polygon(room.points, fill=ROOM_FILL, outline=ROOM_LINE)
    for mark in marks:
        if not mark.piece.door_or_window:
            plot.line(mark.piece.corners() + mark.piece.corners()[:1], FURNITURE, width=1)
    for wall in home.on_level(home.walls, level_id):
        plot.polygon(wall.outline(), fill=WALL_FILL, outline=WALL_LINE)
    size = max(10, min(18, width // 90))
    legend = []
    for mark in marks:
        piece = mark.piece
        centre, room_px = _piece_box_px(plot, piece)
        if piece.door_or_window:
            plot.polygon(cut_out(piece), fill="white", outline=None)             # the opening cut in the wall
            for stroke in _strokes(piece):
                plot.line(stroke, OPENING, width=2 if is_door(piece) else 1)
            _centred(plot.draw, (centre[0], centre[1] - max(room_px[1] / 2, 6) - 8), mark.code, max(9, size - 3),
                     OPENING)
            legend.append(mark.legend)
            continue
        fitted = _fitting_size(plot.draw, piece.name, room_px, min(14, size))
        if fitted is not None:
            _centred(plot.draw, centre, piece.name, fitted, FURNITURE)
        else:
            _centred(plot.draw, centre, mark.code, max(8, min(12, int(min(room_px) * 0.6))), FURNITURE)
            legend.append(mark.legend)
    for room in rooms:
        if len(room.points) >= 3:
            x, y = centroid(room.points)
            label = f"{room.name}  {room.area * CM2:.2f} m²" if room.name else f"{room.area * CM2:.2f} m²"
            _centred(plot.draw, plot.point(x, y), label, size, TEXT)
    for text, (x, y) in _labels_on(home, level_id):
        plot.draw.text(plot.point(x, y), text.splitlines()[0][:60], fill="#555555", font=font(max(9, size - 2)))
    arrow = _north(home)
    if arrow is not None and level_id == home.level_ids()[0]:
        x, y, tx, ty = arrow
        plot.line([(x, y), (tx, ty)], "#c92a2a", width=3)
        _centred(plot.draw, plot.point(tx, ty), "N", size, "#c92a2a")
    return _with_legend(plot.image, sorted(legend, key=_legend_order))


def _legend_order(line: str) -> tuple[int, int]:
    """Doors, then windows, then the numbered furniture, each in number order."""
    code = line.split(" ", 1)[0]
    group = {"D": 0, "W": 1}.get(code[:1], 2)
    digits = code.lstrip("DW")
    return group, int(digits) if digits.isdigit() else 0


def _with_legend(image: Image.Image, lines: list[str]) -> Image.Image:
    """The panel with its legend underneath, in columns."""
    if not lines:
        return image
    columns = max(1, image.width // LEGEND_COLUMN_PX)
    rows = math.ceil(len(lines) / columns)
    sheet = Image.new("RGB", (image.width, image.height + rows * LEGEND_ROW_PX + 12), "white")
    sheet.paste(image, (0, 0))
    draw = ImageDraw.Draw(sheet)
    face = font(12)
    column_px = image.width // columns
    for index, line in enumerate(lines):
        column, row = divmod(index, rows)
        text = line if len(line) <= column_px // 7 else line[:max(4, column_px // 7 - 1)] + "…"
        draw.text((14 + column * column_px, image.height + 4 + row * LEGEND_ROW_PX), text, fill=TEXT, font=face)
    return sheet


def render_png(home: Home, target: Path, width: int = 1200) -> Path:
    box = _box(home)
    panels = [_panel(home, level_id, box, width) for level_id in home.level_ids()]
    sheet = Image.new("RGB", (max(p.width for p in panels), sum(p.height for p in panels)), "white")
    top = 0
    for panel in panels:
        sheet.paste(panel, (0, top))
        top += panel.height
    if not home.walls and not home.rooms:
        ImageDraw.Draw(sheet).text((14, sheet.height - 24), "(no walls or rooms in this home)", fill="#aa0000",
                                   font=font(12))
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target)
    return target


# --------------------------------------------------------------------------- #
# SVG
# --------------------------------------------------------------------------- #

def _poly(points, **attributes) -> str:
    data = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    extra = " ".join(f'{key.replace("_", "-")}="{value}"' for key, value in attributes.items())
    return f'<polygon points="{data}" {extra}/>'


def _path(points, colour: str, width: float) -> str:
    data = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    return f'<polyline points="{data}" fill="none" stroke="{colour}" stroke-width="{width:.3g}"/>'


def _upright(angle: float) -> float:
    """The piece's angle in degrees, turned by half a turn when the text would read upside down."""
    degrees = round(math.degrees(angle) % 360, 3)        # float radians: 90.0000025° is still a quarter turn
    return degrees - 180 if 90 < degrees <= 270 else (degrees - 360 if degrees > 270 else degrees)


def _svg_piece_text(mark: Mark, size: float, minimum: float) -> tuple[str, bool]:
    """The text inside a piece (its name, turned with it, or its number) and whether the name fitted."""
    piece = mark.piece
    fit = min(piece.depth * 0.45, piece.width * 0.9 / (0.56 * max(1, len(piece.name))), size)
    fitted = fit >= minimum
    text, height = (piece.name, fit) if fitted else (mark.code, max(minimum, min(piece.width, piece.depth) * 0.5))
    return (f'<text transform="translate({piece.x:.2f} {piece.y:.2f}) rotate({_upright(piece.angle):.1f})" '
            f'font-size="{height:.2f}" text-anchor="middle" dominant-baseline="central" fill="{FURNITURE}">'
            f"{_xml(text)}</text>"), fitted


def _svg_level(home: Home, level_id: str | None, box, top: float) -> tuple[list[str], float]:
    """The level's SVG elements and the height of its legend."""
    xmin, ymin, xmax, ymax = box
    span = max(xmax - xmin, ymax - ymin)
    stroke, size = span / 600, span / 45
    parts = [f'<g transform="translate(0 {top:.2f})">',
             f'<text x="{xmin:.2f}" y="{ymin - size * 0.6:.2f}" font-size="{size * 1.2:.2f}" fill="{TEXT}">'
             f"{_xml(_title(home, level_id))}</text>"]
    rooms = home.on_level(home.rooms, level_id)
    marks = _marks(home, level_id)
    for room in rooms:
        if room.floor_visible and len(room.points) >= 3:
            parts.append(_poly(room.points, fill=ROOM_FILL, stroke=ROOM_LINE, stroke_width=f"{stroke:.3g}"))
    for mark in marks:
        if not mark.piece.door_or_window:
            parts.append(_poly(mark.piece.corners(), fill="none", stroke=FURNITURE, stroke_width=f"{stroke:.3g}")
                         .replace("/>", f"><title>{_xml(mark.piece.name)}</title></polygon>"))
    for wall in home.on_level(home.walls, level_id):
        parts.append(_poly(wall.outline(), fill=WALL_FILL, stroke=WALL_LINE, stroke_width=f"{stroke:.3g}"))
    legend = []
    for mark in marks:
        piece = mark.piece
        if piece.door_or_window:
            parts.append(_poly(cut_out(piece), fill="white", stroke="none")
                         .replace("/>", f"><title>{_xml(mark.legend)}</title></polygon>"))
            parts += [_path(line, OPENING, stroke * (2 if is_door(piece) else 1)) for line in _strokes(piece)]
            parts.append(f'<text x="{piece.x:.2f}" y="{piece.y - max(piece.depth / 2, 10) - size * 0.3:.2f}" '
                         f'font-size="{size * 0.7:.2f}" text-anchor="middle" fill="{OPENING}">{mark.code}</text>')
            legend.append(mark.legend)
            continue
        text, fitted = _svg_piece_text(mark, size * 0.7, span / 250)
        parts.append(text)
        if not fitted:
            legend.append(mark.legend)
    for room in rooms:
        if len(room.points) >= 3:
            x, y = centroid(room.points)
            parts.append(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size:.2f}" text-anchor="middle" fill="{TEXT}">'
                         f'{_xml(room.name)}<tspan x="{x:.2f}" dy="{size * 1.15:.2f}">'
                         f"{room.area * CM2:.2f} m²</tspan></text>")
    for text, (x, y) in _labels_on(home, level_id):
        parts.append(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size * 0.8:.2f}" fill="#555555">'
                     f"{_xml(text.splitlines()[0])}</text>")
    arrow = _north(home)
    if arrow is not None and level_id == home.level_ids()[0]:
        x, y, tx, ty = arrow
        parts.append(f'<line x1="{x:.2f}" y1="{y:.2f}" x2="{tx:.2f}" y2="{ty:.2f}" stroke="#c92a2a" '
                     f'stroke-width="{stroke * 3:.3g}"/><text x="{tx:.2f}" y="{ty:.2f}" font-size="{size:.2f}" '
                     f'fill="#c92a2a">N</text>')
    row = size * 0.8
    for index, line in enumerate(sorted(legend, key=_legend_order)):
        parts.append(f'<text x="{xmin:.2f}" y="{ymax + row * (index + 1.2):.2f}" font-size="{row * 0.8:.2f}" '
                     f'fill="{TEXT}">{_xml(line)}</text>')
    parts.append("</g>")
    return parts, row * (len(legend) + 0.6) if legend else 0.0


def render_svg(home: Home, target: Path) -> Path:
    """An SVG in centimetres (1 user unit = 1 cm), one panel per level with its legend."""
    box = _box(home)
    xmin, ymin, xmax, ymax = box
    height = ymax - ymin
    gap = max(xmax - xmin, height) / 12
    body, offset = [], 0.0
    for level_id in home.level_ids():
        parts, legend = _svg_level(home, level_id, box, offset)
        body += parts
        offset += height + legend + gap
    pixels_w = 1000
    pixels_h = int(pixels_w * offset / max(xmax - xmin, 1e-6))
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{xmin:.2f} {ymin - gap:.2f} {xmax - xmin:.2f} '
             f'{offset:.2f}" width="{pixels_w}" height="{max(1, pixels_h)}" font-family="sans-serif">',
             f"<title>{_xml(home.path.name)}</title>",
             f"<desc>{_xml(CAPTION)} Units: centimetres.</desc>",
             f'<rect x="{xmin:.2f}" y="{ymin - gap:.2f}" width="{xmax - xmin:.2f}" height="{offset:.2f}" '
             'fill="white"/>'] + body + ["</svg>"]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(parts), encoding="utf-8")
    return target
