"""Symbol libraries (.kicad_sym) and the symbols of a schematic."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from engine.formats.cad.sexpr import Node, finite_numbers

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.cad.kicad.detect import KicadDoc


# --------------------------------------------------------------------------- #
# Library symbols (embedded lib_symbols of a schematic, or a .kicad_sym library)
# --------------------------------------------------------------------------- #

@dataclass
class LibPin:
    number: str
    name: str
    electrical: str
    x: float
    y: float
    angle: float
    length: float
    hidden: bool
    unit: int                      # 0 = common to every unit


@dataclass
class LibSymbol:
    name: str
    node: Node
    properties: dict[str, str] = field(default_factory=dict)
    pins: list[LibPin] = field(default_factory=list)
    units: int = 1
    power: bool = False
    extends: str = ""
    body: tuple[float, float, float, float] | None = None     # bounding box of the drawing (library coordinates)

    def pins_of_unit(self, unit: int) -> list[LibPin]:
        return [p for p in self.pins if p.unit in (0, unit)]


UNIT_NAME = re.compile(r"_(\d{1,6})_(\d{1,6})$")   # a 5000-digit unit broke int() (review 2026-10-29)


def properties_of(node: Node) -> dict[str, str]:
    values = {}
    for item in node.children("property"):
        atoms = item.atoms()
        if len(atoms) >= 2:
            values[atoms[0]] = atoms[1]
    return values


def _graphic_points(node: Node) -> list[tuple[float, float]]:
    points = []
    for item in node.walk():
        if item.head in ("start", "end", "mid", "center", "xy", "at") and item is not node:
            numbers = _float_list(item.atoms())
            if len(numbers) >= 2:
                points.append((numbers[0], numbers[1]))
    return points


def _float_list(values: list[str]) -> list[float]:
    """The leading finite numbers of a list of atoms (sexpr's rule)."""
    return finite_numbers(values)


def _whole(text: str, default: int) -> int:
    """An integer of a file's text ("1", "1.0"); default when it is not a finite number."""
    numbers = finite_numbers([text]) if text else []
    return int(numbers[0]) if numbers else default


def parse_lib_symbol(node: Node) -> LibSymbol:
    symbol = LibSymbol(name=node.atom(0), node=node, properties=properties_of(node), power=node.child("power") is not None,
                       extends=node.value("extends"))
    units = {1}
    xs, ys = [], []
    for sub in node.children("symbol"):
        match = UNIT_NAME.search(sub.atom(0))
        unit, style = (int(match.group(1)), int(match.group(2))) if match else (0, 1)
        if style not in (0, 1):                # De Morgan alternative body: same pins, not counted twice
            continue
        if unit:
            units.add(unit)
        for item in sub.children():
            if item.head == "pin":
                at = item.numbers("at") + [0, 0, 0]
                name_node, number_node = item.child("name"), item.child("number")
                symbol.pins.append(LibPin(number=number_node.atom(0) if number_node else "",
                                          name=name_node.atom(0) if name_node else "",
                                          electrical=item.atom(0), x=at[0], y=at[1], angle=at[2],
                                          length=(item.numbers("length") or [0])[0], hidden=item.has_flag("hide"),
                                          unit=unit))
            elif item.head in ("rectangle", "polyline", "circle", "arc", "bezier"):
                for x, y in _graphic_points(item):
                    xs.append(x)
                    ys.append(y)
                if item.head == "circle":
                    centre, radius = item.numbers("center"), item.numbers("radius")
                    if len(centre) >= 2 and radius:
                        xs += [centre[0] - radius[0], centre[0] + radius[0]]
                        ys += [centre[1] - radius[0], centre[1] + radius[0]]
    symbol.units = max(units)
    if xs:
        symbol.body = (min(xs), min(ys), max(xs), max(ys))
    return symbol


# --------------------------------------------------------------------------- #
# Schematics
# --------------------------------------------------------------------------- #

def transform(px: float, py: float, at: tuple[float, float, float], mirror: str = "") -> tuple[float, float]:
    """A library point (Y up) placed in the schematic (Y down): rotation counter-clockwise on screen, then mirror."""
    sx, sy = px, -py
    angle = math.radians(at[2])
    cos, sin = round(math.cos(angle), 9), round(math.sin(angle), 9)
    x, y = sx * cos + sy * sin, -sx * sin + sy * cos
    if mirror == "x":
        y = -y
    elif mirror == "y":
        x = -x
    return at[0] + x, at[1] + y


# --------------------------------------------------------------------------- #
# Symbol libraries, footprints, projects, legacy files
# --------------------------------------------------------------------------- #

def library_symbols(doc: KicadDoc) -> list[LibSymbol]:
    if doc.root is None:
        return []
    return [parse_lib_symbol(node) for node in doc.root.children("symbol")]


def describe_symbol_library(doc: KicadDoc, max_items: int = 300) -> str:
    symbols = library_symbols(doc)
    lines = [f"KiCad symbol library {doc.path.name} ({doc.release}, file version {doc.version}): {len(symbols)} symbols"]
    by_name = {s.name: s for s in symbols}
    for symbol in symbols[:max_items]:
        pins = symbol.pins or (by_name[symbol.extends].pins if symbol.extends in by_name else [])
        extra = []
        if symbol.extends:
            extra.append(f"derived from {symbol.extends}")
        if symbol.power:
            extra.append("power symbol")
        if symbol.units > 1:
            extra.append(f"{symbol.units} units")
        description = symbol.properties.get("Description") or symbol.properties.get("ki_description", "")
        footprint = symbol.properties.get("Footprint", "")
        lines.append(f"- {symbol.name}: {len(pins)} pins{', ' + ', '.join(extra) if extra else ''}"
                     f"{' | footprint ' + footprint if footprint else ''}{' | ' + description[:100] if description else ''}")
    if len(symbols) > max_items:
        lines.append(f"... and {len(symbols) - max_items} more")
    return "\n".join(lines)
