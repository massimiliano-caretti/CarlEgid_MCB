"""
3D files: reading, statistics, previews and creation (numpy + Pillow only; Blender and slicers only when installed).

  mesh.py        Part / Model (triangle meshes with names, colours, units) and their statistics: bounding box,
                 volume and surface area of closed meshes, watertight / manifold / orientation from edge counts,
                 degenerate faces, overhang share
  readers.py     STL (ascii + binary), OBJ (+MTL colours), PLY (ascii + binary), OFF, 3MF (zip + XML, units,
                 components, build transforms), glTF / GLB (buffers, accessors, node transforms, materials);
                 header-level information of G-code (slicer, layers, time, filament, bounding box of the moves),
                 .blend (version, pointer size, endianness, object names from the file blocks), STEP, IGES, FBX, DAE
  preview.py     orthographic 3/4 view rendered with a numpy z-buffer and flat shading (part colours), PNG
  primitives.py  watertight meshes of box, cylinder, sphere, ellipsoid, cone, torus, capsule, extrude, revolve
  scene.py       a JSON scene of named parts -> meshes; writers STL, 3MF, OBJ+MTL, GLB and a Blender Python
                 script; the printability report
  programs.py    the optional programs (blender, slicers): detection and command lines

The tool layer is engine/tools/media/model3d.py (create_3d_model) and engine/tools/files/inspect.py (inspect_file).
"""

from engine.formats.mesh3d.readers import MESH_SUFFIXES, THREE_D_SUFFIXES, describe_3d_file, is_3d_file, read_model

__all__ = ["MESH_SUFFIXES", "THREE_D_SUFFIXES", "describe_3d_file", "is_3d_file", "read_model"]
