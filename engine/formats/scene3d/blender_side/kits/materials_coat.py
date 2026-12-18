"""
A procedural animal's coat (runs inside Blender; bpy reached through nodes), out of materials.py, which dispatches the
"coat" kind here. The body builder (quadruped_body.py) gives every coat part per-vertex masks and the vertex's rest
place, so the coat stays on the skin while the armature bends it:

    under      the pale underside (belly, chest, inside of the legs, the lower jaw)       0..1
    points     dark socks, ear backs (a fox's black legs)                                   0..1
    tip        the tail's tip                                                               0..1
    plain      no pattern (the muzzle, the jaw)                                             0..1
    coat_co    the vertex's place at rest (metres, the animal's own frame): the pattern's coordinates

shade: {"under": rgb, "pattern": "solid" | "tabby" | "stripes" | "spots" | "rosettes" | "patches", "mark": rgb,
"dims": [length, depth, height], "points": rgb, "tip": rgb, "wool": bool, "plan": body plan}.
"""

from __future__ import annotations

from .. import nodes
from .materials import _bsdf, _bump, _noise


def _attribute(tree, name: str, vector: bool = False):
    node = nodes.add(tree, "ShaderNodeAttribute", attribute_name=name, attribute_type="GEOMETRY")
    return node.outputs["Vector" if vector else "Fac"]


def _rgba(rgb) -> tuple:
    return tuple(float(c) for c in tuple(rgb)[:3]) + (1.0,)


def _pattern(tree, kind: str, co, height: float):
    """The mark's mask (0..1) of a pattern, in coordinates of the animal's height (the same size on a cat and a
    tiger relative to the body)."""
    scaled = nodes.add(tree, "ShaderNodeMapping")
    s = 1.0 / max(1e-3, height)
    scaled.inputs["Scale"].default_value = (s, s, s)
    nodes.link(tree, co, scaled.inputs["Vector"])
    vector = scaled.outputs[0]
    if kind in ("tabby", "stripes"):
        # bands across the body (along its length), wavy and broken by noise, narrow for a tiger's
        bands = nodes.add(tree, "ShaderNodeTexWave", wave_type="BANDS", bands_direction="X",
                          Scale=4.2 if kind == "tabby" else 3.4, Distortion=6.0 if kind == "tabby" else 9.0,
                          Detail=2.0)
        nodes.link(tree, vector, bands.inputs["Vector"])
        edge = 0.62 if kind == "tabby" else 0.70
        return nodes.math(tree, "GREATER_THAN", bands.outputs["Fac"], edge)
    cells = nodes.add(tree, "ShaderNodeTexVoronoi", Scale=9.0 if kind != "patches" else 4.0, Randomness=0.9)
    jitter = _noise(tree, vector, 14.0, 2.0)
    wobble = nodes.mix_color(tree, 0.12, vector, jitter.outputs["Color"])
    nodes.link(tree, wobble, cells.inputs["Vector"])
    if kind == "spots":
        return nodes.math(tree, "LESS_THAN", cells.outputs["Distance"], 0.30)
    if kind == "rosettes":                       # a broken ring round a centre a little darker than the coat
        ring = nodes.math(tree, "MULTIPLY", nodes.math(tree, "GREATER_THAN", cells.outputs["Distance"], 0.20),
                          nodes.math(tree, "LESS_THAN", cells.outputs["Distance"], 0.34))
        gaps = nodes.math(tree, "GREATER_THAN", jitter.outputs["Fac"], 0.42)
        return nodes.math(tree, "MULTIPLY", ring, gaps)
    # patches (a giraffe's): big cells with pale lines between them
    edges = nodes.add(tree, "ShaderNodeTexVoronoi", feature="DISTANCE_TO_EDGE", Scale=4.0, Randomness=0.9)
    nodes.link(tree, wobble, edges.inputs["Vector"])
    return nodes.math(tree, "GREATER_THAN", edges.outputs["Distance"], 0.06)


def coat(mat, tree, rgba, shade, engine):
    """Fur (or wool) of the base colour, a paler underside, the pattern's marks, dark points and a tail tip."""
    under = _attribute(tree, "under")
    points = _attribute(tree, "points")
    tip = _attribute(tree, "tip")
    plain = _attribute(tree, "plain")
    co = _attribute(tree, "coat_co", vector=True)
    dims = shade.get("dims") or [1.0, 1.0, 1.0]
    height = float(dims[2]) if len(dims) > 2 else 1.0
    # the base colour varied in soft patches and along the hairs
    patches = _noise(tree, co, 3.0 / max(1e-3, height), 3.0)
    dark = tuple(c * 0.82 for c in rgba[:3]) + (1.0,)
    light = tuple(min(1.0, c * 1.15) for c in rgba[:3]) + (1.0,)
    color = nodes.mix_color(tree, patches.outputs["Fac"], dark, light)
    pattern = str(shade.get("pattern") or "solid")
    if pattern != "solid":
        mask = _pattern(tree, pattern, co, height)
        clear = nodes.math(tree, "ADD", nodes.math(tree, "MULTIPLY", under, 1.4), plain)
        mask = nodes.math(tree, "MULTIPLY", mask, nodes.math(tree, "SUBTRACT", 1.0, clear, clamp=True))
        color = nodes.mix_color(tree, mask, color, _rgba(shade.get("mark") or (0.02, 0.02, 0.02)))
    if shade.get("under"):
        color = nodes.mix_color(tree, under, color, _rgba(shade["under"]))
    if shade.get("points"):
        color = nodes.mix_color(tree, points, color, _rgba(shade["points"]))
    if shade.get("tip"):
        color = nodes.mix_color(tree, tip, color, _rgba(shade["tip"]))
    if shade.get("wool"):                       # curly wool: coarse lumps, no sheen
        lumps = _noise(tree, co, 60.0 / max(1e-3, height), 6.0, 0.7)
        return _bsdf(tree, color, Roughness=0.95, Sheen_Weight=0.3, Sheen_Roughness=0.6,
                     Normal=_bump(tree, lumps.outputs["Fac"], 0.6, 0.01 * height)).outputs[0]
    strands = _noise(tree, co, 900.0 / max(1e-3, height) ** 0.5, 2.0)
    return _bsdf(tree, color, Roughness=0.7, Sheen_Weight=0.7, Sheen_Roughness=0.4,
                 Normal=_bump(tree, strands.outputs["Fac"], 0.2, 0.002)).outputs[0]
