"""
PNG previews of KiCad schematics and boards (engine/formats/cad/render.py): CarlEgid's drawing, not KiCad's.

Schematic: wires, each symbol as the box of its library drawing with its pins, references and values, labels,
junctions. Board: the Edge.Cuts outline, tracks coloured by copper layer, pads, vias, zone outlines, references.
"""

from __future__ import annotations

from pathlib import Path

from engine.formats.cad.kicad import Board, Schematic, transform
from engine.formats.cad.render import BoundingBox, Plot, padded

LAYER_COLOURS = {"F.Cu": "#c83434", "B.Cu": "#3b6fd6", "In1.Cu": "#c2a000", "In2.Cu": "#9b39b8", "In3.Cu": "#2f9e44",
                 "In4.Cu": "#d9480f"}
OTHER_COPPER = "#8a8a8a"


def render_schematic(sch: Schematic, target: Path, width: int = 1200) -> Path:
    box = BoundingBox()
    for x1, y1, x2, y2 in sch.wires:
        box.add(x1, y1)
        box.add(x2, y2)
    outlines = []
    for component in sch.components:
        for pin in component.pins:
            box.add(pin.x, pin.y)
        body = component.symbol.body if component.symbol else None
        if body:
            corners = [transform(x, y, component.at, component.mirror) for x, y in
                       ((body[0], body[1]), (body[2], body[3]))]
            outlines.append((component, corners))
            for x, y in corners:
                box.add(x, y)
        else:
            box.add(component.at[0], component.at[1])
    for label in sch.labels:
        box.add(label.x, label.y)
    plot = Plot(padded(box.tuple(), 0.06), width, f"{sch.doc.path.name}: schematic",
                "Drawn by CarlEgid from the file (symbols as boxes, pins as dots), not KiCad's rendering.", y_up=False)
    for x1, y1, x2, y2 in sch.wires:
        plot.line([(x1, y1), (x2, y2)], "#2b8a3e", width=2)
    for component, corners in outlines:
        (ax, ay), (bx, by) = corners
        colour = "#7a7a7a" if component.power else "#a61e4d"
        plot.rect(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by), outline=colour, width=2)
    for component in sch.components:
        for pin in component.pins:
            if not pin.hidden:
                plot.dot(pin.x, pin.y, 3, "#a61e4d")
        anchor = component.at
        label = component.value if component.power else f"{component.ref}: {component.value}"
        plot.text(anchor[0] + 1.5, anchor[1] - 1.5, label, colour="#1c3d7a")
    for x, y in sch.junctions:
        plot.dot(x, y, 4, "#2b8a3e")
    for label in sch.labels:
        plot.text(label.x, label.y - 1.6, label.text, colour="#b35c00" if label.kind == "label" else "#862e9c")
    return plot.save(target)


def render_board(board: Board, target: Path, width: int = 1200) -> Path:
    box = board.outline_box()
    if box.empty:
        for footprint in board.footprints:
            for pad in footprint.pads:
                box.add_circle(pad.x, pad.y, max(pad.w, pad.h))
        for segment in board.segments:
            box.add(segment[0], segment[1])
            box.add(segment[2], segment[3])
    size = box.size
    caption = (f"Board {size[0]:.2f} x {size[1]:.2f} mm. " if not board.outline_box().empty else "No outline. ") + \
        "Drawn by CarlEgid from the file (tracks per layer, pads, vias), not KiCad's rendering."
    plot = Plot(padded(box.tuple(), 0.05), width, f"{board.doc.path.name}: board", caption, y_up=False,
                background="#101418")
    for name, layers, points in board.zones:
        colour = LAYER_COLOURS.get(layers[0] if layers else "", OTHER_COPPER)
        if len(points) >= 3:
            plot.line(points + points[:1], colour, width=1)
    for x1, y1, x2, y2, track_width, layer, _net in sorted(board.segments, key=lambda s: s[5] == "F.Cu"):
        plot.line([(x1, y1), (x2, y2)], LAYER_COLOURS.get(layer, OTHER_COPPER), world_width=track_width)
    for points, track_width, layer, _net in board.arcs:
        plot.line(points, LAYER_COLOURS.get(layer, OTHER_COPPER), world_width=track_width)
    for footprint in board.footprints:
        for pad in footprint.pads:
            colour = "#d4a017" if pad.kind in ("thru_hole", "np_thru_hole") else \
                LAYER_COLOURS.get(next((layer for layer in pad.layers if layer.endswith(".Cu")), "F.Cu"), "#c83434")
            if pad.shape in ("circle", "oval"):
                plot.circle(pad.x, pad.y, max(pad.w, pad.h) / 2, fill=colour)
            else:
                plot.rect(pad.x - pad.w / 2, pad.y - pad.h / 2, pad.x + pad.w / 2, pad.y + pad.h / 2, fill=colour)
            if pad.drill:
                plot.circle(pad.x, pad.y, pad.drill / 2, fill="#101418")
        plot.text(footprint.at[0], footprint.at[1], footprint.ref, colour="#e9ecef", size=11)
    for x, y, via_size, drill, _net in board.vias:
        plot.circle(x, y, via_size / 2, fill="#bfbfbf")
        plot.circle(x, y, drill / 2, fill="#101418")
    for points in board.edges:
        plot.line(points, "#f2d22e", width=2)
    return plot.save(target)
