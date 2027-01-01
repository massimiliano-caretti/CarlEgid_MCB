"""
A PNG connection diagram of a sketch (Pillow): the parts as labelled boxes on a grid, each net as coloured lines from
a hub to the pins it joins (pin names written at the box). It shows WHICH pins are connected in one view, not where
Fritzing draws the parts: the caption says so.
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from engine.formats.fritzing.sketch import Sketch, ViewNets, part_properties

PALETTE = ("#d1495b", "#00798c", "#edae49", "#30638e", "#66a182", "#8d6a9f", "#e07a5f", "#3d405b", "#2a9d8f",
           "#b5838d", "#6d597a", "#588157")
MAX_PARTS = 60
VALUE_KEYS = ("resistance", "capacitance", "inductance", "voltage", "color", "colour", "chip label", "package")


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:                                    # Pillow < 10.1
        return ImageFont.load_default()


def best_view(nets: dict[str, ViewNets]) -> str:
    return max(nets, key=lambda v: (len(nets[v].nets), v == "breadboard"))


def render(sketch: Sketch, nets: dict[str, ViewNets], target: Path, width: int = 1000, view: str | None = None) -> Path:
    view = view or best_view(nets)
    parts = sketch.parts()[:MAX_PARTS]
    width = max(400, min(3000, int(width)))
    columns = max(1, math.ceil(math.sqrt(len(parts) or 1)))
    rows = max(1, math.ceil(len(parts) / columns))
    cell_w = (width - 80) / columns
    cell_h = max(150.0, cell_w * 0.62)
    height = int(110 + rows * cell_h + 40)
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    small, normal, large = _font(12), _font(15), _font(18)
    draw.text((20, 14), f"{sketch.name}: connections of the {view} view", fill="#222222", font=large)
    draw.text((20, 40), "Connection diagram drawn by CarlEgid (which pins are joined), not Fritzing's drawing of the "
                        "circuit.", fill="#666666", font=small)
    boxes = {}
    box_w, box_h = min(170.0, cell_w * 0.62), min(70.0, cell_h * 0.42)
    for n, part in enumerate(parts):
        cx = 40 + (n % columns + 0.5) * cell_w
        cy = 90 + (n // columns + 0.5) * cell_h
        boxes[part.index] = (cx - box_w / 2, cy - box_h / 2, cx + box_w / 2, cy + box_h / 2)
    lines_drawn = 0
    for number, net in enumerate(nets[view].nets):
        members = [e for e in net if e[0] in boxes]
        if len(members) < 2:
            continue
        colour = PALETTE[number % len(PALETTE)]
        anchors = []
        for endpoint in members:
            x0, y0, x1, y1 = boxes[endpoint[0]]
            anchors.append(((x0 + x1) / 2, (y0 + y1) / 2, endpoint))
        hub = (sum(a[0] for a in anchors) / len(anchors) + 9 * (number % 5 - 2),
               sum(a[1] for a in anchors) / len(anchors) + 7 * (number % 3 - 1))
        for x, y, endpoint in anchors:
            ex, ey = _edge_point(boxes[endpoint[0]], hub)
            draw.line([hub, (ex, ey)], fill=colour, width=3)
            draw.ellipse([ex - 4, ey - 4, ex + 4, ey + 4], fill=colour)
            label = sketch.connector_label(*endpoint).split(".", 1)[-1]
            draw.text((ex + 5, ey + 2), label[:24], fill=colour, font=small)
            lines_drawn += 1
        draw.ellipse([hub[0] - 6, hub[1] - 6, hub[0] + 6, hub[1] + 6], fill=colour)
        draw.text((hub[0] + 7, hub[1] - 16), f"N{number + 1}", fill=colour, font=small)
    for part in parts:
        x0, y0, x1, y1 = boxes[part.index]
        draw.rectangle([x0, y0, x1, y1], fill="#f4f1ea", outline="#333333", width=2)
        draw.text((x0 + 8, y0 + 8), (part.title or part.index)[:22], fill="#111111", font=normal)
        properties = part_properties(sketch, part)
        value = next((properties[k] for k in VALUE_KEYS if properties.get(k)), "")
        definition = sketch.definition(part)
        subtitle = value or (definition.title if definition else part.module)
        draw.text((x0 + 8, y0 + 30), subtitle[:26], fill="#555555", font=small)
    if not parts:
        draw.text((20, 90), "No parts in this sketch.", fill="#444444", font=normal)
    elif not lines_drawn:
        draw.text((20, height - 30), f"No connections in the {view} view.", fill="#444444", font=normal)
    if len(sketch.parts()) > MAX_PARTS:
        draw.text((20, height - 30), f"(first {MAX_PARTS} of {len(sketch.parts())} parts drawn)", fill="#444444", font=small)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "PNG")
    return target


def _edge_point(box, toward):
    """Where the segment from the box centre to `toward` leaves the box."""
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return cx, y1
    scale = min((x1 - cx) / abs(dx) if dx else math.inf, (y1 - cy) / abs(dy) if dy else math.inf)
    return cx + dx * min(scale, 1.0), cy + dy * min(scale, 1.0)
