"""
Marks laid over a composed object's material (runs inside Blender; bpy is reached through nodes): the spots, stripes,
dots, belly and rim a name asks for (lib_variants.py writes them in a part's shade). The part's own material stays
underneath; a mark is a plain surface of its colour mixed over it where the mark is.

    surface = marked(tree, surface, marks)      marks: [[kind, rgb, density, axis, cut, dims]]

kinds: "spots" (random, Voronoi cells), "dots" (a regular polka-dot grid), "stripes" (bands across `axis`, a little
wavy on living things), "below" (the lower part up to `cut` of the height: a belly), "above" (from `cut` up: a rim,
a second colour on top). Coordinates are the mesh's own, undeformed (Generated) times its size: a swimming body's
spots stay on its skin, and spots are round on a long body.
"""

from __future__ import annotations

from .. import nodes


def _metric(tree, dims, density: float):
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    mapping = nodes.add(tree, "ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = tuple(float(d) * density for d in dims)
    nodes.link(tree, coords.outputs["Generated"], mapping.inputs["Vector"])
    return mapping.outputs[0]


def _height(tree):
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    split = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, coords.outputs["Generated"], split)
    return split.outputs["Z"]


def _ramp(tree, value, low: float, high: float, flip: bool):
    node = nodes.add(tree, "ShaderNodeMapRange", clamp=True)
    node.inputs["From Min"].default_value = low
    node.inputs["From Max"].default_value = high
    node.inputs["To Min"].default_value = 1.0 if flip else 0.0
    node.inputs["To Max"].default_value = 0.0 if flip else 1.0
    nodes.link(tree, value, node.inputs["Value"])
    return node.outputs["Result"]


def factor(tree, kind: str, density: float, axis: int, cut: float, dims):
    """Where the mark is (1) and is not (0)."""
    if kind == "below":
        return _ramp(tree, _height(tree), cut - 0.06, cut + 0.06, True)
    if kind == "above":
        return _ramp(tree, _height(tree), cut - 0.02, cut + 0.02, False)
    vector = _metric(tree, dims, density)
    if kind in ("spots", "dots"):
        cells = nodes.add(tree, "ShaderNodeTexVoronoi", Randomness=1.0 if kind == "spots" else 0.0)
        nodes.link(tree, vector, cells.inputs["Vector"])
        return nodes.math(tree, "LESS_THAN", cells.outputs["Distance"], 0.36 if kind == "spots" else 0.4)
    split = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, vector, split)
    along = split.outputs[("X", "Y", "Z")[max(0, min(2, int(axis)))]]
    if axis != 2:                                     # living stripes wander a little, like a tabby's
        wobble = nodes.add(tree, "ShaderNodeTexNoise", Scale=1.5, Detail=2.0)
        nodes.link(tree, vector, wobble.inputs["Vector"])
        along = nodes.math(tree, "ADD", along, nodes.math(tree, "MULTIPLY", wobble.outputs["Fac"], 0.5))
    return nodes.math(tree, "LESS_THAN", nodes.math(tree, "FRACT", along), 0.4)


def marked(tree, surface, marks):
    """The surface with every mark mixed over it in its own colour."""
    from .materials import _bsdf

    for mark in marks:
        kind, rgb, density, axis, cut, dims = (list(mark) + [None] * 6)[:6]
        if not dims:
            continue
        plain = _bsdf(tree, tuple(float(c) for c in rgb[:3]) + (1.0,), Roughness=0.4).outputs[0]
        mix = nodes.add(tree, "ShaderNodeMixShader")
        nodes.link(tree, factor(tree, kind, float(density or 1.0), int(axis or 0), float(cut or 0.0), dims),
                   mix.inputs[0])
        nodes.link(tree, surface, mix.inputs[1])
        nodes.link(tree, plain, mix.inputs[2])
        surface = mix.outputs[0]
    return surface
