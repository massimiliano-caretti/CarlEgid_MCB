"""
A JSON scene of named parts -> meshes, the writers of the output formats and the printability report.

Scene (sizes in millimetres, rotations in degrees, position = centre of the part's bounding box, Z up):

    {"name": "puppet", "parts": [
        {"name": "body", "shape": "capsule", "radius": 12, "height": 50, "position": [0, 0, 45], "color": "#3366cc"},
        {"name": "head", "shape": "sphere", "radius": 14, "position": [0, 0, 86], "color": "skin"},
        {"name": "arm L", "shape": "cylinder", "radius": 4, "height": 36, "position": [-18, 0, 52],
         "rotation": [0, 25, 0]}, ...]}

Shapes and their values (each also accepts "size": [x, y, z], the bounding box before the rotation):
  box       size [x, y, z] (a number = a cube)
  cylinder  radius (or diameter), height
  cone      radius (bottom), radius_top (0 = a point), height
  sphere    radius (or diameter); different size values give an ellipsoid
  ellipsoid size [x, y, z] (or radii [a, b, c])
  torus     radius (ring, to the centre of the tube), tube (tube radius)
  capsule   radius, height (total length along Z, caps included)
  extrude   points [[x, y], ...] (a simple polygon, no holes), height
  revolve   profile [[radius, z], ...] turned 360 degrees around Z (closed through the axis)
  wall      length (X), height (Z), thickness (Y), openings [{offset, bottom, width, height}, ...]: doors and windows
            as real through-holes (offset from the wall's -X end, bottom from its base; "center" instead of offset
            is accepted); the position is the centre of the full wall
  roof      length (X), width (Y), height (to the ridge), style "gable" (ridge along X) or "hip"
Rotation [rx, ry, rz] is applied X, then Y, then Z (Blender's XYZ Euler), around the part's centre.

Writers: STL (binary, all parts), 3MF (millimetres, one object per part with its colour, grouped as the components of
one build object so slicers keep them together), OBJ + MTL and GLB (metres and Y up, the conventions Blender
imports: named parts, one material per part, object origins at the part centres), and a Blender Python script that
rebuilds the scene with Blender's own primitives (cube, cylinder, cone, UV sphere, torus) and materials, the other
shapes from their mesh data.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: build, placement, writers. Every name of the old module stays importable from here:
# its imports, then its definitions (re-exports).
import json
import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape as _xml_escape

import numpy as np

from engine.formats.mesh3d import primitives as prim, scene_input
from engine.formats.mesh3d.mesh import Model, Part, fmt_number, overhang_share, part_stats
from engine.formats.mesh3d.readers import parse_color

from engine.formats.mesh3d.scene.build import (
    COLOR_NAMES, MAX_DIMENSION_MM, MAX_OPENINGS, MAX_OUTLINE_POINTS, MAX_PARTS, SHAPES, Scene, SceneError,
    ScenePart, _default_color, _number, _radius, _size, _stretch, _vector, _wall, build_scene, build_shape,
    resolve_color, rotation_matrix,
)
from engine.formats.mesh3d.scene.placement import Printability, _boxes_touch, ground_offset, print_offset, printability
from engine.formats.mesh3d.scene.writers import (
    BLENDER_PRIMITIVES, BLENDER_TEMPLATE, MM_TO_M, UNIT_TO_METRES, _hex, _part_centres, blender_script, escape,
    model_glb_bytes, pack_glb, pack_glb_nodes, to_y_up_metres, write_3mf, write_glb, write_obj, write_stl,
)
