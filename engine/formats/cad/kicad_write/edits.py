"""Byte-preserving edits of a copy of a KiCad schematic or board, read back and their nets compared."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.cad.kicad import (
    KicadDoc, KicadError, board_nets, load, net_diff, pin_text, read_board, read_schematic, schematic_nets,
)
from engine.formats.cad.sexpr import Node, number, parse, quote


SCHEMATIC_VERSION_8 = 20231120      # KiCad 8 schematic format
MAX_COORDINATE_MM = 100_000.0       # 100 m: beyond any sheet or board, and far from infinity


# --------------------------------------------------------------------------- #
# Edits
# --------------------------------------------------------------------------- #

@dataclass
class EditResult:
    text: str
    log: list[str] = field(default_factory=list)
    diff: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    doc: KicadDoc | None = None


def _splice(text: str, start: int, end: int, replacement: str) -> str:
    return text[:start] + replacement + text[end:]


def _line_start(text: str, offset: int) -> int:
    """Where the line of `offset` starts when only blanks precede it (so a removal takes the whole line)."""
    start = text.rfind("\n", 0, offset) + 1
    return start if not text[start:offset].strip() else offset


def _indent_before(text: str, node: Node) -> str:
    start = text.rfind("\n", 0, node.start) + 1
    blank = text[start:node.start]
    return blank if not blank.strip() else ""


def _insert_child(text: str, node: Node, child: str) -> tuple[int, int, str]:
    """The splice that writes child as the last item of node, on its own line, indented like node's children."""
    children = node.children()
    indent = _indent_before(text, children[-1]) if children else (_indent_before(text, node) + "  ")
    close = node.end - 1
    if "\n" in text[node.start:close]:
        start = len(text[:close].rstrip(" \t\n\r"))
        return start, close, "\n" + indent + child + "\n" + _indent_before(text, node)
    return close, close, " " + child


def _property_node(node: Node, name: str) -> Node | None:
    return next((p for p in node.children("property") if p.atom(0) == name), None)


def _fp_text(node: Node, kind: str) -> Node | None:
    return next((t for t in node.children("fp_text") if t.atom(0) == kind), None)


def _items_of(doc: KicadDoc, ref: str) -> list[Node]:
    """The symbol instances (all units) or the footprint of a reference."""
    found = []
    for node in doc.root.children():
        if doc.kind == "schematic" and node.head == "symbol":
            reference = _property_node(node, "Reference")
            if reference is not None and reference.atom(1) == ref:
                found.append(node)
        elif doc.kind == "pcb" and node.head in ("footprint", "module"):
            reference = _property_node(node, "Reference")
            text = reference.items[2] if reference is not None and len(reference.items) > 2 else None
            if text is None:
                fp = _fp_text(node, "reference")
                text = fp.items[2] if fp is not None and len(fp.items) > 2 else None
            if text is not None and text.text == ref:
                found.append(node)
    return found


def _hidden_effects(version: int, kind: str) -> str:
    if kind == "schematic" and version >= SCHEMATIC_VERSION_8 or kind == "pcb" and version >= 20240108:
        return "(effects (font (size 1.27 1.27)) (hide yes))"
    return "(effects (font (size 1.27 1.27)) hide)"


def _apply_one(doc: KicadDoc, op: dict) -> tuple[str, str]:
    """(new text, log line) for one operation on the current text."""
    kind = str(op.get("op") or "").lower()
    ref = str(op.get("ref") or op.get("part") or "").strip()
    if not ref:
        raise KicadError(f"operation {kind or '?'}: give \"ref\" (a reference such as R1)")
    items = _items_of(doc, ref)
    if not items:
        known = sorted({p.atom(1) for n in doc.root.children() for p in n.children("property")
                        if p.atom(0) == "Reference"} | {t.atom(1) for n in doc.root.children() for t in
                                                         n.children("fp_text") if t.atom(0) == "reference"})
        import difflib

        close = difflib.get_close_matches(ref, known, n=3)
        raise KicadError(f"no component {ref} in {doc.path.name}" + (f" (did you mean {', '.join(close)}?)" if close else ""))
    text = doc.text
    if kind in ("set_property", "set_value", "set_footprint"):
        name = {"set_value": "Value", "set_footprint": "Footprint"}.get(kind) or str(op.get("name") or "").strip()
        value = str(op.get("value", ""))
        if not name:
            raise KicadError("set_property needs \"name\" and \"value\"")
        if name == "Reference":
            return _apply_one(doc, {"op": "rename", "ref": ref, "to": value})
        if doc.kind == "pcb" and name == "Footprint":
            raise KicadError("a board's footprint is not swapped here (its pads would change): change the Footprint "
                             "field in the schematic and use KiCad's 'Update PCB from Schematic'")
        edits = []
        for node in items:
            prop = _property_node(node, name)
            if prop is not None and len(prop.items) > 2:
                edits.append((prop.items[2].start, prop.items[2].end, quote(value)))
                continue
            if doc.kind == "pcb" and name == "Value":
                fp = _fp_text(node, "value")
                if fp is not None:
                    edits.append((fp.items[2].start, fp.items[2].end, quote(value)))
                    continue
            if doc.kind == "pcb" and doc.version < 20240108:
                raise KicadError(f"this board was written by {doc.release}: its footprints keep only reference and "
                                 "value texts; other properties need KiCad 8+")
            at = node.numbers("at") + [0.0, 0.0]
            position = f"(at {number(at[0])} {number(at[1])} 0)" if doc.kind == "schematic" else "(at 0 0 0)"
            layer = ' (layer "F.Fab")' if doc.kind == "pcb" else ""
            edits.append(_insert_child(text, node, f"(property {quote(name)} {quote(value)} {position}{layer} "
                                          f"{_hidden_effects(doc.version, doc.kind)})"))
        text = _apply_edits(text, edits)
        if name in ("Value", "Footprint"):
            text = _sync_symbol_instances(text, doc, items, {name.lower(): value})
        return text, f"{ref}: {name} = {value}"
    if kind == "rename":
        new = str(op.get("to") or op.get("value") or "").strip()
        if not new or re.search(r"\s", new):
            raise KicadError("rename needs \"to\": the new reference, without spaces")
        if _items_of(doc, new):
            raise KicadError(f"{new} already exists in {doc.path.name}")
        edits = []
        for node in items:
            prop = _property_node(node, "Reference")
            target = prop.items[2] if prop is not None and len(prop.items) > 2 else None
            if target is None and doc.kind == "pcb":
                fp = _fp_text(node, "reference")
                target = fp.items[2] if fp is not None else None
            if target is not None:
                edits.append((target.start, target.end, quote(new)))
            for item in node.walk():                      # KiCad 7+: (instances (project (path (reference "R1"))))
                if item.head == "reference" and item.atom(0) == ref and len(item.items) > 1:
                    edits.append((item.items[1].start, item.items[1].end, quote(new)))
        text = _apply_edits(text, edits)
        text = _sync_symbol_instances(text, doc, items, {"reference": new})
        return text, f"{ref} renamed {new}"
    if kind == "move":
        edits = []
        for node in items:
            at_node = node.child("at")
            if at_node is None:
                raise KicadError(f"{ref} has no position to move")
            at = [float(v) for v in at_node.atoms()[:3]] + [0.0] * 3
            if op.get("to") is not None:
                tx, ty = _pair(op.get("to"), "to")
                dx, dy = tx - at[0], ty - at[1]
            else:
                dx, dy = _pair(op.get("by"), "by")
            if doc.kind == "schematic":                   # snapped so that the pins stay on KiCad's grid
                dx, dy = round(dx / 1.27) * 1.27, round(dy / 1.27) * 1.27
            edits.append((at_node.start, at_node.end, _at_text(at_node, at[0] + dx, at[1] + dy)))
            if doc.kind == "schematic":                   # the fields are absolute in a schematic: they move along
                for prop in node.children("property"):
                    prop_at = prop.child("at")
                    if prop_at is not None:
                        values = [float(v) for v in prop_at.atoms()[:3]] + [0.0] * 3
                        edits.append((prop_at.start, prop_at.end, _at_text(prop_at, values[0] + dx, values[1] + dy)))
        text = _apply_edits(text, edits)
        return text, f"{ref} moved by ({number(dx)}, {number(dy)}) mm"
    if kind == "remove":
        edits = [(_line_start(text, node.start), node.end, "") for node in items]
        uuids = {n.value("uuid") for n in items}
        instances = doc.root.child("symbol_instances")          # KiCad 6
        if instances is not None:
            for path in instances.children("path"):
                if path.atom(0).rsplit("/", 1)[-1] in uuids:
                    edits.append((_line_start(text, path.start), path.end, ""))
        text = _apply_edits(text, edits)
        return text, f"{ref} removed"
    raise KicadError(f"unknown operation {kind!r}: use set_property, rename, move or remove")


def _pair(value, name: str) -> tuple[float, float]:
    try:
        x, y = (float(v) for v in list(value)[:2])
    except (TypeError, ValueError):
        raise KicadError(f"move needs \"{name}\": [x, y] in millimetres") from None
    if not all(math.isfinite(v) and abs(v) <= MAX_COORDINATE_MM for v in (x, y)):
        raise KicadError(f"{name}: [x, y] must be finite millimetres within {MAX_COORDINATE_MM:g}")
    return x, y


def _at_text(node: Node, x: float, y: float) -> str:
    rest = node.atoms()[2:]
    return "(at " + " ".join([number(x), number(y)] + rest) + ")"


def _apply_edits(text: str, edits: list[tuple[int, int, str]]) -> str:
    """Splices applied from the end of the text, so the earlier offsets stay valid."""
    last = None
    for start, end, replacement in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        if last is not None and end > last:
            raise KicadError("overlapping edits in one operation")
        text = _splice(text, start, end, replacement)
        last = start
    return text


def _sync_symbol_instances(text: str, doc: KicadDoc, items: list[Node], values: dict[str, str]) -> str:
    """KiCad 6 keeps reference / value / footprint again in (symbol_instances (path ...)): kept in step."""
    if doc.kind != "schematic":
        return text
    root = parse(text)
    instances = root.child("symbol_instances")
    if instances is None:
        return text
    uuids = {n.value("uuid") for n in items}
    edits = []
    for path in instances.children("path"):
        if path.atom(0).rsplit("/", 1)[-1] not in uuids:
            continue
        for key, value in values.items():
            node = path.child(key)
            if node is not None and len(node.items) > 1:
                edits.append((node.items[1].start, node.items[1].end, quote(value)))
    return _apply_edits(text, edits)


def edit_text(doc: KicadDoc, operations: list) -> EditResult:
    if doc.kind not in ("schematic", "pcb") or doc.root is None:
        raise KicadError("only KiCad 6+ schematics (.kicad_sch) and boards (.kicad_pcb) are edited"
                         + (": this is the KiCad 5 legacy format, convert it in KiCad first" if doc.kind.startswith("legacy")
                            else ""))
    if not isinstance(operations, list) or not operations:
        raise KicadError("operations must be a non-empty list")
    before = _nets_of(doc)
    result = EditResult(doc.text)
    current = doc
    for number_, op in enumerate(operations, 1):
        if not isinstance(op, dict):
            raise KicadError(f"operation {number_} is not an object")
        try:
            text, line = _apply_one(current, op)
        except KicadError as exc:
            raise KicadError(f"operation {number_} ({op.get('op')}): {exc}") from exc
        current = KicadDoc(doc.kind, doc.path, text, parse(text), doc.version, doc.generator)
        result.log.append(line)
    result.text, result.doc = current.text, current
    after = _nets_of(current)
    if doc.kind == "schematic":
        result.diff = net_diff(before, after)
        _nets, unconnected, _full = schematic_nets(read_schematic(current))
        if unconnected:
            result.warnings.append("Pins connected to nothing now: " + ", ".join(pin_text(p) for p in unconnected[:30]))
    else:
        old = {k: set(v) for k, v in before.items()}
        new = {k: set(v) for k, v in after.items()}
        for name in sorted(set(old) | set(new)):
            removed, added = old.get(name, set()) - new.get(name, set()), new.get(name, set()) - old.get(name, set())
            if removed:
                result.diff.append(f"- net {name}: {', '.join(sorted(removed))}")
            if added:
                result.diff.append(f"+ net {name}: {', '.join(sorted(added))}")
        if any(op.get("op") == "move" for op in operations if isinstance(op, dict)):
            result.warnings.append("Tracks are not moved with a footprint: run KiCad's DRC and re-route what broke.")
    return result


def _nets_of(doc: KicadDoc):
    if doc.kind == "schematic":
        return schematic_nets(read_schematic(doc))[0]
    return board_nets(read_board(doc))


def edit_file(path: Path, operations: list, target: Path) -> EditResult:
    doc = load(path)
    if doc.text.encode("utf-8", errors="replace") != path.read_bytes():
        raise KicadError(f"{path.name} is not UTF-8 text: it is edited only after KiCad saved it in its current format")
    result = edit_text(doc, operations)
    target.write_text(result.text, encoding="utf-8", newline="")
    check = load(target)                                    # well formed and readable
    read_schematic(check) if check.kind == "schematic" else read_board(check)
    return result
