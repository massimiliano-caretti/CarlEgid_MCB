"""
Readers of 3D files.

Meshes (read into a Model, engine/formats/mesh3d/mesh.py):
  STL   binary (80-byte header + count + 50-byte records, recognised by its exact size) or ascii (solid / facet /
        vertex; several solids = several parts)
  OBJ   v / f (polygons fanned into triangles, negative indices, v/vt/vn), o and g = parts, usemtl + mtllib: the
        diffuse colour (Kd) of the .mtl next to the file (only a plain file name in the same folder)
  PLY   ascii, binary_little_endian, binary_big_endian; vertex x y z (+ red green blue), face vertex_indices lists
  OFF   (also COFF): counts, vertices, polygon faces
  3MF   zip: the model part named by _rels/.rels (or the first *.model), unit attribute, objects with meshes or
        components, basematerials / colorgroup colours, build items and their 3x4 transforms
  glTF  .gltf (JSON + embedded data: URIs or .bin files next to it) and .glb (JSON + BIN chunks): accessors of
        positions and indices, triangle primitives, node hierarchy with matrix / TRS, base colour of the materials
Header-level information (no mesh): G-code (slicer, layer count and height, estimated time, filament, bounding box
of the moves, temperatures), .blend (version, pointer size, endianness, compression, object / mesh / material names
read from the file blocks), STEP (header, schema, units, products, solids), IGES (global section, units, entities),
FBX (binary / ascii, version, creator, models), DAE / COLLADA (authoring tool, unit, up axis, geometries, nodes).

Untrusted input: the readers only parse bytes (no code runs), XML with a DOCTYPE / ENTITY is refused, files and
zip members larger than MAX_FILE_BYTES are refused, and external references (glTF buffers, .mtl) must be plain
names of files in the same folder.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, meshes, threemf, dispatch. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import re
import struct
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

import numpy as np

from engine.formats.mesh3d.mesh import MAX_TRIANGLES, Model, as_part, fmt_number, stats_text

# glTF / GLB: engine/formats/mesh3d/gltf.py (it imports the shared helpers from readers.common)
from engine.formats.mesh3d.gltf import COMPONENT_TYPES, TYPE_SIZES, _accessor, _gltf_buffers, _node_matrix, read_gltf

del MAX_TRIANGLES   # served by __getattr__ from readers.common, where tests patch it

from engine.formats.mesh3d.readers.common import (
    INFO_SUFFIXES,
    MAX_FILE_BYTES,
    MAX_GCODE_LINES,
    MESH_SUFFIXES,
    MeshError,
    THREE_D_SUFFIXES,
    UNIT_NAMES,
    _check_size,
    _check_triangles,
    _local,
    _looks_like_gcode,
    _safe_xml,
    _sibling,
    is_3d_file,
    parse_color,
)
from engine.formats.mesh3d.readers.meshes import (
    PLY_TYPES,
    STL_RECORD,
    _fits,
    _is_int,
    _off_face_rows,
    _ply_binary_lists,
    _ply_element,
    _read_mtl,
    read_obj,
    read_off,
    read_ply,
    read_stl,
)
from engine.formats.mesh3d.readers.threemf import (
    IDENTITY_3X4,
    _apply,
    _transform_3mf,
    read_3mf,
)
from engine.formats.mesh3d.readers.dispatch import (
    READERS,
    describe_3d_file,
    read_model,
    short_description,
)

# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "MAX_GLTF_PARTS": "common",
    "MAX_TRIANGLES": "common",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
