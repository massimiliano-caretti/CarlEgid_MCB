"""
DXF drawings (ASCII, any AutoCAD version from R12 to 2018+): read with the standard library, previewed with Pillow
(PNG) and as SVG text. DWG is detected (with its AutoCAD version) but not read: see DWG_NOT_SUPPORTED.

Reading: the file is a list of (group code, value) pairs. HEADER gives the version ($ACADVER), the units ($INSUNITS,
$MEASUREMENT) and the stored extents; TABLES the layers (colour, off, frozen, locked); BLOCKS the block definitions;
ENTITIES the drawing: LINE, LWPOLYLINE and POLYLINE (with bulge arcs), CIRCLE, ARC, ELLIPSE, SPLINE (evaluated from
knots, control points and weights), TEXT / MTEXT, POINT, SOLID / TRACE / 3DFACE, INSERT (block references with scale,
rotation and arrays, nested up to MAX_INSERT_DEPTH levels), HATCH and DIMENSION (counted; a dimension's own block is
drawn when present). Entities in an object coordinate system with a negative Z extrusion (mirrored 2D) are mirrored
back. The extents are computed from the geometry (model space; paper-space entities are counted separately).

The outline check (laser cutting, CNC milling): the open pieces (lines, arcs, open polylines, open splines) are
chained end to end within a tolerance relative to the drawing size; it reports the closed contours, the open chains
with their loose ends and the smallest gap, branch points where more than two pieces meet, duplicated pieces (cut
twice) and zero-length pieces.

Binary DXF is detected and refused with a message (save it as ASCII DXF). Everything is bounded: file size, number of
pairs, entities drawn, block nesting and array copies; nothing in the file is executed.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: detect, read, shapes, check, render. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.cad.render import BoundingBox, Plot, arc_points, padded

from engine.formats.cad.dxf.detect import (
    ACAD_VERSIONS,
    ACI,
    BINARY_SENTINEL,
    CONTOUR_TYPES,
    DWG_NOT_SUPPORTED,
    DWG_VERSIONS,
    DxfError,
    INSUNITS,
    MAX_COPIES,
    MAX_FILE_BYTES,
    MAX_INSERT_DEPTH,
    MAX_PAIRS,
    MAX_SHAPES,
    UNIT_NAMES,
    UNIT_TO_MM,
    _head,
    describe_dwg,
    detect,
    dwg_version,
    is_dxf_file,
)
from engine.formats.cad.dxf.read import (
    Block,
    Drawing,
    Entity,
    Layer,
    _blocks,
    _decode,
    _finite,
    _group_entities,
    _header,
    _tables,
    parse_drawing,
    read_drawing,
    read_pairs,
)
from engine.formats.cad.dxf.shapes import (
    MTEXT_CODES,
    Shape,
    Transform,
    _de_boor,
    _ellipse_points,
    _mirror_ocs,
    _poly_points,
    _spline_points,
    _unicode_escape,
    bulge_points,
    clean_text,
    entity_shapes,
    extents,
    shapes_of,
)
from engine.formats.cad.dxf.check import (
    OutlineReport,
    _rounded,
    describe_drawing,
    outline_check,
    short_description,
)
from engine.formats.cad.dxf.render import (
    XML_FORBIDDEN,
    _colour,
    _visible,
    _xml,
    render_png,
    render_svg,
)
