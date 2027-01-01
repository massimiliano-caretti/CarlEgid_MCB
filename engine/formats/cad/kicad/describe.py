"""Text descriptions of KiCad projects and files (legacy formats included)."""

from __future__ import annotations

import json
import re
from pathlib import Path


from engine.formats.cad.kicad.symbols import describe_symbol_library, library_symbols
from engine.formats.cad.kicad.detect import KICAD_SUFFIXES, KIND_LABELS, KicadError, MAX_FILE_BYTES, glob_escape, load
from engine.formats.cad.kicad.schematic import _ref_key, describe_schematic, read_schematic, schematic_nets
from engine.formats.cad.kicad.board import board_nets, describe_board, describe_footprint, read_board
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.cad.kicad.detect import KicadDoc


def describe_project(doc: KicadDoc) -> str:
    try:
        data = json.loads(doc.text)
    except json.JSONDecodeError as exc:
        if doc.text.lstrip().startswith("update="):
            return (f"{doc.path.name} is a KiCad 5 (or older) project file (INI text, not JSON): open the project in "
                    "KiCad 6+ to convert it.")
        raise KicadError(f"{doc.path.name}: not a valid KiCad project file ({exc})") from exc
    if not isinstance(data, dict):
        raise KicadError(f"{doc.path.name}: not a KiCad project file")
    def section(value) -> dict:              # a hand-edited file may put a list where a table goes (review 2026-10-29)
        return value if isinstance(value, dict) else {}

    meta = section(data.get("meta"))
    lines = [f"KiCad project {doc.path.name} (project file version {meta.get('version', '?')})"]
    folder = doc.path.parent
    stem = doc.path.stem
    companions = [p.name for p in sorted(folder.glob(f"{glob_escape(stem)}.*")) if p.suffix.lower() in KICAD_SUFFIXES
                  and p != doc.path]
    for extra in ("sym-lib-table", "fp-lib-table"):
        if (folder / extra).is_file():
            companions.append(extra)
    if companions:
        lines.append("Project files next to it: " + ", ".join(companions))
    classes = section(data.get("net_settings")).get("classes") or []
    if isinstance(classes, list) and classes:
        lines.append("Net classes: " + "; ".join(
            f"{c.get('name')} (clearance {c.get('clearance')} mm, track {c.get('track_width')} mm, via "
            f"{c.get('via_diameter')}/{c.get('via_drill')} mm)" for c in classes[:12] if isinstance(c, dict)))
    rules = section(section(section(data.get("board")).get("design_settings")).get("rules"))
    if rules:
        keys = ("min_clearance", "min_track_width", "min_via_diameter", "min_through_hole_diameter", "min_copper_edge_clearance")
        lines.append("Design rules: " + ", ".join(f"{k} {rules[k]}" for k in keys if k in rules))
    sheets = data.get("sheets") or []
    if isinstance(sheets, list) and sheets:
        lines.append("Sheets: " + ", ".join(str(s[1]) if isinstance(s, list) and len(s) > 1 else str(s) for s in sheets[:30]))
    variables = section(data.get("text_variables"))
    if variables:
        lines.append("Text variables: " + ", ".join(f"{k}={v}" for k, v in list(variables.items())[:20]))
    return "\n".join(lines)


LEGACY_NOTE = ("This is the KiCad 5 (or older) legacy format, not the S-expression format of KiCad 6+: CarlEgid lists "
               "what the text says but computes no nets and cannot edit it. Open it in KiCad 6 or newer and save it "
               "(it is converted to {target}) for the full reading and for edits.")


def describe_legacy(doc: KicadDoc, max_items: int = 200) -> str:
    text = doc.text
    if doc.kind == "legacy_symbol_lib":
        names = re.findall(r"^DEF\s+(\S+)\s+(\S+)", text, re.MULTILINE)
        lines = [f"KiCad legacy symbol library {doc.path.name}: {len(names)} symbols"]
        lines += [f"- {name} (reference {ref})" for name, ref in names[:max_items]]
        lines.append(LEGACY_NOTE.format(target=".kicad_sym"))
        return "\n".join(lines)
    header = text.splitlines()[0] if text else ""
    components = []
    for block in re.findall(r"\$Comp\n(.*?)\$EndComp", text, re.DOTALL):
        match = re.search(r"^L\s+(\S+)\s+(\S+)", block, re.MULTILINE)
        fields = dict(re.findall(r'^F\s+(\d+)\s+"((?:[^"\\]|\\.)*)"', block, re.MULTILINE))
        if match:
            components.append((match.group(2), match.group(1), fields.get("1", ""), fields.get("2", "")))
    wires = len(re.findall(r"^Wire Wire Line", text, re.MULTILINE))
    sheets = len(re.findall(r"^\$Sheet", text, re.MULTILINE))
    real = [c for c in components if not c[0].startswith("#")]
    lines = [f"KiCad legacy schematic {doc.path.name} ({header.strip()}): {len(real)} components, {wires} wires"
             f"{f', {sheets} sheets' if sheets else ''}"]
    lines += [f"- {ref}: {value or '-'} | {footprint or 'no footprint'} | {lib}"
              for ref, lib, value, footprint in sorted(real, key=lambda c: _ref_key(c[0]))[:max_items]]
    lines.append(LEGACY_NOTE.format(target=".kicad_sch"))
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Whole-file descriptions
# --------------------------------------------------------------------------- #

def describe(doc: KicadDoc):
    """(text, model): model is the Schematic / Board when there is one (for previews and exports)."""
    if doc.kind == "schematic":
        sch = read_schematic(doc)
        return describe_schematic(sch), sch
    if doc.kind == "pcb":
        board = read_board(doc)
        return describe_board(board), board
    if doc.kind == "symbol_lib":
        return describe_symbol_library(doc), None
    if doc.kind == "footprint":
        return describe_footprint(doc), None
    if doc.kind == "project":
        return describe_project(doc), None
    return describe_legacy(doc), None


def short_description(path: Path, max_bytes: int = MAX_FILE_BYTES) -> str:
    """One line for an uploaded KiCad file."""
    doc = load(path, max_bytes)
    if doc.kind == "schematic":
        sch = read_schematic(doc)
        nets, _unconnected, _full = schematic_nets(sch)
        return (f"KiCad schematic ({doc.release}): {len(sch.parts())} components, {len(nets)} nets"
                f"{f', {len(sch.sheets)} sub-sheets' if sch.sheets else ''}")
    if doc.kind == "pcb":
        board = read_board(doc)
        box = board.outline_box()
        size = "" if box.empty else f", {box.size[0]:.1f} x {box.size[1]:.1f} mm"
        return (f"KiCad board ({doc.release}): {len(board.footprints)} footprints, {len(board.copper_layers())} copper "
                f"layers, {len(board_nets(board))} nets{size}")
    if doc.kind == "symbol_lib":
        return f"KiCad symbol library ({doc.release}): {len(library_symbols(doc))} symbols"
    if doc.kind == "footprint":
        return f"KiCad footprint {doc.root.atom(0)}: {len(doc.root.children('pad'))} pads"
    if doc.kind == "project":
        return "KiCad project file"
    return f"{KIND_LABELS[doc.kind]} (KiCad 5 format, not S-expression: convert it by saving it in KiCad 6+)"
