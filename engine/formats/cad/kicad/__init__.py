"""
KiCad files: schematics (.kicad_sch), boards (.kicad_pcb), symbol libraries (.kicad_sym), footprints (.kicad_mod) and
projects (.kicad_pro, JSON), read with the standard library (KiCad itself is optional).

Versions, honestly:
  - KiCad 6, 7, 8 and 9 write S-expressions with a `(version YYYYMMDD)` token: the date says which KiCad wrote the file
    (KICAD_VERSIONS); a newer date than the ones known here is read best-effort and the description says so.
  - KiCad 4-5 boards (.kicad_pcb, `module` instead of `footprint`, arcs as centre + angle) are S-expressions too and
    are read.
  - KiCad 5 (and older) schematics (.sch, "EESchema Schematic File Version") and symbol libraries (.lib,
    "EESchema-LIBRARY") are NOT S-expressions: they are detected, their components listed from the text, and the
    description says to open and save them in KiCad 6+ for the full reading (nets) and for edits.

Schematic nets are computed by CarlEgid from the geometry: pin positions (library pin + symbol position, rotation and
mirror), wire ends and wire segments, junctions, labels with the same name, power symbols and hidden power pins.
KiCad's own netlist (Tools > Generate netlist / ERC) is the reference; the description says the nets are computed.
Board nets come from the file itself (every pad carries its net).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: symbols, detect, schematic, board, describe. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.cad.sexpr import Node, SexprError, finite_numbers, parse

from engine.formats.cad.kicad.symbols import (
    LibPin,
    LibSymbol,
    UNIT_NAME,
    _float_list,
    _graphic_points,
    _whole,
    describe_symbol_library,
    library_symbols,
    parse_lib_symbol,
    properties_of,
    transform,
)
from engine.formats.cad.kicad.detect import (
    KICAD_SUFFIXES,
    KICAD_VERSIONS,
    KIND_LABELS,
    KicadDoc,
    KicadError,
    LEGACY_SUFFIXES,
    MAX_FILE_BYTES,
    MAX_SEGMENT_CHECKS,
    ROOT_HEADS,
    _head_bytes,
    detect,
    glob_escape,
    is_kicad_file,
    load,
    read_text,
    release_of,
)
from engine.formats.cad.kicad.schematic import (
    Component,
    Label,
    Net,
    Pin,
    Schematic,
    _Union,
    _at,
    _component,
    _key,
    _on_segment,
    _ref_key,
    describe_schematic,
    net_diff,
    netlist_signature,
    pin_text,
    read_schematic,
    schematic_nets,
)
from engine.formats.cad.kicad.board import (
    Board,
    Footprint,
    Pad,
    _footprint,
    _is_number,
    _layer_names,
    _net_of,
    _rotate,
    _shape_points,
    _three_point_arc,
    board_nets,
    describe_board,
    describe_footprint,
    read_board,
)
from engine.formats.cad.kicad.describe import (
    LEGACY_NOTE,
    describe,
    describe_legacy,
    describe_project,
    short_description,
)
