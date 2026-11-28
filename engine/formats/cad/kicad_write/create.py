"""New KiCad schematics from verifiable symbols, and the BOM / netlist exports."""

from __future__ import annotations

import csv
import io
import json
import math
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.cad.kicad import (
    KicadDoc, KicadError, Schematic, board_nets, pin_text, read_schematic, schematic_nets, transform,
)
from engine.formats.cad.kicad_lib import ResolvedSymbol, SymbolSources
from engine.formats.cad.sexpr import number, parse, quote

from engine.formats.cad.kicad_write.edits import SCHEMATIC_VERSION_8, _pair


GRID = 2.54
STUB = 2.54                         # length of the wire from a pin to its net label
SCHEMATIC_VERSION_9 = 20250114
LIBRARY_VERSION_9 = 20241209
MAX_COMPONENTS = 500
FORMULA_START = re.compile(r"^[=@\t\r]|^[+-].*[(!|=]")   # a CSV cell a spreadsheet would run as a formula
EXPORTS = ("bom_csv", "netlist_txt", "netlist_json")
PAPERS = (("A4", 297.0, 210.0), ("A3", 420.0, 297.0), ("A2", 594.0, 420.0), ("A1", 841.0, 594.0))


# --------------------------------------------------------------------------- #
# New schematics
# --------------------------------------------------------------------------- #

@dataclass
class Created:
    text: str
    log: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    nets: dict[str, list[str]] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)
    release: str = "KiCad 8"


def _uuid() -> str:
    return str(uuid.uuid4())


def _pin_lookup(symbol: ResolvedSymbol, unit: int, wanted: str):
    pins = symbol.symbol.pins_of_unit(unit)
    by_number = [p for p in pins if p.number == wanted]
    if by_number:
        return by_number[0]
    by_name = [p for p in pins if p.name == wanted or p.name.lower() == wanted.lower()]
    if len(by_name) == 1:
        return by_name[0]
    if len(by_name) > 1:
        raise KicadError(f"several pins of {symbol.lib_id} are named {wanted} ({', '.join(p.number for p in by_name)}): "
                         "use the pin number")
    names = ", ".join(f"{p.number}" + (f" ({p.name})" if p.name not in ("~", "", p.number) else "") for p in pins[:40])
    raise KicadError(f"{symbol.lib_id} has no pin {wanted} (pins: {names})")


def _snap(value: float) -> float:
    return round(value / GRID) * GRID


def _extent(symbol: ResolvedSymbol, unit: int) -> tuple[float, float, float, float]:
    xs = [p.x for p in symbol.symbol.pins_of_unit(unit)]
    ys = [-p.y for p in symbol.symbol.pins_of_unit(unit)]
    if symbol.symbol.body:
        x0, y0, x1, y1 = symbol.symbol.body
        xs += [x0, x1]
        ys += [-y0, -y1]
    return min(xs), min(ys), max(xs), max(ys)


def _nets_from_spec(spec: dict) -> list[tuple[str, list[str]]]:
    groups: list[tuple[str, list[str]]] = []
    nets = spec.get("nets") or {}
    if isinstance(nets, dict):
        for name, members in nets.items():
            if not isinstance(members, list):
                raise KicadError(f"net {name}: give a list of pins such as [\"R1.1\", \"D1.2\"]")
            groups.append((str(name), [str(m) for m in members]))
    elif isinstance(nets, list):
        for item in nets:
            if not isinstance(item, dict) or not isinstance(item.get("pins"), list):
                raise KicadError("nets: {\"NAME\": [\"R1.1\", ...]} or [{\"name\": ..., \"pins\": [...]}]")
            groups.append((str(item.get("name") or ""), [str(m) for m in item["pins"]]))
    for pair in spec.get("connections") or []:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            raise KicadError("connections: [[\"R1.1\", \"D1.2\"], ...] (two or more pins each)")
        groups.append(("", [str(m) for m in pair]))
    # groups sharing a pin are one net
    merged: list[tuple[str, list[str]]] = []
    for name, members in groups:
        overlapping = [g for g in merged if set(g[1]) & set(members)]
        names = {n for n, _m in overlapping if n} | ({name} if name else set())
        if len(names) > 1:
            raise KicadError(f"nets {', '.join(sorted(names))} share a pin: they would be one net")
        pins = list(dict.fromkeys([m for g in overlapping for m in g[1]] + members))
        merged = [g for g in merged if g not in overlapping] + [(next(iter(names), ""), pins)]
    return merged


def create_schematic(spec: dict, sources: SymbolSources, project: str) -> Created:
    components = spec.get("components") or spec.get("parts") or []
    if not isinstance(components, list) or not components:
        raise KicadError("components must be a non-empty list: [{\"ref\": \"R1\", \"symbol\": \"Device:R\", "
                         "\"value\": \"330\"}]")
    if len(components) > MAX_COMPONENTS:
        raise KicadError(f"at most {MAX_COMPONENTS} components in one schematic")
    created = Created("")
    resolved: dict[str, ResolvedSymbol] = {}
    placed = []
    refs = set()
    for number_, item in enumerate(components, 1):
        if not isinstance(item, dict):
            raise KicadError(f"component {number_} is not an object")
        ref = str(item.get("ref") or "").strip()
        if not ref or re.search(r"[\s.]", ref):
            raise KicadError(f"component {number_}: \"ref\" is required, without spaces or dots (e.g. R1)")
        if ref in refs:
            raise KicadError(f"reference {ref} is used twice")
        refs.add(ref)
        lib_id = str(item.get("symbol") or item.get("lib_id") or "").strip()
        if lib_id not in resolved:
            resolved[lib_id] = sources.resolve(lib_id)
            created.sources.append(f"{resolved[lib_id].lib_id} from {resolved[lib_id].source}")
        symbol = resolved[lib_id]
        unit = int(item.get("unit") or 1)
        if unit < 1 or unit > symbol.symbol.units:
            raise KicadError(f"{ref}: {lib_id} has {symbol.symbol.units} unit(s), not unit {unit}")
        placed.append({"ref": ref, "symbol": symbol, "unit": unit, "item": item})
    groups = _nets_from_spec(spec)
    pin_of: dict[str, tuple[dict, object]] = {}
    for name, members in groups:
        if len(members) < 2 and not name:
            raise KicadError(f"a connection needs at least two pins: {members}")
        for member in members:
            ref, _, pin = member.rpartition(".")
            entry = next((p for p in placed if p["ref"] == ref), None)
            if entry is None or not pin:
                raise KicadError(f"{member}: write pins as REF.PIN with a component of this schematic (e.g. R1.1)")
            pin_of[member] = (entry, _pin_lookup(entry["symbol"], entry["unit"], pin))
    _place(placed, spec)
    paper = _paper(placed)
    sheet_uuid = _uuid()
    version = SCHEMATIC_VERSION_9 if any(s.version >= LIBRARY_VERSION_9 for s in resolved.values()) else SCHEMATIC_VERSION_8
    created.release = "KiCad 9" if version == SCHEMATIC_VERSION_9 else "KiCad 8"
    body = []
    labels, wires = [], []
    auto = 0
    for name, members in groups:
        if not name:
            auto += 1
            name = f"N{auto}"
            while any(n == name for n, _m in groups):
                auto += 1
                name = f"N{auto}"
        created.nets[name] = members
        for member in members:
            entry, pin = pin_of[member]
            x, y = transform(pin.x, pin.y, (entry["x"], entry["y"], 0.0))
            angle = math.radians(pin.angle)
            ox, oy = -math.cos(angle), math.sin(angle)              # away from the body, on screen (Y down)
            ex, ey = round(x + ox * STUB, 4), round(y + oy * STUB, 4)
            wires.append((x, y, ex, ey))
            label_angle = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}.get((round(ox), round(oy)), 0)
            labels.append((name, ex, ey, label_angle))
    for name, x, y, angle in labels:
        justify = "left bottom" if angle in (0, 90) else "right bottom"
        body.append(f'\t(label {quote(name)}\n\t\t(at {number(x)} {number(y)} {angle})\n'
                    f'\t\t(effects (font (size 1.27 1.27)) (justify {justify}))\n\t\t(uuid "{_uuid()}")\n\t)')
    for x1, y1, x2, y2 in wires:
        body.append(f'\t(wire\n\t\t(pts (xy {number(x1)} {number(y1)}) (xy {number(x2)} {number(y2)}))\n'
                    f'\t\t(stroke (width 0) (type default))\n\t\t(uuid "{_uuid()}")\n\t)')
    for entry in placed:
        body.append(_symbol_instance(entry, project, sheet_uuid))
        created.log.append(f"{entry['ref']}: {entry['symbol'].lib_id} at ({number(entry['x'])}, {number(entry['y'])}) mm")
    lib_texts = "\n".join("\t\t" + symbol.text for symbol in resolved.values())
    title = str(spec.get("title") or "").strip()
    title_block = f"\t(title_block\n\t\t(title {quote(title)})\n\t)\n" if title else ""
    generator_version = "9.0" if version == SCHEMATIC_VERSION_9 else "8.0"
    created.text = (f'(kicad_sch\n\t(version {version})\n\t(generator "carlegid")\n\t(generator_version '
                    f'"{generator_version}")\n\t(uuid "{sheet_uuid}")\n\t(paper "{paper}")\n{title_block}'
                    f"\t(lib_symbols\n{lib_texts}\n\t)\n" + "\n".join(body)
                    + '\n\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n)\n')
    _check_created(created, project)
    return created


def _place(placed: list[dict], spec: dict) -> None:
    """Grid placement left to right, rows by the tallest symbol; explicit "at" positions are kept (snapped)."""
    cursor_x, cursor_y, row_height = 25.4, 25.4, 0.0
    limit = 25.4 + max(250.0, 60.0 * math.sqrt(len(placed)))
    for entry in placed:
        x0, y0, x1, y1 = _extent(entry["symbol"], entry["unit"])
        at = entry["item"].get("at")
        if isinstance(at, (list, tuple)) and len(at) >= 2:
            x, y = _pair(at, f"{entry['ref']} at")
            entry["x"], entry["y"] = _snap(x), _snap(y)
            continue
        width, height = (x1 - x0) + 2 * (STUB + 12.7), (y1 - y0) + 2 * (STUB + 7.62)
        if cursor_x + width > limit and cursor_x > 25.4:
            cursor_x, cursor_y, row_height = 25.4, cursor_y + row_height, 0.0
        entry["x"] = _snap(cursor_x - x0 + STUB + 12.7)
        entry["y"] = _snap(cursor_y - y0 + STUB + 7.62)
        cursor_x += width
        row_height = max(row_height, height)


def _paper(placed: list[dict]) -> str:
    width = max((e["x"] for e in placed), default=0) + 40
    height = max((e["y"] for e in placed), default=0) + 40
    for name, w, h in PAPERS:
        if width <= w and height <= h:
            return name
    return PAPERS[-1][0]


def _symbol_instance(entry: dict, project: str, sheet_uuid: str) -> str:
    symbol: ResolvedSymbol = entry["symbol"]
    item = entry["item"]
    x, y, ref, unit = entry["x"], entry["y"], entry["ref"], entry["unit"]
    defaults = dict(symbol.symbol.properties)
    values = {"Reference": ref, "Value": str(item.get("value") or defaults.get("Value") or symbol.lib_id.split(":")[-1]),
              "Footprint": str(item.get("footprint") if item.get("footprint") is not None else defaults.get("Footprint", "")),
              "Datasheet": defaults.get("Datasheet", "~"), "Description": defaults.get("Description", "")}
    extra = item.get("properties") or {}
    if not isinstance(extra, dict):
        raise KicadError(f"{ref}: properties must be an object")
    values.update({str(k): str(v) for k, v in extra.items()})
    x0, y0, x1, y1 = _extent(symbol, unit)
    lines = [f'\t(symbol\n\t\t(lib_id {quote(symbol.lib_id)})\n\t\t(at {number(x)} {number(y)} 0)\n\t\t(unit {unit})',
             "\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n\t\t(on_board yes)\n\t\t(dnp no)",
             f'\t\t(uuid "{_uuid()}")']
    for n, (name, value) in enumerate(values.items()):
        if name == "Reference":
            position, visible = (x + x1 + 1.27, y + y0 - 1.27), True
        elif name == "Value":
            position, visible = (x + x1 + 1.27, y + y1 + 1.27), True
        else:
            position, visible = (x, y + n * 0.01), False
        effects = "(effects (font (size 1.27 1.27))" + (" (justify left))" if visible else " (hide yes))")
        lines.append(f"\t\t(property {quote(name)} {quote(value)}\n\t\t\t(at {number(position[0])} "
                     f"{number(position[1])} 0)\n\t\t\t{effects}\n\t\t)")
    for pin in symbol.symbol.pins_of_unit(unit):
        lines.append(f'\t\t(pin {quote(pin.number)}\n\t\t\t(uuid "{_uuid()}")\n\t\t)')
    lines.append(f'\t\t(instances\n\t\t\t(project {quote(project)}\n\t\t\t\t(path "/{sheet_uuid}"\n'
                 f'\t\t\t\t\t(reference {quote(ref)})\n\t\t\t\t\t(unit {unit})\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)')
    return "\n".join(lines)


def _check_created(created: Created, project: str) -> None:
    """The new text read back: every requested net is one net, no two requested nets touch."""
    doc = KicadDoc("schematic", Path(f"{project}.kicad_sch"), created.text, parse(created.text), SCHEMATIC_VERSION_8)
    sch = read_schematic(doc)
    if sch.problems:
        raise KicadError("the schematic written does not read back cleanly: " + "; ".join(sch.problems))
    nets, unconnected_pins, _full = schematic_nets(sch)
    by_pin = {f"{p.ref}.{p.number}": net.name for net in nets for p in net.pins}
    for name, members in created.nets.items():
        numbers = []
        for member in members:
            ref, _, pin = member.rpartition(".")
            component = sch.component(ref)
            match = next((p for p in component.pins if p.number == pin or p.name == pin), None) if component else None
            numbers.append(f"{ref}.{match.number}" if match else member)
        found = {by_pin.get(m) for m in numbers}
        if len(found) != 1 or None in found:
            raise KicadError(f"net {name} did not come out as one net when read back ({', '.join(numbers)}): "
                             "symbols overlap; give the components explicit \"at\" positions further apart")
        net = next(n for n in nets if n.name in found)
        extra = {f"{p.ref}.{p.number}" for p in net.pins} - set(numbers)
        if extra:
            raise KicadError(f"net {name} touches pins it should not ({', '.join(sorted(extra))}): symbols overlap; "
                             "give the components explicit \"at\" positions further apart")
    unconnected = [pin_text(p) for p in unconnected_pins]
    if unconnected:
        created.warnings.append("Pins left unconnected (KiCad's ERC will list them; mark them no-connect in KiCad if "
                                "intended): " + ", ".join(unconnected[:40]))


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #

def bom_rows(model) -> list[dict]:
    if isinstance(model, Schematic):
        rows = {}
        for c in model.parts():
            if not c.in_bom:
                continue
            row = rows.setdefault(c.ref, {"Reference": c.ref, "Value": c.value, "Footprint": c.footprint,
                                          "Symbol": c.lib_id, "DNP": "yes" if c.dnp else ""})
            row["Value"] = row["Value"] or c.value
        return [rows[k] for k in sorted(rows, key=_sort_ref)]
    return [{"Reference": f.ref, "Value": f.value, "Footprint": f.lib, "Side": "bottom" if f.layer.startswith("B.") else "top",
             "X": number(f.at[0]), "Y": number(f.at[1]), "Rotation": number(f.at[2])}
            for f in sorted(model.footprints, key=lambda f: _sort_ref(f.ref))]


def _csv_cell(value) -> str:
    """A BOM cell that a spreadsheet shows as text: "=HYPERLINK(...)" in a file's Value is not run as a formula."""
    text = str(value)
    return "'" + text if FORMULA_START.match(text) else text


def _sort_ref(ref: str):
    match = re.match(r"([A-Za-z#_]*)(\d*)", ref)
    return (match.group(1), int(match.group(2) or 0), ref) if match else (ref, 0, ref)


def netlist_of(model) -> dict[str, list[str]]:
    if isinstance(model, Schematic):
        return {net.name: [f"{p.ref}.{p.number}" for p in net.pins] for net in schematic_nets(model)[0]}
    return board_nets(model)


def export(model, kinds: list[str], folder: Path, stem: str) -> list[Path]:
    from engine.tools.formats.fritzing import free_target

    files = []
    for kind in kinds:
        if kind not in EXPORTS:
            raise KicadError(f"unknown export {kind}: use {', '.join(EXPORTS)}")
        if kind == "bom_csv":
            rows = [{key: _csv_cell(value) for key, value in row.items()} for row in bom_rows(model)]
            buffer = io.StringIO()
            if rows:
                writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            target = free_target(folder, f"{stem}_bom", ".csv")
            target.write_text(buffer.getvalue(), encoding="utf-8")
        elif kind == "netlist_txt":
            target = free_target(folder, f"{stem}_netlist", ".txt")
            target.write_text("\n".join(f"{name}: {' '.join(pins)}" for name, pins in netlist_of(model).items()) + "\n",
                              encoding="utf-8")
        else:
            target = free_target(folder, f"{stem}_netlist", ".json")
            target.write_text(json.dumps(netlist_of(model), indent=2, ensure_ascii=False), encoding="utf-8")
        files.append(target)
    return files
