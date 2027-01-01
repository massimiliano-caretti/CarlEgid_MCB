"""
Description and input schema of create_3d_model (engine/tools/media/model3d.py). The scene follows
engine/formats/mesh3d/scene.py build_scene: an object with parts, a bare list of parts, one part, or the JSON text of
any of them; aliases (type for shape, location for position, colour, diameter, radii...) and extra keys are accepted,
so the part objects never set additionalProperties false.
"""

from __future__ import annotations

FORMATS = ("stl", "3mf", "obj", "glb", "blender", "gcode")
DEFAULT_FORMATS = ("stl", "3mf", "obj", "glb", "blender")
FORMAT_ALIASES = ("py", "blend", "blender_script")          # = blender
SHAPES = ("box", "cylinder", "cone", "sphere", "ellipsoid", "torus", "capsule", "extrude", "revolve", "wall", "roof")

VECTOR = {"type": ["array", "number"], "items": {"type": "number"}}

# Declared tersely (the schema travels in every request offering the tool): the per-shape size keys are listed in
# the shape description; build_shape also reads diameter, radius_top, tube, radii, points, profile, length, width,
# thickness, style and the aliases
PART = {
    "type": "object",
    "properties": {
        "shape": {"type": "string", "enum": [*SHAPES, "cube", "cuboid"], "default": "box",
                  "description": "box size; cylinder radius height; cone radius radius_top height; sphere radius; "
                                 "ellipsoid size; torus radius tube; capsule radius height; extrude points height; "
                                 "revolve profile [[r, z]]; wall length height thickness openings [{offset, bottom, "
                                 "width, height}]; roof size style gable|hip. Also: name, color"},
        "size": {**VECTOR, "description": "[x, y, z]"},
        "position": {**VECTOR, "description": "Centre", "default": [0, 0, 0]},
        "rotation": {**VECTOR, "description": "Degrees", "default": [0, 0, 0]},
    },
}

SCENE = {
    "type": ["object", "array", "string"],
    "description": "{name, parts}, a part list or its text",
    "items": {"type": "object", "properties": {"shape": {"type": "string", "description": "As in parts"}}},
    "properties": {
        "parts": {"type": "array", "minItems": 1, "maxItems": 200, "items": PART, "description": "1-200"},
    },
}

DESCRIPTION = (
    "Creates a 3D model from primitive parts (Z up, mm, degrees) as new files in the outputs folder: STL, 3MF (on "
    "the bed, printability report), OBJ+MTL, GLB, Blender script, .blend with Blender, G-code with a slicer, PNG "
    "preview. Walls run along X (openings: holes); rotation [0,0,90] turns one along Y. House "
    "(100x80 mm): floor box [100,80,3] at z 1.5; walls 60 high, 3 thick at z 33, front/back length 100 at y "
    "-38.5/38.5, left/right length 74 rotated 90 at x -48.5/48.5; door {offset 42, bottom 0, width 16, height 35}; "
    "gable roof [106,86,30] at z 78, a chimney on it. Say: blocky simple solids, not sculpted."
)

INPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "scene": SCENE,
        "filename": {"type": "string", "description": "Output name"},
        # run() maps the aliases (py, blend, blender_script = blender) and refuses an unknown format naming the valid
        # ones: the enum stays out of the schema the prompt carries
        "formats": {"type": ["array", "string"], "items": {"type": "string"},
                    "description": "stl 3mf obj glb blender gcode", "default": list(DEFAULT_FORMATS)},
    },
    "required": ["scene"],
}
