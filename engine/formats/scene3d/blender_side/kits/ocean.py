"""
Ocean: Blender's Ocean modifier (FFT waves, animated over time, foam where the waves fold) on a grid that is dense
near the shore and the camera's working area and coarse out to the horizon. A small geometry-nodes step after the
modifier fades the waves out far away (flat sea at the horizon, no visible edge, no tiling) and calms them in the
shallows; the material tints the shallows from the sea floor's slope, draws the swash foam band that comes and goes
at the shoreline, and blends into the shared haze.

params: {"waves": 0..1 (calm -> rough), "direction_deg": 90 (waves travelling towards +Y, the shore), "speed": 1.0}
result: {"objects": ["Sea"], "wave_height_m": peak height, "vertices": n}
"""

from __future__ import annotations

import math as _math

KIT = "ocean"
ORDER = 12

SPACING = {"preview": 2.4, "standard": 1.1, "high": 0.75}
RESOLUTION = {"preview": 7, "standard": 10, "high": 13}


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _grid(ctx, fine: float):
    from .beach import _axis

    xs = _axis(fine, [(-140.0, 140.0, 1.0), (-420.0, -140.0, 3.0), (140.0, 420.0, 3.0)],
               [-20000.0, -6000.0, -2000.0, -900.0, 900.0, 2000.0, 6000.0, 20000.0])
    ys = _axis(fine, [(-12.0, 6.0, 0.45), (-45.0, -12.0, 0.9), (-150.0, -45.0, 2.0), (-420.0, -150.0, 5.0)],
               [-900.0, -2000.0, -6000.0, -20000.0])
    return xs, ys


def _fade(x, y):
    """How much of the waves each vertex keeps (numpy): calm in the shallows, flat far away."""
    import numpy as np

    shore = 0.4 + 0.6 * np.clip(-y / 30.0, 0.0, 1.0)
    far = 1.0 - np.clip((np.hypot(x * 0.8, y) - 220.0) / 200.0, 0.0, 1.0)
    return (shore * far * far).astype(np.float32)


def _fade_nodes(obj):
    """Geometry nodes after the Ocean modifier: position = rest + (position - rest) * fade."""
    import bpy

    from .. import nodes

    group = bpy.data.node_groups.new("Scene3D Sea Fade", "GeometryNodeTree")
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    inside, outside = group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")
    position = group.nodes.new("GeometryNodeInputPosition")
    rest = nodes.add(group, "GeometryNodeInputNamedAttribute", data_type="FLOAT_VECTOR")
    rest.inputs["Name"].default_value = "rest"
    fade = nodes.add(group, "GeometryNodeInputNamedAttribute", data_type="FLOAT")
    fade.inputs["Name"].default_value = "fade"
    offset = nodes.add(group, "ShaderNodeVectorMath", operation="SUBTRACT")
    nodes.link(group, position.outputs[0], offset.inputs[0])
    nodes.link(group, rest.outputs["Attribute"], offset.inputs[1])
    scaled = nodes.add(group, "ShaderNodeVectorMath", operation="SCALE")
    nodes.link(group, offset.outputs[0], scaled.inputs[0])
    nodes.link(group, fade.outputs["Attribute"], scaled.inputs["Scale"])
    total = nodes.add(group, "ShaderNodeVectorMath", operation="ADD")
    nodes.link(group, rest.outputs["Attribute"], total.inputs[0])
    nodes.link(group, scaled.outputs[0], total.inputs[1])
    setter = group.nodes.new("GeometryNodeSetPosition")
    nodes.link(group, inside.outputs[0], setter.inputs["Geometry"])
    nodes.link(group, total.outputs[0], setter.inputs["Position"])
    nodes.link(group, setter.outputs[0], outside.inputs[0])
    modifier = obj.modifiers.new("Fade", "NODES")
    modifier.node_group = group


def _water_material(ctx, waves: float, slope: float):
    from .. import nodes

    mat, tree = nodes.material("Sea")
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"
    time_node = nodes.add(tree, "ShaderNodeValue")
    time_node.name = "Time"
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    sep = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, coords.outputs["Object"], sep)
    off_shore = nodes.math(tree, "MULTIPLY", sep.outputs["Y"], -1.0)                  # metres out to sea
    depth = nodes.math(tree, "MAXIMUM", nodes.math(tree, "MULTIPLY", off_shore, slope), 0.0)
    shallow = nodes.math(tree, "DIVIDE", depth, 1.4, clamp=True)
    water = nodes.mix_color(tree, shallow, (0.05, 0.26, 0.25, 1.0), (0.004, 0.030, 0.055, 1.0))
    # Swash foam: a lacy band at the shoreline that comes and goes (time), wider for a rough sea
    lace = nodes.add(tree, "ShaderNodeTexNoise", noise_dimensions="4D", Scale=0.55, Detail=8.0, Roughness=0.62)
    nodes.link(tree, coords.outputs["Object"], lace)
    nodes.link(tree, nodes.math(tree, "MULTIPLY", time_node.outputs[0], 0.35), lace.inputs["W"])
    surge = nodes.math(tree, "SINE", nodes.math(tree, "ADD", nodes.math(tree, "MULTIPLY", time_node.outputs[0], 0.9),
                                                 nodes.math(tree, "MULTIPLY", sep.outputs["X"], 0.035)))
    width = nodes.math(tree, "MULTIPLY", nodes.math(tree, "ADD", 0.78, nodes.math(tree, "MULTIPLY", surge, 0.22)),
                       0.7 + 3.0 * waves)
    band = nodes.math(tree, "SUBTRACT", 1.0, nodes.math(tree, "DIVIDE", off_shore, width), clamp=True)
    lace_mask = nodes.math(tree, "DIVIDE", nodes.math(tree, "SUBTRACT", nodes.math(
        tree, "ADD", lace.outputs["Fac"], nodes.math(tree, "MULTIPLY", band, 0.25)), 0.66), 0.08, clamp=True)
    shore_foam = nodes.math(tree, "MULTIPLY", nodes.math(tree, "POWER", band, 0.5), lace_mask)
    # Crest foam: only where the Ocean modifier's foam attribute is high (the waves that fold), broken up by the lace
    # noise into streaks; a soft threshold that drops with rougher seas (a uniform white sheet read as ice: measured)
    crest = nodes.add(tree, "ShaderNodeAttribute", attribute_name="foam")
    crest_on = nodes.math(tree, "DIVIDE", nodes.math(tree, "SUBTRACT", crest.outputs["Fac"], 0.55 - 0.25 * waves),
                          0.25, clamp=True)
    streaks = nodes.math(tree, "DIVIDE", nodes.math(tree, "SUBTRACT", lace.outputs["Fac"], 0.5), 0.12, clamp=True)
    crest_foam = nodes.math(tree, "MULTIPLY", nodes.math(tree, "MULTIPLY", crest_on, streaks), 0.4 + 0.6 * waves)
    foam = nodes.math(tree, "MAXIMUM", shore_foam, crest_foam)
    color = nodes.mix_color(tree, foam, water, (0.86, 0.88, 0.88, 1.0))
    ripples = nodes.add(tree, "ShaderNodeTexNoise", noise_dimensions="4D", Scale=2.2, Detail=4.0)
    nodes.link(tree, coords.outputs["Object"], ripples)
    nodes.link(tree, nodes.math(tree, "MULTIPLY", time_node.outputs[0], 0.8), ripples.inputs["W"])
    bump = nodes.add(tree, "ShaderNodeBump", Strength=0.35 + 0.2 * waves, Distance=0.08)
    nodes.link(tree, ripples.outputs["Fac"], bump.inputs["Height"])
    # Specular Tint: the reflection of the pale horizon sky takes the sea's own colour, so open water reads blue-green
    # at grazing angles instead of white (art-directed; the sun's glint stays bright)
    bsdf = nodes.add(tree, "ShaderNodeBsdfPrincipled", IOR=1.333)
    bsdf.inputs["Specular Tint"].default_value = (0.42, 0.66, 0.78, 1.0)
    nodes.link(tree, color, bsdf.inputs["Base Color"])
    nodes.link(tree, nodes.math(tree, "ADD", 0.07, nodes.math(tree, "MULTIPLY", foam, 0.6)), bsdf.inputs["Roughness"])
    nodes.link(tree, bump.outputs["Normal"], bsdf.inputs["Normal"])
    # The water's edge thins out over the wet sand instead of ending in a hard line
    alpha = nodes.math(tree, "DIVIDE", nodes.math(tree, "ADD", off_shore, 0.6), 1.8, clamp=True)
    clear = nodes.add(tree, "ShaderNodeBsdfTransparent")
    mix = nodes.add(tree, "ShaderNodeMixShader")
    nodes.link(tree, nodes.math(tree, "MAXIMUM", alpha, foam), mix.inputs[0])
    nodes.link(tree, clear.outputs[0], mix.inputs[1])
    nodes.link(tree, bsdf.outputs[0], mix.inputs[2])
    nodes.link(tree, nodes.hazed(tree, mix.outputs[0]), nodes.output(tree).inputs["Surface"])
    first, last = ctx.frame_start, ctx.frame_end
    nodes.animate(tree, 'nodes["Time"].outputs[0].default_value', 0, [first, last],
                  [0.0, (last - first) / float(ctx.fps)], interpolation="LINEAR")
    return mat


def build(ctx, params: dict) -> dict:
    import numpy as np

    from .. import nodes

    waves = max(0.0, min(1.0, float(params.get("waves", 0.4))))
    direction = _math.radians(float(params.get("direction_deg", 90.0)))
    speed = max(0.2, min(3.0, float(params.get("speed", 1.0))))
    slope = float((ctx.results.get("beach") or {}).get("shore_slope", 0.045))
    xs, ys = _grid(ctx, SPACING.get(ctx.quality, 1.1))
    group = nodes.collection("Ocean")
    sea = nodes.grid_object("Sea", xs, ys, lambda x, y: np.zeros_like(x), group)
    mesh = sea.data
    count = len(mesh.vertices)
    coords = np.empty(count * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", coords)
    coords = coords.reshape(-1, 3)
    rest = mesh.attributes.new("rest", "FLOAT_VECTOR", "POINT")
    rest.data.foreach_set("vector", coords.ravel())
    fade = mesh.attributes.new("fade", "FLOAT", "POINT")
    fade.data.foreach_set("value", _fade(coords[:, 0], coords[:, 1]))
    ocean = sea.modifiers.new("Ocean", "OCEAN")
    ocean.geometry_mode = "DISPLACE"
    ocean.resolution = RESOLUTION.get(ctx.quality, 10)
    ocean.viewport_resolution = min(ocean.resolution, 6)
    ocean.spatial_size = int(round(_lerp(40, 90, waves)))
    ocean.wind_velocity = _lerp(4.5, 20.0, waves)
    ocean.wave_scale = _lerp(0.45, 1.8, waves)
    ocean.choppiness = _lerp(0.6, 1.5, waves)
    ocean.wave_alignment = 0.55
    ocean.wave_direction = direction
    ocean.damping = 0.6
    ocean.wave_scale_min = 0.02
    ocean.random_seed = ctx.rng("ocean").randrange(1, 10_000)
    ocean.use_normals = False
    ocean.use_foam = True
    ocean.foam_layer_name = "foam"
    ocean.foam_coverage = _lerp(0.0, 0.5, waves)
    seconds = (ctx.frame_end - ctx.frame_start) / float(ctx.fps)
    start_time = ctx.rng("ocean-time").uniform(0.0, 40.0)
    nodes.animate(sea, 'modifiers["Ocean"].time', 0, [ctx.frame_start, ctx.frame_end],
                  [start_time, start_time + seconds * speed], interpolation="LINEAR")
    _fade_nodes(sea)
    sea.data.materials.append(_water_material(ctx, waves, slope))
    nodes.tag_ground(sea)
    peak = round(0.35 + 2.4 * waves * waves + 0.4 * waves, 2)
    ctx.progress(f"ocean: {count} vertices, waves {waves:.2f}")
    return {"objects": [sea.name], "wave_height_m": peak, "vertices": count}
