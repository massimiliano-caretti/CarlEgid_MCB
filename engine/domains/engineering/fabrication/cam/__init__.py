"""
2.5D CAM from 2D drawings: profiles, pockets, drilling, engraving and laser passes, written through posts.py.

Geometry: the outlines of a DXF (engine/formats/cad/dxf/: lines, arcs, circles, polylines with bulges, splines, ellipses,
blocks) or of an SVG (engine/formats/graphics/svg/ + raster.py: paths, rects, circles, ellipses, polygons, polylines,
transforms), converted to millimetres (DXF $INSUNITS; SVG width / height with units, else 96 px per inch). Open
pieces are chained end to end (the DXF outline check reports gaps). Circles up to the drilling diameter become
drill points when the operation is "drill".

Tool-radius offsets: with shapely installed (engine environment) its buffer() gives exact round-cornered offsets of
any outline, holes and islands included. Without it the built-in offsetter shifts every edge, puts a round arc on
the corners that open and a mitre on those that close, and then CHECKS the result (a simple polygon, the same
orientation, the expected area change); an outline it cannot offset safely is refused with the shapely install
hint instead of producing a wrong path. Pockets with islands need shapely.

Profiles: side auto = outer outlines cut outside, holes inside (nesting found by point-in-polygon), holes first;
passes down to the depth by the stepdown; holding tabs on the last passes of through cuts. Pockets: offsets of the
outline by the stepover until nothing is left, cut from the inside out, level by level. Drilling: pecks with full
retracts. Laser: one or more passes at the given power and speed, the laser switched off on every travel.

check(): the written G-code goes through gcode.analyse() with the machine and stock declared: rapids into the stock,
cuts with the spindle off, depth beyond the stock, travel beyond the machine: problems are reported before the user
runs anything. Nothing here talks to a machine.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: geometry, polygons, toolpaths. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
import math
from dataclasses import dataclass, field
from pathlib import Path

from engine.domains.engineering.fabrication import FabricationError

from engine.domains.engineering.fabrication.cam.geometry import (
    DXF_UNIT_MM, Geometry, MAX_POCKET_LOOPS, MAX_POINTS, Outline, read_dxf, read_geometry, read_svg,
    SVG_UNIT_MM, _chain, _circle_of,
)
from engine.domains.engineering.fabrication.cam.polygons import (
    Point, area, contains, have_shapely, is_simple, offset_builtin, offset_rings, _arc, _distance_to_ring,
    _max_inscribed_estimate, _open, _segments_cross,
)
from engine.domains.engineering.fabrication.cam.toolpaths import (
    Job, segments_of, toolpath, _cut_ring, _levels, _nesting, _tab_intervals,
)
