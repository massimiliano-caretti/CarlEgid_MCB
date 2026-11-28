"""Schematics (.kicad_sch): components, labels, nets, netlist comparison."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from engine.formats.cad.sexpr import Node

from engine.formats.cad.kicad.symbols import _float_list, _whole, parse_lib_symbol, properties_of, transform
from engine.formats.cad.kicad.detect import KicadError, MAX_SEGMENT_CHECKS
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.cad.kicad.symbols import LibSymbol
    from engine.formats.cad.kicad.detect import KicadDoc


@dataclass
class Pin:
    ref: str
    number: str
    name: str
    electrical: str
    x: float
    y: float
    hidden: bool = False


@dataclass
class Component:
    ref: str
    lib_id: str
    value: str
    footprint: str
    at: tuple[float, float, float]
    mirror: str
    unit: int
    properties: dict[str, str]
    node: Node
    power: bool = False
    in_bom: bool = True
    on_board: bool = True
    dnp: bool = False
    pins: list[Pin] = field(default_factory=list)
    symbol: LibSymbol | None = None


@dataclass
class Label:
    text: str
    x: float
    y: float
    kind: str                      # label | global_label | hierarchical_label


@dataclass
class Net:
    name: str
    pins: list[Pin]
    labels: list[str]


@dataclass
class Schematic:
    doc: KicadDoc
    components: list[Component] = field(default_factory=list)
    lib_symbols: dict[str, LibSymbol] = field(default_factory=dict)
    wires: list[tuple[float, float, float, float]] = field(default_factory=list)
    buses: int = 0
    labels: list[Label] = field(default_factory=list)
    junctions: list[tuple[float, float]] = field(default_factory=list)
    no_connects: list[tuple[float, float]] = field(default_factory=list)
    sheets: list[tuple[str, str]] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    title: str = ""
    problems: list[str] = field(default_factory=list)

    def parts(self) -> list[Component]:
        """The real components (power symbols and flags left out)."""
        return [c for c in self.components if not c.power and not c.ref.startswith("#")]

    def component(self, ref: str) -> Component | None:
        return next((c for c in self.components if c.ref == ref), None)


def _at(node: Node) -> tuple[float, float, float]:
    numbers = node.numbers("at") + [0.0, 0.0, 0.0]
    return numbers[0], numbers[1], numbers[2]


def read_schematic(doc: KicadDoc) -> Schematic:
    if doc.kind != "schematic" or doc.root is None:
        raise KicadError(f"{doc.path.name} is not a KiCad 6+ schematic")
    root = doc.root
    sch = Schematic(doc)
    title_block = root.child("title_block")
    if title_block is not None:
        sch.title = title_block.value("title")
    libs = root.child("lib_symbols")
    if libs is not None:
        for node in libs.children("symbol"):
            symbol = parse_lib_symbol(node)
            sch.lib_symbols[symbol.name] = symbol
    for node in root.children():
        head = node.head
        if head == "symbol":
            sch.components.append(_component(node, sch))
        elif head == "wire":
            pts = node.child("pts")
            points = [_float_list(item.atoms()) for item in (pts.children("xy") if pts is not None else [])]
            points = [p for p in points if len(p) >= 2]
            for a, b in zip(points, points[1:]):
                sch.wires.append((a[0], a[1], b[0], b[1]))
        elif head == "bus":
            sch.buses += 1
        elif head in ("label", "global_label", "hierarchical_label"):
            at = _at(node)
            sch.labels.append(Label(node.atom(0), at[0], at[1], head))
        elif head == "junction":
            at = _at(node)
            sch.junctions.append((at[0], at[1]))
        elif head == "no_connect":
            at = _at(node)
            sch.no_connects.append((at[0], at[1]))
        elif head == "sheet":
            props = properties_of(node)
            sch.sheets.append((props.get("Sheetname") or props.get("Sheet name", ""),
                               props.get("Sheetfile") or props.get("Sheet file", "")))
        elif head == "text":
            sch.texts.append(node.atom(0))
    seen: dict[str, int] = {}
    for component in sch.parts():
        seen[component.ref] = seen.get(component.ref, 0) + 1
    duplicates = sorted(ref for ref, count in seen.items() if count > 1 and not ref.endswith("?"))
    multi_unit = {c.ref for c in sch.parts() if c.symbol and c.symbol.units > 1}
    real_duplicates = [ref for ref in duplicates if ref not in multi_unit]
    if real_duplicates:
        sch.problems.append("duplicate references: " + ", ".join(real_duplicates[:20]))
    unannotated = sorted({c.ref for c in sch.parts() if c.ref.endswith("?")})
    if unannotated:
        sch.problems.append("not annotated (reference ends with '?'): " + ", ".join(unannotated[:20]))
    return sch


def _component(node: Node, sch: Schematic) -> Component:
    properties = properties_of(node)
    lib_id = node.value("lib_id")
    lib_name = node.value("lib_name") or lib_id
    symbol = sch.lib_symbols.get(lib_name) or sch.lib_symbols.get(lib_id)
    mirror = node.value("mirror")
    unit = _whole(node.value("unit"), 1)
    component = Component(ref=properties.get("Reference", "?"), lib_id=lib_id, value=properties.get("Value", ""),
                          footprint=properties.get("Footprint", ""), at=_at(node), mirror=mirror, unit=unit,
                          properties=properties, node=node, power=bool(symbol and symbol.power),
                          in_bom=node.value("in_bom", "yes") == "yes", on_board=node.value("on_board", "yes") == "yes",
                          dnp=node.value("dnp", "no") == "yes", symbol=symbol)
    if symbol is None:
        sch.problems.append(f"{component.ref}: its library symbol {lib_name} is not embedded in the file (pins unknown)")
        return component
    for pin in symbol.pins_of_unit(unit):
        x, y = transform(pin.x, pin.y, component.at, mirror)
        component.pins.append(Pin(component.ref, pin.number, pin.name, pin.electrical, round(x, 4), round(y, 4),
                                  pin.hidden))
    return component


class _Union:
    def __init__(self):
        self.parent: dict = {}

    def find(self, key):
        self.parent.setdefault(key, key)
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def join(self, a, b) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def _key(x: float, y: float) -> tuple[int, int]:
    try:
        return round(x * 1000), round(y * 1000)        # micrometres: KiCad stores 1 nm but the grid is 50 mil
    except OverflowError as exc:                       # 1e306 * 1000 is infinite (review 2026-10-29)
        raise KicadError(f"a coordinate too large to place: ({x:g}, {y:g})") from exc


def _on_segment(px: float, py: float, wire: tuple[float, float, float, float]) -> bool:
    x1, y1, x2, y2 = wire
    if min(x1, x2) - 1e-3 <= px <= max(x1, x2) + 1e-3 and min(y1, y2) - 1e-3 <= py <= max(y1, y2) + 1e-3:
        cross = (x2 - x1) * (py - y1) - (y2 - y1) * (px - x1)
        length = math.hypot(x2 - x1, y2 - y1) or 1.0
        return abs(cross) / length < 1e-3
    return False


def schematic_nets(sch: Schematic) -> tuple[list[Net], list[Pin], bool]:
    """
    The nets (connected pins + labels), the pins connected to nothing (not marked no-connect) and whether the
    middle-of-wire check ran (skipped on huge sheets, then only wire ends connect).
    """
    union = _Union()
    pins = [pin for component in sch.components for pin in component.pins]
    for x1, y1, x2, y2 in sch.wires:
        union.join(("p", _key(x1, y1)), ("p", _key(x2, y2)))
    points = {_key(p.x, p.y): (p.x, p.y) for p in pins}
    points.update({_key(x, y): (x, y) for w in sch.wires for x, y in ((w[0], w[1]), (w[2], w[3]))})
    points.update({_key(label.x, label.y): (label.x, label.y) for label in sch.labels})
    points.update({_key(x, y): (x, y) for x, y in sch.junctions})
    full = len(sch.wires) * len(points) <= MAX_SEGMENT_CHECKS
    if full:
        for wire in sch.wires:
            ends = {_key(wire[0], wire[1]), _key(wire[2], wire[3])}
            for key, (x, y) in points.items():
                if key not in ends and _on_segment(x, y, wire):
                    union.join(("p", key), ("p", _key(wire[0], wire[1])))
    named: dict[str, tuple[int, str]] = {}           # root -> (priority, name): power/global over local labels
    for label in sch.labels:
        union.join(("p", _key(label.x, label.y)), ("label", label.text))
    for component in sch.components:
        for pin in component.pins:
            union.join(("pin", component.ref, pin.number, id(component)), ("p", _key(pin.x, pin.y)))
            if component.power:
                union.join(("p", _key(pin.x, pin.y)), ("label", component.value))
            elif pin.hidden and pin.electrical == "power_in" and pin.name:
                union.join(("p", _key(pin.x, pin.y)), ("label", pin.name))     # implicit power connection
    groups: dict = {}
    for component in sch.components:
        for pin in component.pins:
            groups.setdefault(union.find(("pin", component.ref, pin.number, id(component))), []).append(
                (component, pin))
    label_names: dict = {}
    for label in sch.labels:
        root = union.find(("label", label.text))
        priority = 2 if label.kind == "global_label" else 1
        label_names.setdefault(root, set()).add(label.text)
        if priority > named.get(root, (0, ""))[0] or root not in named:
            named[root] = (priority, label.text)
    for component in sch.components:
        if component.power:
            for pin in component.pins:
                root = union.find(("p", _key(pin.x, pin.y)))
                label_names.setdefault(root, set()).add(component.value)
                named[root] = (3, component.value)
    no_connect = {_key(x, y) for x, y in sch.no_connects}
    wire_ends = {_key(w[0], w[1]) for w in sch.wires} | {_key(w[2], w[3]) for w in sch.wires}    # built once
    nets, unconnected = [], []
    for root, members in groups.items():
        real = [(c, p) for c, p in members if not c.power]
        names = sorted(label_names.get(root, ()))
        if not real:
            continue
        connected_to_something = len(members) > 1 or names or any(_key(p.x, p.y) in wire_ends for _c, p in real)
        if len(real) == 1 and not names:
            component, pin = real[0]
            if _key(pin.x, pin.y) not in no_connect and not connected_to_something:
                unconnected.append(pin)
            if len(members) == 1:
                continue
        name = named.get(root, (0, ""))[1]
        if not name:
            first_component, first_pin = sorted(real, key=lambda item: (_ref_key(item[0].ref), item[1].number))[0]
            name = f"Net-({first_component.ref}-Pad{first_pin.number})"
        nets.append(Net(name, [p for _c, p in sorted(real, key=lambda item: (_ref_key(item[0].ref), item[1].number))],
                        names))
    nets.sort(key=lambda net: (net.name.startswith("Net-("), net.name))
    unconnected.sort(key=lambda pin: (_ref_key(pin.ref), pin.number))
    return nets, unconnected, full


def _ref_key(ref: str):
    match = re.match(r"([A-Za-z#_]*)(\d{0,12})", ref)     # bounded for int() (review 2026-10-29)
    prefix, digits = (match.group(1), match.group(2)) if match else (ref, "")
    return prefix, int(digits) if digits else 0, ref


def pin_text(pin: Pin) -> str:
    name = pin.name if pin.name and pin.name not in ("~", pin.number) else ""
    return f"{pin.ref}.{pin.number}" + (f" ({name})" if name else "")


def netlist_signature(nets: list[Net]) -> dict[str, frozenset]:
    """Net name -> its pins, for comparing two versions of a schematic."""
    return {net.name: frozenset(f"{p.ref}.{p.number}" for p in net.pins) for net in nets}


def net_diff(before: list[Net], after: list[Net]) -> list[str]:
    old = {frozenset(f"{p.ref}.{p.number}" for p in net.pins): net.name for net in before}
    new = {frozenset(f"{p.ref}.{p.number}" for p in net.pins): net.name for net in after}
    lines = [f"- net {old[members]}: {', '.join(sorted(members))}" for members in old if members not in new]
    lines += [f"+ net {new[members]}: {', '.join(sorted(members))}" for members in new if members not in old]
    lines += [f"~ net renamed {old[m]} -> {new[m]}" for m in old if m in new and old[m] != new[m]]
    return lines


def describe_schematic(sch: Schematic, max_items: int = 200) -> str:
    doc = sch.doc
    parts = sch.parts()
    nets, unconnected, full = schematic_nets(sch)
    lines = [f"KiCad schematic {doc.path.name} ({doc.release}, file version {doc.version}"
             f"{', generator ' + doc.generator if doc.generator else ''})"]
    if sch.title:
        lines.append(f"Title: {sch.title}")
    lines.append(f"{len(parts)} components, {len(nets)} nets, {len(sch.wires)} wire segments, {len(sch.labels)} labels"
                 f"{f', {sch.buses} buses' if sch.buses else ''}, {len(sch.junctions)} junctions, "
                 f"{len(sch.lib_symbols)} library symbols embedded")
    lines.append("Components (reference, value, footprint, library symbol):")
    for component in sorted(parts, key=lambda c: _ref_key(c.ref))[:max_items]:
        flags = [flag for flag, on in (("not in BOM", not component.in_bom), ("not on board", not component.on_board),
                                       ("DNP", component.dnp)) if on]
        unit = f" unit {component.unit}" if component.symbol and component.symbol.units > 1 else ""
        lines.append(f"- {component.ref}{unit}: {component.value or '-'} | {component.footprint or 'no footprint'} | "
                     f"{component.lib_id}{' (' + ', '.join(flags) + ')' if flags else ''}")
    if len(parts) > max_items:
        lines.append(f"... and {len(parts) - max_items} more")
    power = sorted({c.value for c in sch.components if c.power})
    if power:
        lines.append("Power symbols: " + ", ".join(power))
    lines.append("Nets (computed by CarlEgid from the drawing: pin positions, wires, junctions, labels, power symbols; "
                 "KiCad's netlist export is the reference):")
    for net in nets[:max_items]:
        lines.append(f"- {net.name}: " + ", ".join(pin_text(p) for p in net.pins[:40])
                     + (f" ... (+{len(net.pins) - 40})" if len(net.pins) > 40 else ""))
    if len(nets) > max_items:
        lines.append(f"... and {len(nets) - max_items} more nets")
    if not full:
        lines.append("(Very large sheet: pins and labels in the middle of wires were not checked, only wire ends.)")
    if unconnected:
        lines.append("Pins connected to nothing (and not marked no-connect): "
                     + ", ".join(pin_text(p) for p in unconnected[:60]))
    no_footprint = [c.ref for c in parts if not c.footprint and c.on_board]
    if no_footprint:
        lines.append("Without a footprint (needed for the board): " + ", ".join(no_footprint[:40]))
    if sch.sheets:
        lines.append("Hierarchical sheets (not followed here: inspect each file): "
                     + "; ".join(f"{name} -> {file}" for name, file in sch.sheets[:30]))
    if sch.texts:
        lines.append("Notes: " + " | ".join(t.replace("\n", " ")[:120] for t in sch.texts[:10]))
    if sch.problems:
        lines.append("Problems: " + "; ".join(sch.problems[:20]))
    return "\n".join(lines)
