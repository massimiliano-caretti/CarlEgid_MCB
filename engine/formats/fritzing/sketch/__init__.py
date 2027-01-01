"""
Reading of Fritzing files: sketches (.fzz = zip of one .fz + bundled custom parts, or a bare .fz) and parts
(.fzp, .fzpz = zip of one .fzp and its SVGs).

A sketch's .fz is <module fritzingVersion=...> with <instances>: one <instance moduleIdRef modelIndex path> per part,
wire, note..., each with <title>, <property name value> and <views> (breadboardView, schematicView, pcbView: geometry
and <connectors><connector connectorId layer><connects><connect connectorId modelIndex layer/>). A connection is
written on BOTH endpoints. Wires are instances too (moduleIdRef WireModuleID), each living in one view (its
wireFlags: breadboard wire, schematic trace 128, pcb trace 4).

The netlist is computed per view with a union-find over the connectors: every <connect> joins two connectors, a wire
joins its two ends, a part's buses join its internal pins (from its definition: bundled, or the local parts library),
schematic net labels / power symbols with the same name join their nets. Breadboard strips without the breadboard's
definition are ASSUMED from the pin names (pinNA..pinNE, pinNF..pinNJ) and said so. Comparing the views shows what
is connected in one and not (yet) in another: Fritzing draws those as ratsnest lines still to route, and a connection
present in the breadboard but missing from the schematic (or the other way round) is a common mistake.

Archives: read in memory with the limits and the zip-slip checks of engine/tools/files/inspect.py (check_listing,
member_target); links and special members are never read. XML: xmlsafe.parse (no DTD, bounded).
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: model, netlist, describe. Every name of the old module stays importable from here:
# its imports, then its definitions (re-exports).
import html
import re
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.fritzing.parts import VIEW_TAGS, VIEWS, Library, PartDef, parse_fzp
from engine.formats.common.budget import check_size
from engine.formats.fritzing.xmlsafe import FritzingError, Node, parse

from engine.formats.fritzing.sketch.model import (
    BOARD_MODULE,
    Container,
    FRITZING_SUFFIXES,
    Instance,
    MAX_FILE_BYTES,
    NOTE_MODULE,
    OTHER_MODULE,
    PART_SUFFIXES,
    PCB_TRACE_FLAG,
    RATSNEST_FLAG,
    SCHEMATIC_TRACE_FLAG,
    SKETCH_SUFFIXES,
    STRIP_PIN,
    SYMBOL_MODULE,
    Sketch,
    VIA_MODULE,
    WIRE_MODULE,
    _kind,
    _limits,
    _wire_home,
    is_fritzing_file,
    load_parts,
    load_sketch,
    note_text,
    parse_sketch,
    read_container,
    read_zip,
)
from engine.formats.fritzing.sketch.netlist import (
    BOM_SKIPPED_PROPERTIES,
    Checks,
    UnionFind,
    ViewNets,
    _endpoint_order,
    _natural,
    _on_used_bus,
    _symbol_key,
    bom,
    checks,
    connects_of,
    netlist,
    part_properties,
    view_differences,
    view_nets,
)
from engine.formats.fritzing.sketch.describe import (
    MAX_LISTED,
    _clip,
    describe_file,
    describe_parts,
    describe_sketch,
    net_line,
    netlist_dict,
    netlist_text,
    part_summary,
    short_description,
)
