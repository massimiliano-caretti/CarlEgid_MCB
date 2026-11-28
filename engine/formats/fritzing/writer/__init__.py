"""
Writing Fritzing sketches: safe edits of an existing .fzz / .fz, new sketches from verifiable part definitions, and
exports (BOM CSV, netlist text / JSON).

Edits splice the ORIGINAL bytes of the .fz (xmlsafe gives every element's byte offsets): a property value, a title, a
new wire / trace instance, a <connect> written on BOTH endpoints, a removed wire with every connect that pointed to
it, a new note. Everything else stays byte-for-byte; the other members of a .fzz are copied unchanged (same names,
dates and compression). Operations apply one after the other, the file being parsed again after each step, and the
result is read back by the reader (sketch.py): it must parse, hold no one-sided or dangling connection the original
did not have, and its netlist is compared with the original's (the diff is shown).

New sketches use ONLY parts whose module id can be verified: parts of a template sketch the user gives, custom part
files (.fzp / .fzpz, bundled into the .fzz as Fritzing does), or Fritzing's own parts library when it is on this
computer. A wrong moduleIdRef makes Fritzing drop the part, so an unknown one is refused, never invented. Parts sit on
a simple grid in each view; every connection is a breadboard wire (or a trace in the first view both parts share), so
Fritzing shows ratsnest lines in the other views for the user to route.

Nothing here can open the result in Fritzing: the structure is validated by CarlEgid's own reader only.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, elements, create, edits, exports. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import csv
import difflib
import html
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.fritzing.parts import DEFAULT_LAYER, VIEW_ELEMENT, VIEWS, Library, PartDef, parse_fzp
from engine.formats.fritzing.sketch import (
    NOTE_MODULE, WIRE_MODULE, Container, Instance, Sketch, bom, checks, connects_of, load_sketch, netlist,
    netlist_dict, netlist_text, parse_sketch, read_container,
)
from engine.formats.fritzing.xmlsafe import FritzingError, Node, escape, tag

from engine.formats.fritzing.writer.common import (
    DEFAULT_VERSION,
    MAX_OPERATIONS,
    NOTE_LAYER,
    NOTE_PATH,
    PART_Z,
    SWAPPING_PROPERTIES,
    Splicer,
    WIRE_PATH,
    WIRE_STYLE,
    WIRE_Z,
    _block,
    _indented,
    _line_indent,
    _unit,
    append_child,
    remove_node,
)
from engine.formats.fritzing.writer.elements import (
    _float,
    _instances_node,
    _number,
    _part,
    connector_layer,
    endpoint_position,
    next_index,
    next_title,
    note_lines,
    resolve_endpoint,
    seen_connectors,
    wire_lines,
)
from engine.formats.fritzing.writer.create import (
    Created,
    PartSource,
    _bundle_from_files,
    _library_source,
    _suggestions,
    _svg_member_names,
    catalog,
    create_sketch,
    write_created,
)
from engine.formats.fritzing.writer.edits import (
    EditResult,
    OPERATIONS,
    _reparse,
    _shared_view,
    _wire_removal,
    add_connect,
    edit_file,
    edit_sketch,
    net_sets,
    netlist_diff,
    op_add_note,
    op_connect,
    op_disconnect,
    op_remove_wire,
    op_set_property,
    op_set_title,
    validate,
    write_container,
)
from engine.formats.fritzing.writer.exports import (
    EXPORTS,
    bom_csv,
    export,
)
