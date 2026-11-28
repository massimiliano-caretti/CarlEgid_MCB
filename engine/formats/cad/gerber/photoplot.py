"""Gerber (RS-274X / X2) layers: apertures, the command stream, regions and arcs, the layer description."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.cad.render import BoundingBox, arc_points

from engine.formats.cad.gerber.detection import GerberError, MAX_COMMANDS, MAX_FILE_BYTES, _read, function_from_name


# --------------------------------------------------------------------------- #
# Gerber
# --------------------------------------------------------------------------- #

@dataclass
class Aperture:
    code: str
    template: str                  # C R O P or a macro name
    params: list[float]
    uses: int = 0

    def size(self) -> float:
        """Nominal size in file units (diameter / larger side; a macro's first parameter)."""
        if self.template in ("R", "O") and len(self.params) >= 2:
            return max(self.params[0], self.params[1])
        return self.params[0] if self.params else 0.0

    def text(self, factor: float) -> str:
        names = {"C": "circle", "R": "rectangle", "O": "obround", "P": "polygon"}
        sizes = self.params[:1] if self.template == "P" else self.params[:2]   # P: a count follows (review 2026-10-29)
        dims = "x".join(f"{p * factor:.3f}".rstrip("0").rstrip(".") for p in sizes) if self.params else ""
        label = names.get(self.template, f"macro {self.template}")
        return f"{self.code} {label}{' ' + dims + ' mm' if dims else ''} ({self.uses} uses)"


@dataclass
class GerberLayer:
    name: str
    units: str = ""
    format: str = ""
    function: str = ""
    function_source: str = ""
    software: str = ""
    apertures: dict[str, Aperture] = field(default_factory=dict)
    macros: list[str] = field(default_factory=list)
    draws: int = 0
    arcs: int = 0
    flashes: int = 0
    regions: int = 0
    clear_shapes: int = 0
    shapes: list = field(default_factory=list)       # ("line", pts, width, dark) / ("flash", x, y, ap, dark) / ("region", pts, dark)
    box: BoundingBox = field(default_factory=BoundingBox)
    path_box: BoundingBox = field(default_factory=BoundingBox)     # centre lines only (an outline's real size)
    attributes: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    rs274d: bool = False
    ended: bool = False

    @property
    def factor(self) -> float:
        return 25.4 if self.units == "IN" else 1.0

    def size_mm(self) -> tuple[float, float]:
        width, height = self.box.size
        return width * self.factor, height * self.factor

    def board_size_mm(self) -> tuple[float, float]:
        """An outline's size: between the centres of its lines (the cutter follows them), not their outer edge."""
        width, height = (self.path_box if not self.path_box.empty else self.box).size
        return width * self.factor, height * self.factor


def _tokens(text: str):
    """(kind, body): 'ext' for each block inside % ... %, 'word' for the * terminated commands outside."""
    position, length, count = 0, len(text), 0
    while position < length:
        char = text[position]
        if char in " \r\n\t":
            position += 1
            continue
        count += 1
        if count > MAX_COMMANDS:
            raise GerberError(f"more than {MAX_COMMANDS:,} commands: too large to read")
        if char == "%":
            end = text.find("%", position + 1)
            if end < 0:
                raise GerberError("an extended command (%...%) is not closed: truncated file?")
            body = text[position + 1:end].replace("\r", "").replace("\n", "")
            for block in body.split("*"):
                if block:
                    yield "ext", block
            if body.startswith("AM"):
                yield "macro", body
            position = end + 1
        else:
            end = text.find("*", position)
            if end < 0:
                end = length
            yield "word", text[position:end].replace("\r", "").replace("\n", "").strip()
            position = end + 1


COORD = re.compile(r"([XYIJ])([+-]?\d+(?:\.\d*)?)")


class _GerberState:
    def __init__(self, layer: GerberLayer):
        self.layer = layer
        self.integer, self.decimals, self.zeros = 2, 4, "L"
        self.x = self.y = 0.0
        self.aperture: Aperture | None = None
        self.mode = "G01"
        self.quadrant = "G75"
        self.region = False
        self.contour: list[tuple[float, float]] = []
        self.dark = True
        self.last_d = ""

    def number(self, text: str) -> float:
        if "." in text:
            return float(text)
        sign = -1.0 if text.startswith("-") else 1.0
        digits = text.lstrip("+-")
        if self.zeros == "T":                          # trailing zeros omitted (deprecated): pad on the right
            digits = digits.ljust(self.integer + self.decimals, "0")
        # float, not int: a hostile 400-digit coordinate is then infinite (dropped from the extents), not an error
        return sign * float(digits or "0") / (10 ** self.decimals)


def read_gerber(path: Path, max_bytes: int = MAX_FILE_BYTES) -> GerberLayer:
    text = _read(path, max_bytes)
    layer = GerberLayer(path.name)
    state = _GerberState(layer)
    saw_format = False
    for kind, body in _tokens(text):
        if kind == "macro":
            continue
        if kind == "ext" and re.fullmatch(r"[\d$][^%]*", body):   # a primitive line inside an aperture macro
            continue
        if kind == "ext":
            if body.startswith("FS"):
                match = re.match(r"FS([LT]?)([AI]?)X(\d)(\d)Y(\d)(\d)", body)
                if not match:
                    raise GerberError(f"unreadable format statement %{body}%")
                state.zeros = match.group(1) or "L"
                state.integer, state.decimals = int(match.group(3)), int(match.group(4))
                layer.format = f"{state.integer}.{state.decimals}" + (", incremental" if match.group(2) == "I" else "")
                if match.group(2) == "I":
                    layer.problems.append("incremental coordinates (deprecated): positions may be wrong")
                saw_format = True
            elif body.startswith("MO"):
                layer.units = body[2:4]
            elif body.startswith("AD"):
                match = re.match(r"ADD(\d+)([^,]+),?(.*)", body)
                if match:
                    params = []
                    for value in match.group(3).split("X") if match.group(3) else []:
                        try:
                            number = float(value)
                        except ValueError:
                            break
                        if not math.isfinite(number):
                            break
                        params.append(number)
                    code = f"D{int(match.group(1))}"
                    layer.apertures[code] = Aperture(code, match.group(2), params)
            elif body.startswith("AM"):
                layer.macros.append(body[2:])
            elif body.startswith("LP"):
                state.dark = body[2:3] != "C"
            elif body.startswith("TF"):
                key, _, value = body[2:].partition(",")
                layer.attributes[key.lstrip(".")] = value
            elif body.startswith("IP") and body[2:5] == "NEG":
                layer.problems.append("negative image polarity (%IPNEG): the preview is not inverted")
            continue
        _word(state, body)
        if layer.ended:
            break
    if not saw_format:
        if re.search(r"D\d{2,}", text) and not layer.apertures:
            layer.rs274d = True
            return layer
        raise GerberError(f"{path.name}: no format statement (%FS...%): not an RS-274X Gerber file")
    function = layer.attributes.get("FileFunction", "")
    if function:
        layer.function, layer.function_source = function.replace(",", ", "), "X2 attribute"
    else:
        layer.function, layer.function_source = function_from_name(path.name), "file name"
    software = layer.attributes.get("GenerationSoftware", "")
    layer.software = software.replace(",", " ")
    if not layer.ended:
        layer.problems.append("no end of file (M02): truncated file?")
    return layer


def _word(state: _GerberState, word: str) -> None:
    layer = state.layer
    if not word or word.startswith("G04") or word.startswith("G4 "):
        return
    if word in ("M02", "M00", "M2", "M0"):
        layer.ended = True
        return
    for code in re.findall(r"G0*(\d+)", word):
        number = int(code)
        if number in (1, 2, 3):
            state.mode = f"G0{number}"
        elif number in (74, 75):
            state.quadrant = f"G{number}"
        elif number == 36:
            state.region, state.contour = True, []
        elif number == 37:
            _close_contour(state)
            state.region = False
    select = re.search(r"(?:G54)?D(\d+)$", word)
    if select and int(select.group(1)) >= 10 and not COORD.search(word):
        state.aperture = layer.apertures.get(f"D{int(select.group(1))}")
        if state.aperture is None:
            layer.problems.append(f"aperture D{int(select.group(1))} used but not defined")
        return
    coords = dict(COORD.findall(word))
    operation = re.search(r"D0*([123])$", word)
    d = f"D0{operation.group(1)}" if operation else (state.last_d if coords else "")
    if not d:
        return
    state.last_d = d
    x = state.number(coords["X"]) if "X" in coords else state.x
    y = state.number(coords["Y"]) if "Y" in coords else state.y
    if d == "D02":
        if state.region:
            _close_contour(state)
            state.contour = [(x, y)]
    elif d == "D01":
        points = [(state.x, state.y), (x, y)]
        if state.mode in ("G02", "G03"):
            i = state.number(coords["I"]) if "I" in coords else 0.0
            j = state.number(coords["J"]) if "J" in coords else 0.0
            points = _arc(state, x, y, i, j)
            layer.arcs += 1
        if state.region:
            if not state.contour:
                state.contour = [(state.x, state.y)]
            state.contour.extend(points[1:])
        else:
            width = state.aperture.size() if state.aperture else 0.0
            if state.aperture:
                state.aperture.uses += 1
            layer.draws += 1
            layer.shapes.append(("line", points, width, state.dark))
            for px, py in points:
                layer.box.add_circle(px, py, width / 2)
                layer.path_box.add(px, py)
            layer.clear_shapes += 0 if state.dark else 1
    elif d == "D03":
        if state.aperture:
            state.aperture.uses += 1
        layer.flashes += 1
        size = state.aperture.size() if state.aperture else 0.0
        layer.shapes.append(("flash", x, y, state.aperture, state.dark))
        layer.box.add_circle(x, y, size / 2)
        layer.clear_shapes += 0 if state.dark else 1
    state.x, state.y = x, y


def _arc(state: _GerberState, x: float, y: float, i: float, j: float) -> list[tuple[float, float]]:
    sx, sy = state.x, state.y
    if not all(map(math.isfinite, (sx, sy, x, y, i, j))):         # int(nan) in arc_points (review 2026-10-29)
        raise GerberError("an arc with a coordinate too large to read")
    clockwise = state.mode == "G02"
    if state.quadrant == "G74":                        # single quadrant: unsigned offsets, sweep at most 90 degrees
        best = None
        for ci, cj in ((i, j), (-i, j), (i, -j), (-i, -j)):
            cx, cy = sx + ci, sy + cj
            r1, r2 = math.hypot(sx - cx, sy - cy), math.hypot(x - cx, y - cy)
            sweep = _sweep(cx, cy, sx, sy, x, y, clockwise)
            score = abs(r1 - r2) + (0 if sweep <= math.pi / 2 + 1e-6 else 1e9)
            if best is None or score < best[0]:
                best = (score, cx, cy)
        cx, cy = best[1], best[2]
    else:
        cx, cy = sx + i, sy + j
    radius = math.hypot(sx - cx, sy - cy)
    start = math.degrees(math.atan2(sy - cy, sx - cx))
    end = math.degrees(math.atan2(y - cy, x - cx))
    if abs(sx - x) < 1e-12 and abs(sy - y) < 1e-12:    # same start and end: a full circle
        end = start
    return arc_points(cx, cy, radius, start, end, ccw=not clockwise)


def _sweep(cx, cy, sx, sy, ex, ey, clockwise: bool) -> float:
    a = math.atan2(sy - cy, sx - cx)
    b = math.atan2(ey - cy, ex - cx)
    sweep = (b - a) % (2 * math.pi)
    return (2 * math.pi - sweep) % (2 * math.pi) if clockwise else sweep


def _close_contour(state: _GerberState) -> None:
    if len(state.contour) >= 3:
        state.layer.regions += 1
        state.layer.shapes.append(("region", list(state.contour), state.dark))
        for px, py in state.contour:
            state.layer.box.add(px, py)
            state.layer.path_box.add(px, py)
    state.contour = []


def describe_gerber(layer: GerberLayer, max_apertures: int = 60) -> str:
    if layer.rs274d:
        return (f"{layer.name}: old RS-274D Gerber (no format statement or apertures inside: they were in a separate "
                "aperture file). Ask the board maker or re-export it as RS-274X (extended Gerber) from the PCB program.")
    units = {"MM": "millimetres", "IN": "inches"}.get(layer.units, "units not stated (assumed millimetres)")
    width, height = layer.size_mm()
    lines = [f"Gerber RS-274X {layer.name}: {layer.function or 'layer function unknown'}"
             f"{' (from the ' + layer.function_source + ')' if layer.function else ''}",
             f"Units: {units}, coordinate format {layer.format}"
             + (f", written by {layer.software}" if layer.software else "")]
    if layer.box.empty:
        lines.append("No shapes (an empty layer)")
    else:
        b = layer.box
        f = layer.factor
        lines.append(f"Extents: {width:.3f} x {height:.3f} mm (from ({b.xmin * f:.3f}, {b.ymin * f:.3f}) to "
                     f"({b.xmax * f:.3f}, {b.ymax * f:.3f}) mm)")
    lines.append(f"{layer.draws} draws ({layer.arcs} arcs), {layer.flashes} flashes, {layer.regions} regions"
                 + (f", {layer.clear_shapes} clear-polarity shapes" if layer.clear_shapes else ""))
    if layer.apertures:
        lines.append(f"Apertures ({len(layer.apertures)}): " + "; ".join(
            a.text(layer.factor) for a in list(layer.apertures.values())[:max_apertures]))
    if layer.macros:
        lines.append("Aperture macros: " + ", ".join(m.split("*")[0] for m in layer.macros[:20])
                     + " (drawn at a nominal size in the preview)")
    if "Profile" in layer.function and not layer.box.empty:
        board_w, board_h = layer.board_size_mm()
        lines.append(f"Board size (outline layer, centre of the lines): {board_w:.2f} x {board_h:.2f} mm")
    if layer.problems:
        lines.append("Problems: " + "; ".join(dict.fromkeys(layer.problems)))
    return "\n".join(lines)
