"""
draw.io / diagrams.net files: reading and writing.

Reading: .drawio / .dio / .xml (an <mxfile> of one or more <diagram> pages, or a bare <mxGraphModel>), each page
either plain XML or compressed (base64 of raw deflate of the URL-encoded XML, what draw.io writes by default), and
the editable images draw.io exports: .drawio.svg (the mxfile in the root's `content` attribute) and .drawio.png (in a
tEXt / zTXt / iTXt chunk named mxfile). Cells: vertices (shape from the style: rectangle, rounded, ellipse, rhombus,
cylinder, hexagon, parallelogram, process, note, text, UML actor...), edges (source / target, arrow ends from
startArrow / endArrow and their fill, dashed, waypoints, label and the edge-label children at either end), groups
and containers (a vertex holding other vertices, swimlanes), UML classes drawn as a swimlane with stacked rows (the
rows are the members), <object> / <UserObject> wrappers (their label attribute), layers. Positions are absolute
(a child's geometry is relative to its container). A page made of UML lifelines is read as a sequence diagram
(messages in vertical order, umlFrame boxes as fragments, notes).

Writing: an uncompressed mxfile (readable by diff and by draw.io) laid out by CarlEgid (layout.py): containers for
the groups, swimlane classes with one row per member, edges with waypoints and labels; sequence diagrams as
lifelines with messages at their heights, frames and notes.

Untrusted input: DOCTYPE / ENTITY refused (engine/formats/common/safety.py), every inflated page bounded by
MAX_SOURCE_BYTES, PNG chunks walked with bounds.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: containers, reading, writing. Every name of the old module stays importable from here:
# its imports, then its definitions (re-exports).
import base64
import bisect
import html
import re
import struct
import urllib.parse
import zlib
from xml.etree import ElementTree

from engine.formats.diagrams.drawio_numbers import _coordinate, _float, _geometry
from engine.formats.diagrams.model import (MAX_SOURCE_BYTES, Cluster, DiagramError, Edge, Fragment, Graph, Message, Note,
                                   clip)

from engine.formats.diagrams.drawio.containers import (
    MAX_PNG_CHUNKS, PNG_SIGNATURE, _inflate, _xml, compress_page, decompress_page, is_embedded, looks_like_drawio,
    png_mxfile, svg_mxfile,
)
from engine.formats.diagrams.drawio.reading import (
    ARROWS_IN, ER_ENDS, MAX_CELLS, MAX_INFLATED_BYTES, MAX_PAGES, VERTEX_SHAPES, _cells, _end, _page,
    _sequence_page, _shape, parse, plain_label, read_bytes, style_of,
)
from engine.formats.diagrams.drawio.writing import (
    ER_OUT, HEADS_OUT, SHAPE_STYLES, XML_FORBIDDEN, _attr, _edge_style, _html_value, _num, _write_graph,
    _write_sequence, write,
)
