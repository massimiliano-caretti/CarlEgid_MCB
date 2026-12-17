"""
A fish's materials (runs inside Blender; bpy reached through nodes), out of materials.py, which dispatches to them:
scales (rows of small outlined scales, a darker back, a pale golden belly, a pearly sheen, light under the skin) and
fin (a translucent membrane with fine rays, the body's colour at the root fading to a pale, clear edge).
"""

from __future__ import annotations

import math

from .. import nodes
from .lib_fish import scale_palette
from .materials import _bsdf, _bump, _object_coords


def scales(mat, tree, rgba, shade, engine):
    """Fish scales: rows of small scales (outlined), a darker back and a pale, golden belly, a pearly sheen and light
    scattering under the skin (a goldfish glows orange where the light comes through)."""
    # the named colour deepened (a live fish's albedo is darker than a paint chip's), a goldfish's turned to its orange
    # with a gold belly (lib_fish.scale_palette: measured on a Cycles still, the body reads orange, not salmon)
    base, belly_rgb, back_rgb = scale_palette(rgba, str(shade.get("tone") or ""))
    rgba = base + (1.0,)
    coords = _object_coords(tree)
    stretch = nodes.add(tree, "ShaderNodeMapping")
    stretch.inputs["Scale"].default_value = (520.0, 760.0, 760.0)
    nodes.link(tree, coords, stretch.inputs["Vector"])
    cells = nodes.add(tree, "ShaderNodeTexVoronoi", feature="DISTANCE_TO_EDGE")
    nodes.link(tree, stretch.outputs[0], cells.inputs["Vector"])
    outline = nodes.math(tree, "SUBTRACT", 1.0, nodes.math(tree, "DIVIDE", cells.outputs["Distance"], 0.12),
                         clamp=True)
    height = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, nodes.add(tree, "ShaderNodeTexCoord").outputs["Generated"], height)
    belly = nodes.math(tree, "SUBTRACT", 1.0, nodes.math(tree, "DIVIDE", height.outputs["Z"], 0.42), clamp=True)
    back = nodes.math(tree, "SUBTRACT", nodes.math(tree, "MULTIPLY", height.outputs["Z"], 1.8), 1.0, clamp=True)
    dark = back_rgb + (1.0,)
    color = nodes.mix_color(tree, nodes.math(tree, "MULTIPLY", belly, 0.6), rgba, belly_rgb + (1.0,))
    color = nodes.mix_color(tree, back, color, dark)
    color = nodes.mix_color(tree, nodes.math(tree, "MULTIPLY", outline, 0.35), color,
                            tuple(c * 0.5 for c in rgba[:3]) + (1.0,))
    glint = nodes.math(tree, "MULTIPLY", nodes.math(tree, "GREATER_THAN", cells.outputs["Distance"], 0.3), 0.35)
    # a thin, clear coat and a faint sheen: heavier ones (and a thin film) wash the orange out to peach in Cycles
    bsdf = _bsdf(tree, color, Roughness=0.32, Metallic=glint, Specular_IOR_Level=0.35, Coat_Weight=0.25,
                 Coat_Roughness=0.15,
                 Sheen_Weight=0.05, Sheen_Roughness=0.3, Subsurface_Weight=0.15, Subsurface_Scale=0.003,
                 Subsurface_Radius=(1.0, 0.35, 0.1), Normal=_bump(tree, outline, 0.45, 0.0004))
    if shade.get("thin"):
        bsdf.inputs["Transmission Weight"].default_value = 0.35
    return bsdf.outputs[0]


def fin(mat, tree, rgba, shade, engine):
    """A fin: translucent membrane, the body's colour at its root fading to a pale, clear edge, with fine rays."""
    if shade.get("tone"):                          # a goldfish's fins: its orange, a little lighter (lib_fish)
        rgba = tuple(min(1.0, c * 1.12) for c in scale_palette(rgba, str(shade["tone"]))[0]) + (1.0,)
    edge = nodes.add(tree, "ShaderNodeAttribute", attribute_name="fin_u", attribute_type="GEOMETRY")
    across = nodes.add(tree, "ShaderNodeAttribute", attribute_name="fin_v", attribute_type="GEOMETRY")
    u = edge.outputs["Fac"]
    rays = nodes.math(tree, "ABSOLUTE", nodes.math(tree, "SINE", nodes.math(tree, "MULTIPLY", across.outputs["Fac"],
                                                                        math.pi * 14.0)))
    ray_line = nodes.math(tree, "MULTIPLY", nodes.math(tree, "POWER", rays, 6.0),
                          nodes.math(tree, "SUBTRACT", 1.0, u, clamp=True))
    pale = tuple(min(1.0, c * 0.75 + 0.25 * w) for c, w in zip(rgba[:3], (1.0, 0.8, 0.55))) + (1.0,)
    color = nodes.mix_color(tree, nodes.math(tree, "POWER", u, 1.6), rgba, pale)
    color = nodes.mix_color(tree, nodes.math(tree, "MULTIPLY", ray_line, 0.45), color,
                            tuple(c * 0.6 for c in rgba[:3]) + (1.0,))
    surface = _bsdf(tree, color, Roughness=0.35, Coat_Weight=0.3, Subsurface_Weight=0.2,
                    Subsurface_Radius=(1.0, 0.5, 0.25), Subsurface_Scale=0.002)
    through = nodes.add(tree, "ShaderNodeBsdfTranslucent")
    nodes.link(tree, color, through.inputs["Color"])
    membrane = nodes.add(tree, "ShaderNodeMixShader")
    membrane.inputs[0].default_value = 0.45
    nodes.link(tree, surface.outputs[0], membrane.inputs[1])
    nodes.link(tree, through.outputs[0], membrane.inputs[2])
    # opacity: nearly solid at the root, clear towards the free edge (the soft, silky edge of a goldfish's tail)
    fade = nodes.math(tree, "MULTIPLY", nodes.math(tree, "POWER", u, 2.5), 0.6)
    opacity = nodes.math(tree, "SUBTRACT", 0.96, fade, clamp=True)
    clear = nodes.add(tree, "ShaderNodeBsdfTransparent")
    mix = nodes.add(tree, "ShaderNodeMixShader")
    nodes.link(tree, opacity, mix.inputs[0])
    nodes.link(tree, clear.outputs[0], mix.inputs[1])
    nodes.link(tree, membrane.outputs[0], mix.inputs[2])
    mat.use_backface_culling = False
    if engine != "cycles":
        mat.surface_render_method = "DITHERED"
    return mix.outputs[0]
