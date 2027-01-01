"""Boards and footprints (.kicad_pcb, .kicad_mod): pads, nets, shapes."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from engine.formats.cad.sexpr import Node

from engine.formats.cad.kicad.symbols import _float_list, properties_of
from engine.formats.cad.kicad.detect import KicadError
from engine.formats.cad.kicad.schematic import _at, _ref_key
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.cad.kicad.detect import KicadDoc


# --------------------------------------------------------------------------- #
# Boards
# --------------------------------------------------------------------------- #

@dataclass
class Pad:
    number: str
    kind: str                      # smd | thru_hole | np_thru_hole | connect
    shape: str
    x: float
    y: float
    w: float
    h: float
    layers: list[str]
    net: str
    drill: float = 0.0


@dataclass
class Footprint:
    ref: str
    value: str
    lib: str
    layer: str
    at: tuple[float, float, float]
    node: Node
    properties: dict[str, str] = field(default_factory=dict)
    pads: list[Pad] = field(default_factory=list)


@dataclass
class Board:
    doc: KicadDoc
    layers: list[tuple[str, str, str]] = field(default_factory=list)      # (number, name, type)
    nets: dict[str, str] = field(default_factory=dict)                    # number -> name
    footprints: list[Footprint] = field(default_factory=list)
    segments: list[tuple[float, float, float, float, float, str, str]] = field(default_factory=list)
    arcs: list[tuple[list[tuple[float, float]], float, str, str]] = field(default_factory=list)
    vias: list[tuple[float, float, float, float, str]] = field(default_factory=list)
    zones: list[tuple[str, list[str], list[tuple[float, float]]]] = field(default_factory=list)
    edges: list[list[tuple[float, float]]] = field(default_factory=list)
    thickness: float = 0.0
    texts: list[str] = field(default_factory=list)

    def copper_layers(self) -> list[str]:
        return [name for _n, name, kind in self.layers if kind in ("signal", "power", "mixed", "jumper")
                or name.endswith(".Cu")]

    def outline_box(self):
        from engine.formats.cad.render import BoundingBox

        box = BoundingBox()
        for path in self.edges:
            for x, y in path:
                box.add(x, y)
        return box


def _rotate(x: float, y: float, degrees: float) -> tuple[float, float]:
    angle = math.radians(degrees)
    cos, sin = round(math.cos(angle), 9), round(math.sin(angle), 9)
    return x * cos + y * sin, -x * sin + y * cos


def _net_of(node: Node, nets: dict[str, str]) -> str:
    net = node.child("net")
    if net is None:
        return ""
    atoms = net.atoms()
    if len(atoms) >= 2:
        return atoms[1]
    if atoms:
        return nets.get(atoms[0], atoms[0])
    return ""


def _layer_names(node: Node) -> list[str]:
    layers = node.child("layers")
    if layers is not None:
        return layers.atoms()
    layer = node.value("layer")
    return [layer] if layer else []


def _shape_points(node: Node, origin: tuple[float, float, float] | None = None) -> list[tuple[float, float]]:
    """Points along a graphic item (line, rect, circle, arc, poly) in board coordinates."""
    from engine.formats.cad.render import arc_points

    def place(point):
        if origin is None:
            return point
        rx, ry = _rotate(point[0], point[1], origin[2])
        return origin[0] + rx, origin[1] + ry

    kind = node.head.split("_", 1)[-1]
    start, end = node.numbers("start"), node.numbers("end")
    if kind == "line" and len(start) >= 2 and len(end) >= 2:
        return [place(start[:2]), place(end[:2])]
    if kind == "rect" and len(start) >= 2 and len(end) >= 2:
        (x0, y0), (x1, y1) = start[:2], end[:2]
        return [place(p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]
    if kind == "circle":
        centre = node.numbers("center") or start
        if len(centre) >= 2 and len(end) >= 2:
            radius = math.hypot(end[0] - centre[0], end[1] - centre[1])
            return [place(p) for p in arc_points(centre[0], centre[1], radius, 0, 360)]
    if kind == "arc":
        mid = node.numbers("mid")
        if len(mid) >= 2 and len(start) >= 2 and len(end) >= 2:
            return [place(p) for p in _three_point_arc(start[:2], mid[:2], end[:2])]
        angle = node.numbers("angle")
        if angle and len(start) >= 2 and len(end) >= 2:        # KiCad 5: start = centre, end = start point
            cx, cy = start[:2]
            radius = math.hypot(end[0] - cx, end[1] - cy)
            first = math.degrees(math.atan2(end[1] - cy, end[0] - cx))
            sweep = max(-360.0, min(360.0, angle[0]))      # more than a turn draws nothing more (and 1e300 hangs)
            steps = max(2, int(abs(sweep) / 7.5))
            return [place((cx + radius * math.cos(math.radians(first + sweep * k / steps)),
                           cy + radius * math.sin(math.radians(first + sweep * k / steps)))) for k in range(steps + 1)]
    if kind in ("poly", "polygon"):
        pts = node.child("pts")
        if pts is not None:
            # an (xy) with fewer than two numbers is skipped, not unpacked (review 2026-10-29)
            points = [place(p) for p in (tuple(_float_list(xy.atoms())[:2]) for xy in pts.children("xy")) if len(p) == 2]
            return points + points[:1] if points else []
    return []


def _three_point_arc(a, m, b) -> list[tuple[float, float]]:
    ax, ay = a
    bx, by = m
    cx, cy = b
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return [tuple(a), tuple(b)]
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    radius = math.hypot(ax - ux, ay - uy)
    start = math.atan2(ay - uy, ax - ux)
    middle = math.atan2(by - uy, bx - ux)
    end = math.atan2(cy - uy, cx - ux)
    sweep = (end - start) % (2 * math.pi)
    if (middle - start) % (2 * math.pi) > sweep:                # the arc goes the other way round
        sweep -= 2 * math.pi
    steps = max(4, int(abs(sweep) / (math.pi / 24)))
    return [(ux + radius * math.cos(start + sweep * k / steps), uy + radius * math.sin(start + sweep * k / steps))
            for k in range(steps + 1)]


def read_board(doc: KicadDoc) -> Board:
    if doc.kind != "pcb" or doc.root is None:
        raise KicadError(f"{doc.path.name} is not a KiCad board")
    root = doc.root
    board = Board(doc)
    general = root.child("general")
    if general is not None:
        board.thickness = (general.numbers("thickness") or [0.0])[0]
    layers = root.child("layers")
    if layers is not None:
        for item in layers.children():
            atoms = [item.head] + item.atoms()
            if len(atoms) >= 3:
                board.layers.append((atoms[0], atoms[1], atoms[2]))
    for net in root.children("net"):
        atoms = net.atoms()
        if len(atoms) >= 2:
            board.nets[atoms[0]] = atoms[1]
    for node in root.children():
        head = node.head
        if head in ("footprint", "module"):
            board.footprints.append(_footprint(node, board))
        elif head == "segment":
            start, end = node.numbers("start"), node.numbers("end")
            if len(start) >= 2 and len(end) >= 2:
                board.segments.append((start[0], start[1], end[0], end[1], (node.numbers("width") or [0.2])[0],
                                       node.value("layer"), _net_of(node, board.nets)))
        elif head == "arc":
            start, mid, end = node.numbers("start"), node.numbers("mid"), node.numbers("end")
            if len(start) >= 2 and len(mid) >= 2 and len(end) >= 2:
                board.arcs.append((_three_point_arc(start[:2], mid[:2], end[:2]), (node.numbers("width") or [0.2])[0],
                                   node.value("layer"), _net_of(node, board.nets)))
        elif head == "via":
            at = node.numbers("at")
            if len(at) >= 2:
                board.vias.append((at[0], at[1], (node.numbers("size") or [0.6])[0], (node.numbers("drill") or [0.3])[0],
                                   _net_of(node, board.nets)))
        elif head == "zone":
            polygon = node.child("polygon")
            points = []
            if polygon is not None and polygon.child("pts") is not None:
                points = [tuple(_float_list(xy.atoms())[:2]) for xy in polygon.child("pts").children("xy")]
            name = node.value("net_name") or _net_of(node, board.nets)
            board.zones.append((name, _layer_names(node), [p for p in points if len(p) == 2]))
        elif head.startswith("gr_") and node.value("layer") == "Edge.Cuts":
            points = _shape_points(node)
            if points:
                board.edges.append(points)
        elif head == "gr_text":
            board.texts.append(node.atom(0))
    return board


def _footprint(node: Node, board: Board) -> Footprint:
    properties = properties_of(node)
    for text in node.children("fp_text"):                     # KiCad 5-7: reference / value as fp_text
        atoms = text.atoms()
        if len(atoms) >= 2 and atoms[0] in ("reference", "value"):
            properties.setdefault(atoms[0].capitalize(), atoms[1])
    at = _at(node)
    footprint = Footprint(ref=properties.get("Reference", "?"), value=properties.get("Value", ""), lib=node.atom(0),
                          layer=node.value("layer"), at=at, node=node, properties=properties)
    for pad in node.children("pad"):
        atoms = pad.atoms()
        position = pad.numbers("at") + [0.0, 0.0]
        size = pad.numbers("size") + [0.0, 0.0]
        rx, ry = _rotate(position[0], position[1], at[2])
        drill = pad.child("drill")
        drill_size = next((float(v) for v in (drill.atoms() if drill else []) if _is_number(v)), 0.0)
        footprint.pads.append(Pad(number=atoms[0] if atoms else "", kind=atoms[1] if len(atoms) > 1 else "",
                                  shape=atoms[2] if len(atoms) > 2 else "", x=at[0] + rx, y=at[1] + ry,
                                  w=size[0], h=size[1], layers=_layer_names(pad), net=_net_of(pad, board.nets),
                                  drill=drill_size))
    for item in node.children():
        if item.head.startswith("fp_") and item.value("layer") == "Edge.Cuts":
            points = _shape_points(item, at)
            if points:
                board.edges.append(points)
    return footprint


def _is_number(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True


def board_nets(board: Board) -> dict[str, list[str]]:
    """Net name -> pads (REF.number), from the pads' own nets."""
    nets: dict[str, list[str]] = {}
    for footprint in board.footprints:
        for pad in footprint.pads:
            if pad.net:
                nets.setdefault(pad.net, []).append(f"{footprint.ref}.{pad.number}")
    return {name: sorted(set(pads), key=lambda p: (_ref_key(p.split(".")[0]), p)) for name, pads in sorted(nets.items())}


def describe_board(board: Board, max_items: int = 200) -> str:
    doc = board.doc
    nets = board_nets(board)
    box = board.outline_box()
    copper = board.copper_layers()
    lines = [f"KiCad board {doc.path.name} ({doc.release}, file version {doc.version}"
             f"{', generator ' + doc.generator if doc.generator else ''})"]
    if box.empty:
        lines.append("Board outline: none on Edge.Cuts (the board has no outline yet)")
    else:
        width, height = box.size
        lines.append(f"Board outline (Edge.Cuts): {width:.2f} x {height:.2f} mm, {len(board.edges)} outline items"
                     f"{f', thickness {board.thickness:g} mm' if board.thickness else ''}")
    lines.append(f"Copper layers: {len(copper)} ({', '.join(copper[:12])}); all layers: {len(board.layers)}")
    smd = sum(1 for f in board.footprints for p in f.pads if p.kind == "smd")
    tht = sum(1 for f in board.footprints for p in f.pads if p.kind in ("thru_hole", "np_thru_hole"))
    lines.append(f"{len(board.footprints)} footprints ({smd} SMD pads, {tht} through-hole pads), {len(nets)} nets "
                 f"with pads, {len(board.segments)} track segments, {len(board.arcs)} track arcs, {len(board.vias)} vias, "
                 f"{len(board.zones)} zones")
    per_layer: dict[str, int] = {}
    for segment in board.segments:
        per_layer[segment[5]] = per_layer.get(segment[5], 0) + 1
    if per_layer:
        lines.append("Track segments per layer: " + ", ".join(f"{k} {v}" for k, v in sorted(per_layer.items())))
    lines.append("Footprints (reference, value, footprint, side, position mm):")
    for footprint in sorted(board.footprints, key=lambda f: _ref_key(f.ref))[:max_items]:
        side = "bottom" if footprint.layer.startswith("B.") else "top"
        lines.append(f"- {footprint.ref}: {footprint.value or '-'} | {footprint.lib} | {side} | "
                     f"({footprint.at[0]:g}, {footprint.at[1]:g}{f', {footprint.at[2]:g}°' if footprint.at[2] else ''})"
                     f" | {len(footprint.pads)} pads")
    if len(board.footprints) > max_items:
        lines.append(f"... and {len(board.footprints) - max_items} more")
    lines.append("Nets (from the pads):")
    for name, pads in list(nets.items())[:max_items]:
        lines.append(f"- {name}: {', '.join(pads[:40])}{' ...' if len(pads) > 40 else ''}")
    routed = {s[6] for s in board.segments} | {a[3] for a in board.arcs} | {z[0] for z in board.zones}
    unrouted = [name for name, pads in nets.items() if len({p.split('.')[0] for p in pads}) > 1 and name not in routed]
    if unrouted:
        lines.append("Nets joining several footprints with no track or zone (probably not routed yet; KiCad's DRC is "
                     "the reference): " + ", ".join(unrouted[:40]))
    if board.zones:
        lines.append("Zones: " + "; ".join(f"{name or 'no net'} on {', '.join(layers)}" for name, layers, _p in
                                           board.zones[:20]))
    return "\n".join(lines)


def describe_footprint(doc: KicadDoc) -> str:
    root = doc.root
    pads = root.children("pad")
    kinds: dict[str, int] = {}
    for pad in pads:
        kind = pad.atom(1)
        kinds[kind] = kinds.get(kind, 0) + 1
    from engine.formats.cad.render import BoundingBox

    box = BoundingBox()
    for item in root.children():
        if item.head.startswith("fp_") and "CrtYd" in item.value("layer"):
            for x, y in _shape_points(item):
                box.add(x, y)
    lines = [f"KiCad footprint {root.atom(0)} ({doc.path.name}, {doc.release}): {len(pads)} pads "
             f"({', '.join(f'{v} {k}' for k, v in sorted(kinds.items()))})"]
    if root.value("descr"):
        lines.append(f"Description: {root.value('descr')}")
    if root.value("tags"):
        lines.append(f"Tags: {root.value('tags')}")
    if not box.empty:
        lines.append(f"Courtyard: {box.size[0]:.2f} x {box.size[1]:.2f} mm")
    numbers = [pad.atom(0) for pad in pads]
    if numbers:
        lines.append("Pads: " + ", ".join(numbers[:80]))
    return "\n".join(lines)
