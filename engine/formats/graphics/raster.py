"""
CarlEgid's own small vector painter on Pillow: the fallback SVG rasterizer (when no headless browser is installed)
and the frame renderer of Lottie animations.

Mechanism:
  - geometry is a list of sub-paths (point lists + closed flag) in user units, mapped by an affine matrix
    (a, b, c, d, e, f) to the canvas, which is drawn SUPERSAMPLE times larger and reduced at the end (anti-aliasing);
  - a fill is a 1-bit mask where every sub-path is XORed in (even-odd rule: holes of letters, rings, donuts work),
    a stroke is a mask of wide lines with round joints; the mask, scaled by the colour's alpha, is composited over
    the canvas in the shape's bounding box only (cost grows with the shape, not the canvas);
  - curves (cubic, quadratic, elliptical arcs) are flattened into short segments, adaptively to their length;
  - text is drawn with a system TrueType font (DejaVu / Liberation / FreeSans, else Pillow's own), translated and
    scaled by the matrix (rotation and skew of text are not drawn).
It is a "basic shapes" renderer: gradients become their first stop colour, filters, masks, clip paths, patterns and
markers are ignored, and the result says so. SVG specifics (the element tree, styles) live in svg.py.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

SUPERSAMPLE = 3
MAX_SEGMENTS_PER_CURVE = 64
FONT_CANDIDATES = ("DejaVuSans.ttf", "LiberationSans-Regular.ttf", "FreeSans.ttf", "Arial.ttf", "arial.ttf",
                   "Helvetica.ttc", "NotoSans-Regular.ttf")
BOLD_FONT_CANDIDATES = ("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "FreeSansBold.ttf", "Arial Bold.ttf",
                        "arialbd.ttf")

Matrix = tuple[float, float, float, float, float, float]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def multiply(m: Matrix, n: Matrix) -> Matrix:
    """m x n: n is applied first, then m (SVG: parent transform m, child transform n)."""
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + c * b2, b * a2 + d * b2, a * c2 + c * d2, b * c2 + d * d2, a * e2 + c * f2 + e,
            b * e2 + d * f2 + f)


def apply(m: Matrix, x: float, y: float) -> tuple[float, float]:
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def translate(x: float, y: float) -> Matrix:
    return (1.0, 0.0, 0.0, 1.0, x, y)


def scale(sx: float, sy: float | None = None) -> Matrix:
    return (sx, 0.0, 0.0, sx if sy is None else sy, 0.0, 0.0)


def rotate(degrees: float, cx: float = 0.0, cy: float = 0.0) -> Matrix:
    r = math.radians(degrees)
    cos, sin = math.cos(r), math.sin(r)
    turn = (cos, sin, -sin, cos, 0.0, 0.0)
    if cx or cy:
        return multiply(translate(cx, cy), multiply(turn, translate(-cx, -cy)))
    return turn


def matrix_scale(m: Matrix) -> float:
    """The mean linear scale of a matrix (for stroke widths and font sizes)."""
    return math.sqrt(abs(m[0] * m[3] - m[1] * m[2])) or 1.0


@dataclass
class SubPath:
    points: list[tuple[float, float]] = field(default_factory=list)
    closed: bool = False


# --------------------------------------------------------------------------- #
# Curve flattening
# --------------------------------------------------------------------------- #

def _segments(length: float) -> int:
    if not math.isfinite(length):                  # a curve with infinite / NaN coordinates: never drawn anyway
        return 4
    return max(4, min(MAX_SEGMENTS_PER_CURVE, int(length / 3) + 4))


def cubic(p0, p1, p2, p3) -> list[tuple[float, float]]:
    """Points of a cubic Bezier after p0 (p0 itself excluded)."""
    rough = math.dist(p0, p1) + math.dist(p1, p2) + math.dist(p2, p3)
    count = _segments(rough)
    points = []
    for step in range(1, count + 1):
        t = step / count
        u = 1 - t
        points.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                       u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return points


def quadratic(p0, p1, p2) -> list[tuple[float, float]]:
    return cubic(p0, (p0[0] + 2 / 3 * (p1[0] - p0[0]), p0[1] + 2 / 3 * (p1[1] - p0[1])),
                 (p2[0] + 2 / 3 * (p1[0] - p2[0]), p2[1] + 2 / 3 * (p1[1] - p2[1])), p2)


def arc(p0, rx: float, ry: float, angle: float, large: bool, sweep: bool, p1) -> list[tuple[float, float]]:
    """Points of an SVG elliptical arc from p0 to p1 (endpoint -> centre parameterisation, SVG 1.1 F.6.5)."""
    if p0 == p1:
        return []
    rx, ry = abs(rx), abs(ry)
    if rx == 0 or ry == 0:
        return [p1]
    phi = math.radians(angle % 360)
    cos, sin = math.cos(phi), math.sin(phi)
    dx, dy = (p0[0] - p1[0]) / 2, (p0[1] - p1[1]) / 2
    x1, y1 = cos * dx + sin * dy, -sin * dx + cos * dy
    lam = (x1 * x1) / (rx * rx) + (y1 * y1) / (ry * ry)
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
    den = rx * rx * y1 * y1 + ry * ry * x1 * x1
    factor = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large == sweep:
        factor = -factor
    cx1, cy1 = factor * rx * y1 / ry, -factor * ry * x1 / rx
    cx = cos * cx1 - sin * cy1 + (p0[0] + p1[0]) / 2
    cy = sin * cx1 + cos * cy1 + (p0[1] + p1[1]) / 2

    def angle_of(ux, uy, vx, vy):
        value = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return value

    start = angle_of(1, 0, (x1 - cx1) / rx, (y1 - cy1) / ry)
    delta = angle_of((x1 - cx1) / rx, (y1 - cy1) / ry, (-x1 - cx1) / rx, (-y1 - cy1) / ry)
    if not sweep and delta > 0:
        delta -= 2 * math.pi
    elif sweep and delta < 0:
        delta += 2 * math.pi
    count = _segments(abs(delta) * max(rx, ry))
    points = []
    for step in range(1, count + 1):
        theta = start + delta * step / count
        x, y = rx * math.cos(theta), ry * math.sin(theta)
        points.append((cos * x - sin * y + cx, sin * x + cos * y + cy))
    points[-1] = p1
    return points


def ellipse_path(cx: float, cy: float, rx: float, ry: float) -> list[SubPath]:
    count = _segments(2 * math.pi * max(rx, ry))
    return [SubPath([(cx + rx * math.cos(2 * math.pi * i / count), cy + ry * math.sin(2 * math.pi * i / count))
                     for i in range(count)], True)]


def rect_path(x: float, y: float, w: float, h: float, rx: float = 0.0, ry: float = 0.0) -> list[SubPath]:
    if w <= 0 or h <= 0:
        return []
    rx, ry = min(abs(rx), w / 2), min(abs(ry), h / 2)
    if not rx or not ry:
        return [SubPath([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
    points: list[tuple[float, float]] = [(x + rx, y), (x + w - rx, y)]
    points += arc((x + w - rx, y), rx, ry, 0, False, True, (x + w, y + ry))
    points.append((x + w, y + h - ry))
    points += arc((x + w, y + h - ry), rx, ry, 0, False, True, (x + w - rx, y + h))
    points.append((x + rx, y + h))
    points += arc((x + rx, y + h), rx, ry, 0, False, True, (x, y + h - ry))
    points.append((x, y + ry))
    points += arc((x, y + ry), rx, ry, 0, False, True, (x + rx, y))
    return [SubPath(points, True)]


# --------------------------------------------------------------------------- #
# Path data (SVG "d")
# --------------------------------------------------------------------------- #

def _path_tokens(data: str) -> list:
    """Commands (one letter) and numbers (kept as text: arc flags may be packed, "a5 5 0 1010 10")."""
    import re

    return [match.group(0) for match in
            re.finditer(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", data or "")]


def parse_path(data: str, max_points: int = 400_000) -> list[SubPath]:
    """Sub-paths of an SVG path "d" (every command, relative and absolute, smooth curves, arcs)."""
    tokens = _path_tokens(data)
    paths: list[SubPath] = []
    current = SubPath()
    x = y = 0.0
    start = (0.0, 0.0)
    last_control = None
    last_command = ""
    command = ""
    index = 0
    finished = 0                                          # points of the sub-paths already in `paths`

    def number():
        nonlocal index
        value = tokens[index]
        if value.isalpha():
            raise ValueError("number expected in the path data")
        index += 1
        return float(value)

    def flag():
        nonlocal index
        value = tokens[index]
        if value[:1] not in ("0", "1"):
            raise ValueError("arc flag expected in the path data")
        if len(value) > 1 and value.isdigit():               # packed flags: "10" -> 1, then 0
            tokens[index] = value[1:]
        else:
            index += 1
        return value[0] == "1"

    while index < len(tokens):
        token = tokens[index]
        if token.isalpha():
            command = token
            index += 1
            if command in "Zz":
                if current.points:
                    current.closed = True
                    paths.append(current)
                    finished += len(current.points)
                current = SubPath()
                x, y = start
                last_control = None
                last_command = command
                continue
        elif not command:
            raise ValueError("path data does not start with a command")
        relative = command.islower()
        kind = command.upper()
        ox, oy = (x, y) if relative else (0.0, 0.0)
        if kind == "M":
            if current.points:
                paths.append(current)
                finished += len(current.points)
            x, y = ox + number(), oy + number()
            current = SubPath([(x, y)])
            start = (x, y)
            command = "l" if relative else "L"           # following pairs are line-tos
            last_control = None
        elif kind == "L":
            x, y = ox + number(), oy + number()
            current.points.append((x, y))
            last_control = None
        elif kind == "H":
            x = ox + number()
            current.points.append((x, y))
            last_control = None
        elif kind == "V":
            y = (y if relative else 0.0) + number()
            current.points.append((x, y))
            last_control = None
        elif kind in "CS":
            if kind == "C":
                c1 = (ox + number(), oy + number())
            else:
                c1 = (2 * x - last_control[0], 2 * y - last_control[1]) if last_control and last_command.upper() in "CS" \
                    else (x, y)
            c2 = (ox + number(), oy + number())
            end = (ox + number(), oy + number())
            if not current.points:
                current.points.append((x, y))
            current.points += cubic((x, y), c1, c2, end)
            last_control = c2
            x, y = end
        elif kind in "QT":
            if kind == "Q":
                c1 = (ox + number(), oy + number())
            else:
                c1 = (2 * x - last_control[0], 2 * y - last_control[1]) if last_control and last_command.upper() in "QT" \
                    else (x, y)
            end = (ox + number(), oy + number())
            if not current.points:
                current.points.append((x, y))
            current.points += quadratic((x, y), c1, end)
            last_control = c1
            x, y = end
        elif kind == "A":
            rx, ry, angle = number(), number(), number()
            large, sweep = flag(), flag()
            end = (ox + number(), oy + number())
            if not current.points:
                current.points.append((x, y))
            current.points += arc((x, y), rx, ry, angle, large, sweep, end)
            last_control = None
            x, y = end
        else:
            raise ValueError(f"unknown path command {command}")
        last_command = command if kind != "M" else "M"
        if finished + len(current.points) > max_points:
            raise ValueError("path too complex")
    if current.points:
        paths.append(current)
    return paths


# --------------------------------------------------------------------------- #
# Fonts
# --------------------------------------------------------------------------- #

_FONT_CACHE: dict[tuple[int, bool], object] = {}


def font(size: float, bold: bool = False):
    """A Pillow font of about `size` pixels (a system TrueType font, else Pillow's built-in one)."""
    from PIL import ImageFont

    pixels = max(4, min(2000, int(round(size))))
    key = (pixels, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    chosen = None
    for name in (BOLD_FONT_CANDIDATES if bold else ()) + FONT_CANDIDATES:
        try:
            chosen = ImageFont.truetype(name, pixels)
            break
        except OSError:
            continue
    if chosen is None:
        try:
            chosen = ImageFont.load_default(pixels)
        except TypeError:                         # old Pillow: no sized default font
            chosen = ImageFont.load_default()
    if len(_FONT_CACHE) > 64:
        _FONT_CACHE.clear()
    _FONT_CACHE[key] = chosen
    return chosen


# --------------------------------------------------------------------------- #
# The painter
# --------------------------------------------------------------------------- #

class Painter:
    """An RGBA canvas of width x height pixels drawn SUPERSAMPLE times larger."""

    def __init__(self, width: int, height: int, background=None, supersample: int = SUPERSAMPLE):
        from PIL import Image

        self.width, self.height = max(1, int(width)), max(1, int(height))
        self.ss = max(1, int(supersample))
        colour = tuple(background) if background else (0, 0, 0, 0)
        if len(colour) == 3:
            colour = (*colour, 255)
        self.image = Image.new("RGBA", (self.width * self.ss, self.height * self.ss), colour)
        self.shapes = 0

    def _device(self, matrix: Matrix, subpaths: list[SubPath]) -> list[tuple[list[tuple[float, float]], bool]]:
        ss = self.ss
        return [([(px * ss, py * ss) for px, py in (apply(matrix, *p) for p in sub.points)], sub.closed)
                for sub in subpaths if sub.points]

    def _composite(self, mask, box, rgba) -> None:
        from PIL import Image

        alpha = rgba[3] if len(rgba) > 3 else 255
        if alpha <= 0:
            return
        if alpha < 255:
            mask = mask.point(lambda value: value * alpha // 255)
        layer = Image.new("RGBA", mask.size, (*rgba[:3], 0))
        layer.putalpha(mask)
        self.image.alpha_composite(layer, dest=(box[0], box[1]))
        self.shapes += 1

    def _box(self, device, margin: float = 0.0):
        xs = [x for points, _ in device for x, _y in points]
        ys = [y for points, _ in device for _x, y in points]
        if not xs or not all(math.isfinite(v) for v in (*xs, *ys, margin)):
            return None                                  # infinite / NaN coordinates (hostile transforms): not drawn
        left = max(0, int(math.floor(min(xs) - margin)) - 1)
        top = max(0, int(math.floor(min(ys) - margin)) - 1)
        right = min(self.image.width, int(math.ceil(max(xs) + margin)) + 2)
        bottom = min(self.image.height, int(math.ceil(max(ys) + margin)) + 2)
        if right <= left or bottom <= top:
            return None
        return left, top, right, bottom

    def fill(self, subpaths: list[SubPath], rgba, matrix: Matrix = IDENTITY) -> None:
        from PIL import Image, ImageChops, ImageDraw

        device = self._device(matrix, subpaths)
        box = self._box(device)
        if box is None or not rgba:
            return
        size = (box[2] - box[0], box[3] - box[1])
        mask = Image.new("1", size, 0)
        for points, _closed in device:
            if len(points) < 3:
                continue
            piece = Image.new("1", size, 0)
            ImageDraw.Draw(piece).polygon([(x - box[0], y - box[1]) for x, y in points], fill=1)
            mask = ImageChops.logical_xor(mask, piece)          # even-odd: overlapping sub-paths make holes
        self._composite(mask.convert("L"), box, rgba)

    def stroke(self, subpaths: list[SubPath], rgba, width: float, matrix: Matrix = IDENTITY) -> None:
        from PIL import Image, ImageDraw

        if not rgba or width <= 0:
            return
        device = self._device(matrix, subpaths)
        wide = width * matrix_scale(matrix) * self.ss
        if not math.isfinite(wide):
            return
        pixels = max(1, min(int(round(wide)), 2 * max(self.image.size)))     # wider than the canvas fills it anyway
        box = self._box(device, pixels)
        if box is None:
            return
        mask = Image.new("L", (box[2] - box[0], box[3] - box[1]), 0)
        draw = ImageDraw.Draw(mask)
        for points, closed in device:
            local = [(x - box[0], y - box[1]) for x, y in points]
            if closed and len(local) > 1:
                local.append(local[0])
            if len(local) == 1:
                x, y = local[0]
                draw.ellipse((x - pixels / 2, y - pixels / 2, x + pixels / 2, y + pixels / 2), fill=255)
            elif len(local) > 1:
                draw.line(local, fill=255, width=pixels, joint="curve")
                if pixels > 2 and not closed:                    # round caps
                    for x, y in (local[0], local[-1]):
                        draw.ellipse((x - pixels / 2, y - pixels / 2, x + pixels / 2, y + pixels / 2), fill=255)
        self._composite(mask, box, rgba)

    def text(self, x: float, y: float, text: str, size: float, rgba, matrix: Matrix = IDENTITY,
             anchor: str = "start", bold: bool = False) -> None:
        from PIL import Image, ImageDraw

        if not text or not rgba:
            return
        px, py = apply(matrix, x, y)
        pixels = size * matrix_scale(matrix) * self.ss
        if pixels < 2 or not all(math.isfinite(v) for v in (px, py, pixels)):
            return
        face = font(pixels, bold)
        anchor_code = {"middle": "ms", "end": "rs"}.get(anchor, "ls")
        try:
            left, top, right, bottom = face.getbbox(text, anchor=anchor_code)
        except (TypeError, ValueError):                      # bitmap font without anchors
            anchor_code = None
            left, top, right, bottom = face.getbbox(text)
        ox, oy = px * self.ss, py * self.ss
        box = (int(ox + left) - 2, int(oy + top) - 2, int(ox + right) + 3, int(oy + bottom) + 3)
        clipped = (max(0, box[0]), max(0, box[1]), min(self.image.width, box[2]), min(self.image.height, box[3]))
        if clipped[2] <= clipped[0] or clipped[3] <= clipped[1]:
            return
        mask = Image.new("L", (clipped[2] - clipped[0], clipped[3] - clipped[1]), 0)
        position = (ox - clipped[0], oy - clipped[1])
        if anchor_code:
            ImageDraw.Draw(mask).text(position, text, fill=255, font=face, anchor=anchor_code)
        else:
            ImageDraw.Draw(mask).text(position, text, fill=255, font=face)
        self._composite(mask, clipped, rgba)

    def paste(self, picture, x: float, y: float, width: float, height: float, matrix: Matrix = IDENTITY,
              opacity: float = 1.0) -> None:
        """An image placed in the axis-aligned box (x, y, width, height) after the matrix (rotation is not drawn)."""
        from PIL import Image

        x0, y0 = apply(matrix, x, y)
        x1, y1 = apply(matrix, x + width, y + height)
        if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
            return
        left, top = int(min(x0, x1) * self.ss), int(min(y0, y1) * self.ss)
        size = (max(1, int(abs(x1 - x0) * self.ss)), max(1, int(abs(y1 - y0) * self.ss)))
        if size[0] * size[1] > self.image.width * self.image.height * 4:
            return
        placed = picture.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
        if opacity < 1:
            placed.putalpha(placed.getchannel("A").point(lambda v: int(v * opacity)))
        layer = Image.new("RGBA", self.image.size, (0, 0, 0, 0))
        layer.paste(placed, (left, top))
        self.image.alpha_composite(layer)
        self.shapes += 1

    def result(self, background=None):
        """The final RGBA image (reduced to the target size); with a background colour, flattened onto it."""
        from PIL import Image

        image = self.image.resize((self.width, self.height), Image.Resampling.BOX) if self.ss > 1 else self.image
        if background:
            base = Image.new("RGBA", image.size, tuple(background[:3]) + (255,))
            base.alpha_composite(image)
            return base
        return image
