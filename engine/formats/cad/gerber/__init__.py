"""
Gerber (RS-274X, with the X2 attributes when present) and Excellon drill files: the fabrication outputs of a PCB.

Gerber: the format statement (%FS), units (%MO), apertures (%AD: circle, rectangle, obround, polygon, macros by name),
aperture macros (%AM, listed; their flashes drawn at a nominal size), draws (D01, linear and circular with G74/G75),
moves (D02), flashes (D03), regions (G36/G37), polarity (%LP), the file function (%TF.FileFunction) or, without
it, the usual file names (.gtl top copper, .gko outline...). The extents give the layer's size; the profile
(outline) layer gives the board size. RS-274D (no %FS / %AD: apertures in a separate wheel file) is detected and said.

Excellon: header (M48 ... %), METRIC / INCH with LZ / TZ zero suppression, the tools (T1C0.8), hits and slots
(G85, routed G00/G01 between M15/M16), plated / non-plated (KiCad's ;TYPE= comment).

Everything is converted to millimetres. The PNG previews are CarlEgid's plot of the shapes, not a Gerber viewer;
clear-polarity shapes are painted with the background colour.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: detection, drill, photoplot, previews. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.cad.render import BoundingBox, Plot, arc_points, padded

from engine.formats.cad.gerber.detection import (
    DRILL_NUMBER,
    DRILL_SUFFIXES,
    GERBER_SUFFIXES,
    GerberError,
    MAX_COMMANDS,
    MAX_FILE_BYTES,
    NAME_FUNCTIONS,
    SNIFFED_SUFFIXES,
    _head,
    _looks_like_excellon,
    _looks_like_gerber,
    _read,
    detect,
    function_from_name,
    is_gerber_file,
)
from engine.formats.cad.gerber.drill import (
    DrillFile,
    DrillTool,
    describe_drill,
    read_excellon,
)
from engine.formats.cad.gerber.photoplot import (
    Aperture,
    COORD,
    GerberLayer,
    _GerberState,
    _arc,
    _close_contour,
    _sweep,
    _tokens,
    _word,
    describe_gerber,
    read_gerber,
)
from engine.formats.cad.gerber.previews import (
    FUNCTION_COLOURS,
    _mm_box,
    _plot_layer,
    describe_any,
    describe_set,
    layer_colour,
    read_any,
    render_set,
    short_description,
)
