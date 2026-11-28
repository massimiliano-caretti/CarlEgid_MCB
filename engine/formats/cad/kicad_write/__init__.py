"""
Writing KiCad files: edits of a COPY of a schematic or board, new schematics from verifiable symbols, exports.

Edits (edit_file) are byte-preserving splices on the parsed S-expression (engine/formats/cad/sexpr.py keeps every offset):
  set_property  {"ref": "R1", "name": "Value", "value": "1k"}   (a missing property is added, hidden)
  rename        {"ref": "R1", "to": "R10"}                     (also the instance data of KiCad 6-9 schematics)
  move          {"ref": "R1", "by": [dx, dy]} or {"to": [x, y]} (millimetres; schematic fields move along)
  remove        {"ref": "R1"}
Everything else stays byte for byte the original. After the edits the file is parsed again and its nets compared
with the original's (schematic: computed nets, board: the pads' nets), so the tool can show what changed.
A board's footprint is never swapped here (its pads would have to change): that is done in KiCad (update the board
from the schematic).

New schematics (create_schematic) use only symbols that engine/formats/cad/kicad_lib.py can find and read; each symbol is
embedded in lib_symbols as KiCad does, the components are placed on a 2.54 mm grid, and every connection is a short
wire from the pin with a net label at its end (pins with the same label are connected in KiCad, so nothing has to be
routed by hand). The result is read back by CarlEgid's reader and its nets compared with the requested ones; nobody
opened it in KiCad here, and the tool result says so.
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: edits, create. Every name of the old module stays importable from here: its imports,
# then its definitions (re-exports).
import csv
import io
import json
import math
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.cad.kicad import (
    Board, KicadDoc, KicadError, Schematic, board_nets, load, net_diff, pin_text, read_board, read_schematic,
    schematic_nets, transform,
)
from engine.formats.cad.kicad_lib import ResolvedSymbol, SymbolSources
from engine.formats.cad.sexpr import Node, number, parse, quote

from engine.formats.cad.kicad_write.edits import (
    EditResult,
    MAX_COORDINATE_MM,
    SCHEMATIC_VERSION_8,
    _apply_edits,
    _apply_one,
    _at_text,
    _fp_text,
    _hidden_effects,
    _indent_before,
    _insert_child,
    _items_of,
    _line_start,
    _nets_of,
    _pair,
    _property_node,
    _splice,
    _sync_symbol_instances,
    edit_file,
    edit_text,
)
from engine.formats.cad.kicad_write.create import (
    Created,
    EXPORTS,
    FORMULA_START,
    GRID,
    LIBRARY_VERSION_9,
    MAX_COMPONENTS,
    PAPERS,
    SCHEMATIC_VERSION_9,
    STUB,
    _check_created,
    _csv_cell,
    _extent,
    _nets_from_spec,
    _paper,
    _pin_lookup,
    _place,
    _snap,
    _sort_ref,
    _symbol_instance,
    _uuid,
    bom_rows,
    create_schematic,
    export,
    netlist_of,
)

__all__ = ["Board", "Created", "EXPORTS", "EditResult", "create_schematic", "edit_file", "edit_text", "export"]
