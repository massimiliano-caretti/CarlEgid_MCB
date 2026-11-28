"""
Model-facing definitions of the CAD and electronics writers (engine/tools/formats/cad.py: edit_kicad,
create_kicad_schematic, create_dxf; engine/tools/formats/fritzing.py: edit_fritzing, create_fritzing): descriptions
and input schemas, kept apart so the tool modules stay short. Every shape is checked against the code that reads it:
engine/formats/cad/kicad_write/ (_apply_one, create_schematic, _nets_from_spec), engine/formats/cad/dxf_write.py
(_normalise, _entity, checked) and engine/formats/fritzing/writer/ (OPERATIONS, create_sketch, resolve_endpoint).

The prompt carries these schemas every turn, so the per-item shapes (an edit's fields, an entity's geometry) are
written once, compactly, in the tool description; the schemas declare the discriminators (op, type) and the
first-level types. The writers check every item and name the bad one in their refusal.
"""

from __future__ import annotations

from typing import Any

from engine.tools.framework.definition import ToolAnnotations

EXPORT_KINDS = ("bom_csv", "netlist_txt", "netlist_json")

# No enum: run() refuses an unknown kind naming the field and the kinds (fritzing.py _exports: any case)
EXPORT = {"type": ["array", "string"], "items": {"type": "string"},
          "description": ", ".join(EXPORT_KINDS) + " (list or comma-separated)"}
_STRINGS = {"type": "array", "items": {"type": "string"}}
_NAME = {"type": "string", "description": "Name without extension"}

# New files only (never replacing an earlier output), read back by CarlEgid's own readers; nothing leaves the computer
ANNOTATIONS = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

# --------------------------------------------------------------------------- KiCad

EDIT_KICAD_DESCRIPTION = (
    "Edits a KiCad 6+ schematic (.kicad_sch) or board (.kicad_pcb) into a NEW file in the chat's outputs folder; "
    "everything not edited is kept byte for byte. Read it first with inspect_file. operations, in order: "
    "{op: set_property, ref, name, value} (set_value / set_footprint: no name); {op: rename, ref, to}; {op: move, "
    "ref, by: [dx, dy] | to: [x, y]} (mm); {op: remove, ref}. No operations: only exports. KiCad 5 files are "
    "refused. Say it was validated by CarlEgid, not opened in KiCad."
)

EDIT_KICAD_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "The .kicad_sch or .kicad_pcb file"},
        "operations": {
            "type": "array", "description": "Edits, in order",
            "items": {"type": "object", "properties": {
                "op": {"type": "string", "enum": ["set_property", "set_value", "set_footprint", "rename", "move",
                                                  "remove"], "description": "The edit"}},
                "required": ["op"]}},
        "export": EXPORT,
        "filename": _NAME,
    },
    "required": ["path"],
}

CREATE_KICAD_DESCRIPTION = (
    "Creates a KiCad 8+ schematic (.kicad_sch) in the chat's outputs folder ONLY from verifiable symbols: a "
    "template's embedded symbols, .kicad_sym libraries, or KiCad's own libraries when installed. Unknown symbols "
    "are refused, never invented. components: [{ref: R1, symbol: Device:R, value?, footprint?, unit?, at?: [x, y] "
    "mm, properties?}] (max 500); nets: {VCC: [R1.1, U1.8]}; connections: [[R1.2, D1.1]] (REF.pin). Say it was "
    "validated by CarlEgid's reader, not opened in KiCad."
)

CREATE_KICAD_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "components": {
            "type": "array", "description": "The components",
            "items": {"type": "object", "properties": {"ref": {"type": "string", "description": "Reference"}},
                      "required": ["ref"]}},
        "nets": {"type": ["object", "array"], "additionalProperties": _STRINGS,
                 "items": {"type": "object", "properties": {"pins": {**_STRINGS, "description": "REF.pin"}}},
                 "description": "Named nets: {name: pins} or [{name, pins}]"},
        "connections": {"type": "array", "items": _STRINGS, "description": "Unnamed nets"},
        "title": {"type": "string", "description": "Title"},
        "template": {"type": "string", "description": "A .kicad_sch with symbols"},
        "symbol_libraries": {**_STRINGS, "description": ".kicad_sym files"},
        "filename": _NAME,
        "export": EXPORT,
    },
    "required": ["components"],
}

# --------------------------------------------------------------------------- DXF

CREATE_DXF_DESCRIPTION = (
    "Creates a DXF drawing (R12, the most compatible with laser cutters and CNC, or R2000) in the chat's outputs "
    "folder with a PNG and SVG preview. entities ([x, y] points, each with layer?): line {start, end}; polyline "
    "{points, closed?, bulges?}; rectangle {corner, size | to}; circle {center, radius}; arc {center, radius, "
    "start_angle, end_angle} (degrees); text {at, text, height?, rotation?}. Before writing, the closed-outline "
    "check reports open chains, gaps, overlaps and duplicates; require_closed refuses an open outline. DWG cannot "
    "be written."
)

CREATE_DXF_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "entities": {
            "type": "array", "description": "The drawing",
            "items": {"type": "object", "properties": {
                "type": {"type": "string", "enum": ["line", "polyline", "rectangle", "circle", "arc", "text"],
                         "description": "Entity kind"}},
                "required": ["type"]}},
        "layers": {"type": "object", "additionalProperties": {"type": ["object", "integer"]},
                   "description": "{CUT: {color: 1}}; colour 1-255, clamped"},
        "units": {"type": "string", "default": "mm", "description": "mm, cm, m, in, ft, um, unitless"},
        "version": {"type": "string", "enum": ["R12", "R2000"], "default": "R12", "description": "DXF version"},
        "check_layers": {**_STRINGS, "description": "Layers of the outline check (none: all)"},
        "require_closed": {"type": "boolean", "default": False, "description": "Refuse an open outline"},
        "tolerance": {"type": "number", "description": "Join gap (<= 0: automatic)"},
        "filename": {**_NAME, "default": "drawing"},
    },
    "required": ["entities"],
}

# --------------------------------------------------------------------------- Fritzing

EDIT_FRITZING_DESCRIPTION = (
    "Edits a Fritzing sketch (.fzz or .fz) into a NEW file in the chat's outputs folder; everything not edited is "
    "kept byte for byte. Read it first with inspect_file (parts, connector ids). operations, in order: {op: "
    "set_property, part, name, value}; {op: set_title, part, title}; {op: connect | disconnect, from: "
    "R1.connector1, to: LED1.anode, view?, direct?} (wire in breadboard, trace in schematic / pcb; direct: "
    "pin to pin); {op: remove_wire, wire}; {op: add_note, text, view?}. With no operations it only exports. The "
    "netlist diff is shown. Only UTF-8 sketches. Say it was validated by CarlEgid, not opened in Fritzing."
)

EDIT_FRITZING_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "The .fzz or .fz sketch"},
        "operations": {
            "type": "array", "description": "Edits, in order",
            "items": {"type": "object", "properties": {
                "op": {"type": "string", "enum": ["set_property", "set_title", "connect", "disconnect", "remove_wire",
                                                  "add_note"], "description": "The edit"}}}},
        "export": EXPORT,
        "filename": _NAME,
    },
    "required": ["path"],
}

CREATE_FRITZING_DESCRIPTION = (
    "Creates a Fritzing sketch (.fzz) in the chat's outputs folder ONLY from verifiable parts: a template's parts "
    "(from: a part title in it), custom part files (module: their moduleId) or Fritzing's parts library when "
    "installed (module). Unknown module ids are refused, never invented. parts: [{ref: R1, from | module, "
    "properties?: {resistance: 330Ω}}]; connections: [[R1.connector1, LED1.anode]] (connector id or "
    "name). Connections become breadboard wires (ratsnest in the other views). Say it was validated by CarlEgid's "
    "reader, not opened in Fritzing."
)

CREATE_FRITZING_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "parts": {
            "type": "array", "description": "The parts",
            "items": {"type": "object", "properties": {"ref": {"type": "string", "description": "Unique title"}}}},
        "connections": {"type": "array", "description": "Wires", "items": {
            "type": ["array", "object"], "items": {"type": "string"},
            "properties": {"from": {"type": "string", "description": "One end"},
                           "to": {"type": "string", "description": "Other end"}}}},
        "notes": {**_STRINGS, "description": "Breadboard notes"},
        "title": {"type": "string", "description": "Title"},
        "template": {"type": "string", "description": "A .fzz / .fz whose parts may be reused"},
        "part_files": {**_STRINGS, "description": ".fzp / .fzpz files"},
        "filename": _NAME,
        "export": EXPORT,
    },
    "required": ["parts"],
}
