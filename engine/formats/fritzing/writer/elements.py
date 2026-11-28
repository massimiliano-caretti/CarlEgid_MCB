"""Endpoints, connector layers, positions and the XML lines of new wires and notes."""

from __future__ import annotations

import html

from engine.formats.fritzing.parts import DEFAULT_LAYER, VIEW_ELEMENT
from engine.formats.fritzing.sketch import (
    NOTE_MODULE, WIRE_MODULE, Instance, Sketch, connects_of,
)
from engine.formats.fritzing.xmlsafe import FritzingError, Node, escape, tag

from engine.formats.fritzing.writer.common import NOTE_LAYER, NOTE_PATH, WIRE_PATH, WIRE_STYLE


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #

def seen_connectors(sketch: Sketch, module: str) -> set[str]:
    """Connector ids that some instance of `module` uses in this sketch (connections on either side)."""
    indexes = {i.index for i in sketch.instances if i.module == module}
    found = set()
    for instance in sketch.instances:
        for element in instance.views.values():
            for cid, target, target_cid, _ in connects_of(element):
                if instance.index in indexes:
                    found.add(cid)
                if target in indexes:
                    found.add(target_cid)
    return found


def resolve_endpoint(sketch: Sketch, text) -> tuple[Instance, str]:
    """'R1.connector0' / 'LED1.anode' / {"part", "connector"} -> (instance, connector id). FritzingError otherwise."""
    if isinstance(text, dict):
        part, connector = str(text.get("part", "")), str(text.get("connector", ""))
        candidates = [(part, connector)]
    else:
        raw = str(text).strip()
        candidates = [(raw[:i], raw[i + 1:]) for i in range(len(raw) - 1, 0, -1) if raw[i] == "."]
    for part, connector in candidates:
        instance = sketch.find(part)
        if instance is None:
            continue
        definition = sketch.definition(instance)
        if definition is not None:
            found = definition.connector(connector)
            if found is None:
                names = ", ".join(c.id + (f" ({c.name})" if c.name else "") for c in list(definition.connectors.values())[:40])
                raise FritzingError(f"{instance.title} has no connector {connector!r}; its connectors: {names}")
            return instance, found.id
        known = seen_connectors(sketch, instance.module) if instance.kind != "wire" else {"connector0", "connector1"}
        if connector in known:
            return instance, connector
        raise FritzingError(f"connector {connector!r} of {instance.title} cannot be verified: the part's definition is "
                            f"not in the file nor in a parts library here (connectors seen in the sketch: "
                            f"{', '.join(sorted(known)) or 'none'}); set fritzing.parts_dir to Fritzing's parts folder")
    raise FritzingError(f"no part {text!r} in the sketch (use the part title, e.g. R1.connector0)")


def connector_layer(sketch: Sketch, instance: Instance, view: str, cid: str) -> str:
    element = instance.views.get(view)
    if element is not None:
        connectors = element.child("connectors")
        for connector in connectors.all("connector") if connectors is not None else []:
            if connector.attrs.get("connectorId") == cid and connector.attrs.get("layer"):
                return connector.attrs["layer"]
    definition = sketch.definition(instance)
    if definition is not None and view in definition.views:
        return definition.layer(view)
    if element is not None and element.attrs.get("layer"):
        return element.attrs["layer"]
    return DEFAULT_LAYER[view]


def _float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _number(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def endpoint_position(instance: Instance, view: str, cid: str) -> tuple[float, float]:
    geometry = instance.geometry(view)
    x, y = _float(geometry.get("x")), _float(geometry.get("y"))
    element = instance.views.get(view)
    connectors = element.child("connectors") if element is not None else None
    for connector in connectors.all("connector") if connectors is not None else []:
        if connector.attrs.get("connectorId") == cid:
            local = connector.child("geometry")
            if local is not None:
                return x + _float(local.attrs.get("x")), y + _float(local.attrs.get("y"))
    return x, y


def next_index(sketch: Sketch) -> int:
    numbers = [int(i.index) for i in sketch.instances if i.index.isdigit()]
    return max(numbers, default=5000) + 1


def next_title(sketch: Sketch, prefix: str) -> str:
    used = {i.title for i in sketch.instances}
    number = 1
    while f"{prefix}{number}" in used:
        number += 1
    return f"{prefix}{number}"


def wire_lines(index: str, title: str, view: str, start: tuple[float, float], end: tuple[float, float],
               ends: list[tuple[str, str, str]], z: float, unit: str, layer: str = "") -> list[str]:
    """A wire / trace instance: ends = [(target modelIndex, target connector, target layer)] for connector0, 1."""
    wire_layer, flags, extras = WIRE_STYLE[view]
    wire_layer = layer or wire_layer
    lines = [tag("instance", {"moduleIdRef": WIRE_MODULE, "modelIndex": index, "path": WIRE_PATH}, close=False),
             unit + f"<title>{escape(title, quote=False)}</title>", unit + "<views>",
             unit * 2 + tag(VIEW_ELEMENT[view], {"layer": wire_layer}, close=False),
             unit * 3 + tag("geometry", {"z": _number(z), "x": _number(start[0]), "y": _number(start[1]), "x1": "0",
                                         "y1": "0", "x2": _number(end[0] - start[0]), "y2": _number(end[1] - start[1]),
                                         "wireFlags": str(flags)}),
             unit * 3 + tag("wireExtras", extras), unit * 3 + "<connectors>"]
    for n, (target, target_cid, target_layer) in enumerate(ends):
        lines += [unit * 4 + tag("connector", {"connectorId": f"connector{n}", "layer": wire_layer}, close=False),
                  unit * 5 + tag("geometry", {"x": "0", "y": "0"}), unit * 5 + "<connects>",
                  unit * 6 + tag("connect", {"connectorId": target_cid, "modelIndex": target, "layer": target_layer}),
                  unit * 5 + "</connects>", unit * 4 + "</connector>"]
    lines += [unit * 3 + "</connectors>", unit * 2 + f"</{VIEW_ELEMENT[view]}>", unit + "</views>", "</instance>"]
    return lines


def note_lines(index: str, title: str, text: str, view: str, x: float, y: float, unit: str) -> list[str]:
    """A note instance. Fritzing reads a note's text as HTML: plain text is escaped into paragraphs."""
    text = "<html><body>" + "".join(f"<p>{html.escape(line)}</p>" for line in str(text).splitlines()) + "</body></html>"
    return [tag("instance", {"moduleIdRef": NOTE_MODULE, "modelIndex": index, "path": NOTE_PATH}, close=False),
            unit + f"<title>{escape(title, quote=False)}</title>",
            unit + f"<text>{escape(text, quote=False)}</text>", unit + "<views>",
            unit * 2 + tag(VIEW_ELEMENT[view], {"layer": NOTE_LAYER[view]}, close=False),
            unit * 3 + tag("geometry", {"z": "9.5", "x": _number(x), "y": _number(y), "width": "200", "height": "100"}),
            unit * 2 + f"</{VIEW_ELEMENT[view]}>", unit + "</views>", "</instance>"]


# --------------------------------------------------------------------------- #
# Edit operations (each returns the new bytes and a line for the report)
# --------------------------------------------------------------------------- #

def _instances_node(sketch: Sketch) -> Node:
    node = sketch.root.child("instances")
    if node is None:
        raise FritzingError("the sketch has no <instances> element")
    return node


def _part(sketch: Sketch, text) -> Instance:
    found = sketch.find(str(text or ""))
    if found is None:
        raise FritzingError(f"no part titled {text!r} in the sketch")
    return found
