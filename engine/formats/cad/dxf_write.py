"""
Writing DXF drawings for laser cutting, CNC and CAD programs: ASCII R12 (AC1009, the most widely accepted by laser
and CNC software) or R2000 (AC1015, with LWPOLYLINE and $INSUNITS).

The drawing is given as JSON (write_drawing):
  units: mm | cm | m | in | ft | unitless       (R2000 stores it in $INSUNITS; R12 has no unit field: the tool says so)
  layers: {"CUT": {"color": 1}, "ENGRAVE": {"color": 5}}     (AutoCAD colour index 1-255)
  entities: [
    {"type": "line", "start": [x, y], "end": [x, y]},
    {"type": "polyline", "points": [[x, y], ...], "closed": true, "bulges": [0, 0.414, ...]},
    {"type": "rectangle", "corner": [x, y], "size": [w, h]}          (a closed polyline)
    {"type": "circle", "center": [x, y], "radius": r},
    {"type": "arc", "center": [x, y], "radius": r, "start_angle": 0, "end_angle": 90}   (degrees, counter-clockwise)
    {"type": "text", "at": [x, y], "height": h, "text": "...", "rotation": 0},
  ]  each with an optional "layer" (default "0").
Before the file is written, the outline check of engine/formats/cad/dxf/ runs on the cut layers (all layers holding
geometry, or the ones named in check_layers); with require_closed an open outline refuses the write. The written file
is read back by CarlEgid's DXF reader; no CAD program opened it here (the tool result says so).

Text is encoded as the ANSI code page DXF R12-R2000 expect: anything outside ASCII is written as \\U+XXXX.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from engine.formats.cad.dxf import UNIT_NAMES, DxfError, OutlineReport, outline_check, parse_drawing, shapes_of

MAX_ENTITIES = 100_000
LAYER_NAME = re.compile(r"^[^<>/\\\":;?*|=`]{1,255}$")
VERSIONS = {"r12": "AC1009", "r2000": "AC1015"}


@dataclass
class Written:
    text: str
    counts: dict[str, int] = field(default_factory=dict)
    report: OutlineReport | None = None
    warnings: list[str] = field(default_factory=list)
    version: str = "R12"


def _number(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise DxfError(f"not a number: {value!r}") from None
    if not math.isfinite(number) or abs(number) > 1e12:
        raise DxfError(f"number out of range: {value!r}")
    return number


def _point(value, name: str) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        raise DxfError(f"{name} must be [x, y]")
    return _number(value[0]), _number(value[1])


def _fmt(value: float) -> str:
    text = f"{value:.10f}".rstrip("0").rstrip(".")
    return "0.0" if text in ("", "-0") else (text if "." in text else text + ".0")


def _ansi(text: str) -> str:
    """ASCII with \\U+XXXX escapes; a character beyond U+FFFF (an emoji) has no 4-digit escape: written as "?"."""
    return "".join(c if 32 <= ord(c) < 127 else " " if c in "\r\n\t" else "?" if ord(c) > 0xFFFF
                   else f"\\U+{ord(c):04X}" for c in str(text))


class _Out:
    def __init__(self, r2000: bool):
        self.lines: list[str] = []
        self.r2000 = r2000
        self.handle = 0x20

    def pair(self, code: int, value) -> None:
        self.lines.append(f"{code:>3}")
        self.lines.append(_fmt(value) if isinstance(value, float) else str(value))

    def pairs(self, *items) -> None:
        for code, value in items:
            self.pair(code, value)

    def new_handle(self) -> str:
        self.handle += 1
        return f"{self.handle:X}"

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def _normalise(spec: dict) -> tuple[list[dict], dict[str, int]]:
    raw = spec.get("entities")
    if not isinstance(raw, list) or not raw:
        raise DxfError("entities must be a non-empty list")
    if len(raw) > MAX_ENTITIES:
        raise DxfError(f"at most {MAX_ENTITIES:,} entities")
    layers: dict[str, int] = {"0": 7}
    if not isinstance(spec.get("layers") or {}, dict):
        raise DxfError("layers must be an object: {\"CUT\": {\"color\": 1}}")
    for name, options in (spec.get("layers") or {}).items():
        colour = int(_number((options or {}).get("color", (options or {}).get("colour", 7)))) if isinstance(options, dict) \
            else int(_number(options))
        layers[str(name)] = max(1, min(255, colour))
    entities = []
    for number, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise DxfError(f"entity {number} is not an object")
        kind = str(item.get("type") or "").lower()
        layer = str(item.get("layer") or "0")
        if not LAYER_NAME.match(layer):
            raise DxfError(f"entity {number}: invalid layer name {layer!r}")
        layers.setdefault(layer, 7)
        try:
            entities.append(_entity(kind, item, layer))
        except DxfError as exc:
            raise DxfError(f"entity {number} ({kind or '?'}): {exc}") from None
    return entities, layers


def _entity(kind: str, item: dict, layer: str) -> dict:
    if kind == "line":
        return {"type": "line", "layer": layer, "start": _point(item.get("start"), "start"),
                "end": _point(item.get("end"), "end")}
    if kind in ("polyline", "rectangle"):
        if kind == "rectangle":
            x, y = _point(item.get("corner") or item.get("from"), "corner")
            if item.get("size") is not None:
                w, h = _point(item.get("size"), "size")
            else:
                x2, y2 = _point(item.get("to"), "to")
                w, h = x2 - x, y2 - y
            if abs(w) <= 0 or abs(h) <= 0:
                raise DxfError("a rectangle needs a non-zero size")
            points, closed, bulges = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True, [0.0] * 4
        else:
            raw = item.get("points")
            if not isinstance(raw, list) or len(raw) < 2:
                raise DxfError("points must be a list of at least two [x, y]")
            points = [_point(p, "point") for p in raw]
            closed = bool(item.get("closed"))
            bulges = [_number(b) for b in (item.get("bulges") or [])] + [0.0] * len(points)
            bulges = bulges[:len(points)]
        return {"type": "polyline", "layer": layer, "points": points, "closed": closed, "bulges": bulges}
    if kind in ("circle", "arc"):
        radius = _number(item.get("radius"))
        if radius <= 0:
            raise DxfError("radius must be positive")
        entity = {"type": kind, "layer": layer, "center": _point(item.get("center"), "center"), "radius": radius}
        if kind == "arc":
            entity["start"] = _number(item.get("start_angle", 0)) % 360
            entity["end"] = _number(item.get("end_angle", 360)) % 360
        return entity
    if kind == "text":
        text = str(item.get("text") or "")
        if not text:
            raise DxfError("text is empty")
        height = _number(item.get("height", 2.5))
        if height <= 0:
            raise DxfError("height must be positive")
        return {"type": "text", "layer": layer, "at": _point(item.get("at"), "at"), "height": height,
                "text": text.replace("\n", " ")[:250], "rotation": _number(item.get("rotation", 0))}
    raise DxfError("unknown type: use line, polyline, rectangle, circle, arc or text")


def _bounds(entities: list[dict]) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for e in entities:
        if e["type"] == "line":
            xs += [e["start"][0], e["end"][0]]
            ys += [e["start"][1], e["end"][1]]
        elif e["type"] == "polyline":
            xs += [p[0] for p in e["points"]]
            ys += [p[1] for p in e["points"]]
        elif e["type"] in ("circle", "arc"):
            xs += [e["center"][0] - e["radius"], e["center"][0] + e["radius"]]
            ys += [e["center"][1] - e["radius"], e["center"][1] + e["radius"]]
        else:
            xs.append(e["at"][0])
            ys.append(e["at"][1])
    return min(xs), min(ys), max(xs), max(ys)


def write_drawing(spec: dict) -> Written:
    version = str(spec.get("version") or "r12").lower().replace(" ", "")
    if version not in VERSIONS:
        raise DxfError("version must be R12 or R2000")
    units_name = str(spec.get("units") or "mm").lower()
    if units_name not in UNIT_NAMES:
        raise DxfError(f"units must be one of {', '.join(sorted(UNIT_NAMES))}")
    entities, layers = _normalise(spec)
    r2000 = version == "r2000"
    out = _Out(r2000)
    bounds = _bounds(entities)
    _header(out, VERSIONS[version], UNIT_NAMES[units_name], bounds)
    owner = _tables(out, layers)
    _blocks(out, owner)
    out.pairs((0, "SECTION"), (2, "ENTITIES"))
    counts: dict[str, int] = {}
    for entity in entities:
        _write_entity(out, entity, owner.get("model", ""))
        counts[entity["type"]] = counts.get(entity["type"], 0) + 1
    out.pairs((0, "ENDSEC"))
    if r2000:
        _objects(out, owner)
    out.pair(0, "EOF")
    if r2000:                                        # the next free handle, now that every object has one
        index = out.lines.index("$HANDSEED")
        out.lines[index + 2] = f"{out.handle + 1:X}"
    written = Written(out.text(), counts, version="R2000" if r2000 else "R12")
    if not r2000 and units_name not in ("mm", "millimetres", "millimeters"):
        written.warnings.append(f"R12 has no unit field: the numbers are in {units_name}; tell the laser/CNC "
                                "software which unit to import with (or write R2000).")
    elif not r2000:
        written.warnings.append("R12 has no unit field: import it as millimetres in the laser/CNC software.")
    return written


def _header(out: _Out, acad: str, units: int, bounds) -> None:
    out.pairs((0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, acad))
    if out.r2000:
        out.pairs((9, "$HANDSEED"), (5, "FFFF"), (9, "$INSUNITS"), (70, units),
                  (9, "$MEASUREMENT"), (70, 0 if units in (1, 2, 10) else 1))
    out.pairs((9, "$INSBASE"), (10, 0.0), (20, 0.0), (30, 0.0),
              (9, "$EXTMIN"), (10, float(bounds[0])), (20, float(bounds[1])), (30, 0.0),
              (9, "$EXTMAX"), (10, float(bounds[2])), (20, float(bounds[3])), (30, 0.0))
    out.pairs((0, "ENDSEC"))
    if out.r2000:
        out.pairs((0, "SECTION"), (2, "CLASSES"), (0, "ENDSEC"))


def _table(out: _Out, name: str, count: int, extra=()) -> str:
    handle = out.new_handle() if out.r2000 else ""
    out.pairs((0, "TABLE"), (2, name))
    if out.r2000:
        out.pairs((5, handle), (330, "0"), (100, "AcDbSymbolTable"))
    out.pair(70, count)
    if out.r2000:
        out.pairs(*extra)
    return handle


def _record(out: _Out, kind: str, table: str, subclass: str, handle_code: int = 5) -> str:
    out.pair(0, kind)
    handle = ""
    if out.r2000:
        handle = out.new_handle()
        out.pairs((handle_code, handle), (330, table), (100, "AcDbSymbolTableRecord"), (100, subclass))
    return handle


def _tables(out: _Out, layers: dict[str, int]) -> dict[str, str]:
    owner: dict[str, str] = {}
    out.pairs((0, "SECTION"), (2, "TABLES"))
    if out.r2000:
        table = _table(out, "VPORT", 1)
        _record(out, "VPORT", table, "AcDbViewportTableRecord")
        out.pairs((2, "*Active"), (70, 0), (10, 0.0), (20, 0.0), (11, 1.0), (21, 1.0), (12, 0.0), (22, 0.0),
                  (13, 0.0), (23, 0.0), (14, 10.0), (24, 10.0), (15, 10.0), (25, 10.0), (16, 0.0), (26, 0.0),
                  (36, 1.0), (17, 0.0), (27, 0.0), (37, 0.0), (40, 100.0), (41, 1.5), (42, 50.0), (43, 0.0),
                  (44, 0.0), (50, 0.0), (51, 0.0), (71, 0), (72, 100), (73, 1), (74, 3), (75, 0), (76, 0), (77, 0),
                  (78, 0))
        out.pairs((0, "ENDTAB"))
    names = ["ByBlock", "ByLayer", "Continuous"] if out.r2000 else ["CONTINUOUS"]
    table = _table(out, "LTYPE", len(names))
    for name in names:
        _record(out, "LTYPE", table, "AcDbLinetypeTableRecord")
        out.pairs((2, name), (70, 0), (3, "Solid line" if name.lower() == "continuous" else ""), (72, 65), (73, 0),
                  (40, 0.0))
    out.pairs((0, "ENDTAB"))
    table = _table(out, "LAYER", len(layers))
    for name, colour in layers.items():
        _record(out, "LAYER", table, "AcDbLayerTableRecord")
        out.pairs((2, _ansi(name)), (70, 0), (62, colour), (6, "Continuous" if out.r2000 else "CONTINUOUS"))
        if out.r2000:
            out.pair(370, -3)
    out.pairs((0, "ENDTAB"))
    table = _table(out, "STYLE", 1)
    _record(out, "STYLE", table, "AcDbTextStyleTableRecord")
    out.pairs((2, "Standard" if out.r2000 else "STANDARD"), (70, 0), (40, 0.0), (41, 1.0), (50, 0.0), (71, 0),
              (42, 2.5), (3, "txt"), (4, ""))
    out.pairs((0, "ENDTAB"))
    if out.r2000:
        for name in ("VIEW", "UCS"):
            _table(out, name, 0)
            out.pairs((0, "ENDTAB"))
        table = _table(out, "APPID", 1)
        _record(out, "APPID", table, "AcDbRegAppTableRecord")
        out.pairs((2, "ACAD"), (70, 0), (0, "ENDTAB"))
        table = _table(out, "DIMSTYLE", 1, ((100, "AcDbDimStyleTable"),))
        _record(out, "DIMSTYLE", table, "AcDbDimStyleTableRecord", handle_code=105)
        out.pairs((2, "Standard"), (70, 0), (0, "ENDTAB"))
        table = _table(out, "BLOCK_RECORD", 2)
        owner["model"] = _record(out, "BLOCK_RECORD", table, "AcDbBlockTableRecord")
        out.pair(2, "*Model_Space")
        owner["paper"] = _record(out, "BLOCK_RECORD", table, "AcDbBlockTableRecord")
        out.pairs((2, "*Paper_Space"), (0, "ENDTAB"))
    out.pairs((0, "ENDSEC"))
    return owner


def _blocks(out: _Out, owner: dict[str, str]) -> None:
    out.pairs((0, "SECTION"), (2, "BLOCKS"))
    if out.r2000:
        for space, key in (("*Model_Space", "model"), ("*Paper_Space", "paper")):
            out.pairs((0, "BLOCK"), (5, out.new_handle()), (330, owner[key]), (100, "AcDbEntity"))
            if key == "paper":
                out.pair(67, 1)
            out.pairs((8, "0"), (100, "AcDbBlockBegin"), (2, space), (70, 0), (10, 0.0), (20, 0.0), (30, 0.0),
                      (3, space), (1, ""))
            out.pairs((0, "ENDBLK"), (5, out.new_handle()), (330, owner[key]), (100, "AcDbEntity"))
            if key == "paper":
                out.pair(67, 1)
            out.pairs((8, "0"), (100, "AcDbBlockEnd"))
    out.pairs((0, "ENDSEC"))


def _start(out: _Out, kind: str, layer: str, owner: str, subclass: str) -> None:
    out.pair(0, kind)
    if out.r2000:
        out.pairs((5, out.new_handle()), (330, owner), (100, "AcDbEntity"))
    out.pair(8, _ansi(layer))
    if out.r2000:
        out.pair(100, subclass)


def _write_entity(out: _Out, e: dict, owner: str) -> None:
    kind = e["type"]
    if kind == "line":
        _start(out, "LINE", e["layer"], owner, "AcDbLine")
        out.pairs((10, e["start"][0]), (20, e["start"][1]), (30, 0.0), (11, e["end"][0]), (21, e["end"][1]), (31, 0.0))
    elif kind == "polyline":
        points, bulges = e["points"], e["bulges"]
        if out.r2000:
            _start(out, "LWPOLYLINE", e["layer"], owner, "AcDbPolyline")
            out.pairs((90, len(points)), (70, 1 if e["closed"] else 0), (43, 0.0))
            for (x, y), bulge in zip(points, bulges):
                out.pairs((10, x), (20, y))
                if bulge:
                    out.pair(42, bulge)
        else:
            _start(out, "POLYLINE", e["layer"], owner, "")
            out.pairs((66, 1), (10, 0.0), (20, 0.0), (30, 0.0), (70, 1 if e["closed"] else 0))
            for (x, y), bulge in zip(points, bulges):
                out.pairs((0, "VERTEX"), (8, _ansi(e["layer"])), (10, x), (20, y), (30, 0.0))
                if bulge:
                    out.pair(42, bulge)
            out.pairs((0, "SEQEND"), (8, _ansi(e["layer"])))
    elif kind == "circle":
        _start(out, "CIRCLE", e["layer"], owner, "AcDbCircle")
        out.pairs((10, e["center"][0]), (20, e["center"][1]), (30, 0.0), (40, e["radius"]))
    elif kind == "arc":
        _start(out, "ARC", e["layer"], owner, "AcDbCircle")
        out.pairs((10, e["center"][0]), (20, e["center"][1]), (30, 0.0), (40, e["radius"]))
        if out.r2000:
            out.pair(100, "AcDbArc")
        out.pairs((50, e["start"]), (51, e["end"]))
    else:
        _start(out, "TEXT", e["layer"], owner, "AcDbText")
        out.pairs((10, e["at"][0]), (20, e["at"][1]), (30, 0.0), (40, e["height"]), (1, _ansi(e["text"])),
                  (50, e["rotation"]), (7, "Standard" if out.r2000 else "STANDARD"))
        if out.r2000:
            out.pair(100, "AcDbText")


def _objects(out: _Out, owner: dict[str, str]) -> None:
    root, group = out.new_handle(), out.new_handle()
    out.pairs((0, "SECTION"), (2, "OBJECTS"),
              (0, "DICTIONARY"), (5, root), (330, "0"), (100, "AcDbDictionary"), (281, 1), (3, "ACAD_GROUP"),
              (350, group),
              (0, "DICTIONARY"), (5, group), (330, root), (100, "AcDbDictionary"), (281, 1),
              (0, "ENDSEC"))


def checked(spec: dict, written: Written) -> Written:
    """The text read back by CarlEgid's reader + the outline check of the cut layers."""
    drawing = parse_drawing(written.text)
    shapes = shapes_of(drawing)
    if len(drawing.model_entities()) != sum(written.counts.values()):
        raise DxfError("the file written does not read back with the same number of entities")
    layers = spec.get("check_layers")
    if layers is not None and not isinstance(layers, list):
        raise DxfError("check_layers must be a list of layer names")
    tolerance = spec.get("tolerance")
    written.report = outline_check(shapes, [str(name) for name in layers] if layers else None,
                                   _number(tolerance) if tolerance is not None else None)
    if spec.get("require_closed") and not written.report.ok:
        raise DxfError("require_closed: the outline is not closed, nothing written.\n"
                       + written.report.text(str(spec.get("units") or "mm")))
    return written


def create(spec: dict) -> Written:
    return checked(spec, write_drawing(spec))
