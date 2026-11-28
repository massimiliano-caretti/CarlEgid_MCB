"""
Technical drawing sheets: an ISO 5457 sheet (A4-A0, landscape or portrait; 20 mm filing margin on the left, 10 mm on
the other sides) with an ISO 7200 title block, one or more views of the part placed at a scale, and dimensions drawn
as extension lines, a dimension line, arrowheads and the value. The value of a dimension is COMPUTED from the part
coordinates (true size, not the scaled drawing), so it cannot disagree with the geometry; a text given by the user
(e.g. "Ø20 H7") replaces only the label, and the computed size is kept in the report.

The result is the entity list of engine/formats/cad/dxf_write.py (lines, polylines, circles, arcs, text on layers FRAME,
TITLE, OUTLINE, CENTER, HIDDEN, DIM): the create_dxf machinery writes the DXF (R12 / R2000) and its preview, and
the tool adds a PDF of the preview. Projection method, general tolerances and the "not checked by an engineer" field
are written in the title block.
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any, Sequence

SHEETS = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594), "A0": (1189, 841)}
LAYERS = {"FRAME": {"color": 7}, "TITLE": {"color": 7}, "OUTLINE": {"color": 7}, "HIDDEN": {"color": 8},
          "CENTER": {"color": 1}, "DIM": {"color": 3}, "TEXT": {"color": 7}}
GEOMETRY = ("line", "polyline", "rectangle", "circle", "arc", "text")


class DrawingError(ValueError):
    pass


def _xy(point: Sequence[Any]) -> tuple[float, float]:
    if not isinstance(point, (list, tuple)) or len(point) < 2:
        raise DrawingError(f"a point is [x, y], got {point!r}")
    return float(point[0]), float(point[1])


def _transform(entity: dict, origin: tuple[float, float], scale: float) -> dict:
    """An entity of the part (mm, part coordinates) placed on the sheet."""
    kind = str(entity.get("type") or "")
    if kind not in GEOMETRY:
        raise DrawingError(f"entity type {kind!r}: {', '.join(GEOMETRY)}")

    def place(point: Sequence[Any]) -> list[float]:
        x, y = _xy(point)
        return [origin[0] + x * scale, origin[1] + y * scale]

    out = {"type": kind, "layer": entity.get("layer") or ("TEXT" if kind == "text" else "OUTLINE")}
    if kind == "line":
        out.update(start=place(entity["start"]), end=place(entity["end"]))
    elif kind == "polyline":
        out.update(points=[place(p) for p in entity["points"]], closed=bool(entity.get("closed")))
        if entity.get("bulges"):
            out["bulges"] = entity["bulges"]
    elif kind == "rectangle":
        w, h = _xy(entity["size"])
        out.update(corner=place(entity["corner"]), size=[w * scale, h * scale])
    elif kind in ("circle", "arc"):
        out.update(center=place(entity["center"]), radius=float(entity["radius"]) * scale)
        if kind == "arc":
            out.update(start_angle=float(entity.get("start_angle", 0)), end_angle=float(entity.get("end_angle", 90)))
    else:
        out.update(at=place(entity["at"]), text=str(entity.get("text", "")), height=float(entity.get("height", 3.5)),
                   rotation=float(entity.get("rotation", 0)))
    return out


def _arrow(tip: tuple[float, float], direction: tuple[float, float], size: float = 3.0) -> dict:
    dx, dy = direction
    norm = math.hypot(dx, dy) or 1.0
    ux, uy = dx / norm, dy / norm
    back = (tip[0] - ux * size, tip[1] - uy * size)
    half = size / 6
    return {"type": "polyline", "layer": "DIM", "closed": True,
            "points": [list(tip), [back[0] - uy * half, back[1] + ux * half], [back[0] + uy * half, back[1] - ux * half]]}


def _fmt(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def dimension(spec: dict, origin: tuple[float, float], scale: float, text_height: float = 3.5) -> tuple[list[dict], dict]:
    """
    linear {from, to, offset (mm on the sheet, + = left of from->to), orientation: aligned | horizontal | vertical,
    text}; diameter / radius {center, radius, angle (deg), text}; values from the part coordinates.
    """
    kind = str(spec.get("type") or "linear")
    entities: list[dict] = []
    if kind == "linear":
        p1, p2 = _xy(spec["from"]), _xy(spec["to"])
        orientation = str(spec.get("orientation") or "aligned")
        if orientation == "horizontal":
            value, direction = abs(p2[0] - p1[0]), (1.0, 0.0)
        elif orientation == "vertical":
            value, direction = abs(p2[1] - p1[1]), (0.0, 1.0)
        else:
            value = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
            direction = ((p2[0] - p1[0]) / (value or 1), (p2[1] - p1[1]) / (value or 1))
        if value <= 0:
            raise DrawingError("a dimension between coincident points")
        a = (origin[0] + p1[0] * scale, origin[1] + p1[1] * scale)
        b = (origin[0] + p2[0] * scale, origin[1] + p2[1] * scale)
        normal = (-direction[1], direction[0])
        offset = float(spec.get("offset", 10))
        # dimension line through the offset point, parallel to `direction`
        base = (a[0] + normal[0] * offset, a[1] + normal[1] * offset)
        along_b = (b[0] - base[0]) * direction[0] + (b[1] - base[1]) * direction[1]
        d1 = base
        d2 = (base[0] + direction[0] * along_b, base[1] + direction[1] * along_b)
        gap = 1.5
        for start, end in ((a, d1), (b, d2)):
            vx, vy = end[0] - start[0], end[1] - start[1]
            length = math.hypot(vx, vy)
            if length > gap:
                ux, uy = vx / length, vy / length
                entities.append({"type": "line", "layer": "DIM", "start": [start[0] + ux * gap, start[1] + uy * gap],
                                 "end": [end[0] + ux * 2, end[1] + uy * 2]})
        entities.append({"type": "line", "layer": "DIM", "start": list(d1), "end": list(d2)})
        entities.append(_arrow(d1, (d1[0] - d2[0], d1[1] - d2[1])))
        entities.append(_arrow(d2, (d2[0] - d1[0], d2[1] - d1[1])))
        label = str(spec.get("text") or _fmt(value))
        middle = ((d1[0] + d2[0]) / 2 + normal[0] * 1.5, (d1[1] + d2[1]) / 2 + normal[1] * 1.5)
        angle = math.degrees(math.atan2(direction[1], direction[0]))
        if angle > 90 or angle <= -90:
            angle -= 180 * (1 if angle > 0 else -1)
        width = len(label) * text_height * 0.6
        entities.append({"type": "text", "layer": "DIM", "text": label, "height": text_height, "rotation": angle,
                         "at": [middle[0] - math.cos(math.radians(angle)) * width / 2,
                                middle[1] - math.sin(math.radians(angle)) * width / 2]})
        return entities, {"type": "linear", "value_mm": value, "label": label}
    if kind in ("diameter", "radius"):
        centre = _xy(spec["center"])
        radius = float(spec["radius"])
        angle = math.radians(float(spec.get("angle", 45)))
        c = (origin[0] + centre[0] * scale, origin[1] + centre[1] * scale)
        r = radius * scale
        tip = (c[0] + r * math.cos(angle), c[1] + r * math.sin(angle))
        tail = (c[0] - r * math.cos(angle), c[1] - r * math.sin(angle)) if kind == "diameter" else c
        outside = (tip[0] + 8 * math.cos(angle), tip[1] + 8 * math.sin(angle))
        entities.append({"type": "line", "layer": "DIM", "start": list(tail), "end": list(outside)})
        entities.append(_arrow(tip, (math.cos(angle), math.sin(angle))))
        if kind == "diameter":
            entities.append(_arrow(tail, (-math.cos(angle), -math.sin(angle))))
        value = 2 * radius if kind == "diameter" else radius
        label = str(spec.get("text") or (("Ø" if kind == "diameter" else "R") + _fmt(value)))
        entities.append({"type": "text", "layer": "DIM", "text": label, "height": text_height,
                         "at": [outside[0] + 1, outside[1] + 1]})
        return entities, {"type": kind, "value_mm": value, "label": label}
    raise DrawingError("dimension type: linear, diameter, radius")


def title_block(x0: float, y0: float, fields: dict) -> list[dict]:
    """ISO 7200-style block, 180 x 40 mm, its lower right corner at (x0, y0)."""
    left, bottom = x0 - 180, y0
    rows = [("TITLE", fields.get("title", "")), ("DRAWING No.", fields.get("number", "")),
            ("MATERIAL", fields.get("material", "")), ("SCALE", fields.get("scale", "")),
            ("UNITS / PROJECTION", f"mm — {fields.get('projection', 'first angle (ISO E)')}"),
            ("GENERAL TOLERANCES", fields.get("tolerances", "ISO 2768-mK")),
            ("DRAWN BY / DATE", f"{fields.get('author', 'CarlEgid')} / {fields.get('date', date.today().isoformat())}"),
            ("CHECKED BY", fields.get("checked", "not checked by an engineer")),
            ("SHEET / REV.", f"{fields.get('sheet', '1/1')} / {fields.get('revision', 'A')}")]
    height = 40.0
    row_h = height / len(rows)
    out: list[dict] = [{"type": "rectangle", "layer": "TITLE", "corner": [left, bottom], "size": [180, height]},
                       {"type": "line", "layer": "TITLE", "start": [left + 50, bottom], "end": [left + 50,
                                                                                               bottom + height]}]
    for i, (label, value) in enumerate(rows):
        y = bottom + height - (i + 1) * row_h
        if i < len(rows) - 1:
            out.append({"type": "line", "layer": "TITLE", "start": [left, y], "end": [left + 180, y]})
        out.append({"type": "text", "layer": "TITLE", "at": [left + 1.5, y + 1.2], "height": 2.2, "text": label})
        if str(value).strip():
            out.append({"type": "text", "layer": "TITLE", "at": [left + 52, y + 1.0], "height": 2.8 if i else 3.2,
                        "text": str(value)[:70]})
    return out


def sheet(size: str = "A3", orientation: str = "landscape", views: Sequence[dict] = (),
          dimensions: Sequence[dict] = (), title: dict | None = None, notes: Sequence[str] = ()) -> dict:
    """
    The entity list of a drawing sheet. views [{name, origin [x, y] on the sheet (mm), scale (e.g. 0.5 or "1:2"),
    entities [...] in part mm}]; dimensions [{view (name or index), ...dimension spec in part mm}].
    """
    key = size.upper()
    if key not in SHEETS:
        raise DrawingError(f"sheet {size!r}: {', '.join(SHEETS)}")
    w, h = SHEETS[key]
    if orientation == "portrait":
        w, h = h, w
    entities: list[dict] = [
        {"type": "rectangle", "layer": "FRAME", "corner": [0, 0], "size": [w, h]},
        {"type": "rectangle", "layer": "FRAME", "corner": [20, 10], "size": [w - 30, h - 20]},
    ]
    # centring marks (ISO 5457) on the four sides, from the trimmed edge to the frame
    entities += [{"type": "line", "layer": "TITLE", "start": [w / 2, 0], "end": [w / 2, 10]},
                 {"type": "line", "layer": "TITLE", "start": [w / 2, h - 10], "end": [w / 2, h]},
                 {"type": "line", "layer": "TITLE", "start": [0, h / 2], "end": [20, h / 2]},
                 {"type": "line", "layer": "TITLE", "start": [w - 10, h / 2], "end": [w, h / 2]}]
    title = dict(title or {})
    placed: dict[str, tuple[tuple[float, float], float]] = {}
    for index, view in enumerate(views):
        scale = _scale(view.get("scale", 1))
        origin = _xy(view.get("origin") or [w / 3, h / 2])
        name = str(view.get("name") or f"view {index + 1}")
        placed[name] = placed[str(index)] = (origin, scale)
        for entity in view.get("entities") or []:
            entities.append(_transform(entity, origin, scale))
        if view.get("label", True):
            entities.append({"type": "text", "layer": "TEXT", "height": 3.5, "text": name.upper(),
                             "at": [origin[0], origin[1] - 12 + float(view.get("label_offset", 0))]})
    report = []
    for spec in dimensions:
        ref = str(spec.get("view", 0))
        if ref not in placed:
            raise DrawingError(f"dimension on view {ref!r}: no such view")
        origin, scale = placed[ref]
        drawn, info = dimension(spec, origin, scale)
        entities += drawn
        report.append(info)
    if views and "scale" not in title:
        first = _scale(views[0].get("scale", 1))
        title["scale"] = f"1:{_fmt(1 / first)}" if first <= 1 else f"{_fmt(first)}:1"
    entities += title_block(w - 10, 10, title)
    for i, note in enumerate(notes):
        entities.append({"type": "text", "layer": "TEXT", "height": 2.5, "text": str(note)[:120],
                         "at": [25, 15 + 5 * (len(notes) - 1 - i)]})
    return {"entities": entities, "layers": LAYERS, "sheet_mm": [w, h], "dimensions": report}


def _scale(value: Any) -> float:
    if isinstance(value, str) and ":" in value:
        a, b = value.split(":", 1)
        result = float(a) / float(b)
    else:
        result = float(value)
    if not 1e-4 < result < 1e4:
        raise DrawingError(f"scale {value!r} out of range")
    return result
