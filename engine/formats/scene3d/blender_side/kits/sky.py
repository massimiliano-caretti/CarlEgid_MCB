"""
Sky: Blender's physical sky (multiple scattering, works in EEVEE and Cycles) for the time of day, a Sun light that
matches it (direction, warmth, softness) and clouds drawn IN the world shader: the view ray is projected on a cloud
layer high above (perspective towards the horizon for free), two noise octaves shape them, they drift with time and
are lit warm or grey by the sun. Measured the cheapest believable option for EEVEE: no volume, no geometry, nothing
for the camera to clip; the world probe that lights the scene sees the same clouds. The shared haze takes the
horizon's colour, so far sand and sea melt into this sky.

params: {"time_of_day": "morning|noon|afternoon|sunset|night", "clouds": 0..1, "sun": true,
         "azimuth_deg": the sun's direction instead of the time of day's (a room's window),
         "interior": true (seen through windows: no haze), "hdri": an installed sky (assets.py pick),
         "visibility_m": the haze's visibility (a landscape's mountain air: kilometres more than the default)}
result: {"objects": ["Sun"], "sun_direction": [x, y, z], "sun_elevation_deg": e}

Night: a dark blue sky with faint stars and a cool moon (a weak Sun light high up). An installed HDRI (Poly Haven)
replaces the physical sky and the clouds: the world is the photo, and EEVEE takes its sun from it.
"""

from __future__ import annotations

import math as _math

KIT = "sky"
ORDER = 15

# time of day -> sun elevation (deg), azimuth (deg; 0 = +Y the land, 180 = -Y the sea), light strength, light colour,
# haze colour, sky air / aerosol density, sky gain (the physical sky's radiance into the Sun light's scale: its
# horizon measured at 6-19 units, a white surface in the sun of strength 4 at ~1, so the sky is scaled to ~0.6-1)
TIMES = {
    "morning": (17.0, 235.0, 3.4, (1.0, 0.86, 0.72), (0.74, 0.72, 0.74), 1.0, 1.1, 0.085),
    "noon": (62.0, 200.0, 4.6, (1.0, 0.97, 0.93), (0.52, 0.68, 0.90), 1.0, 0.6, 0.075),
    "afternoon": (34.0, 130.0, 4.2, (1.0, 0.93, 0.84), (0.60, 0.70, 0.86), 1.0, 0.7, 0.075),
    "sunset": (3.5, 160.0, 2.6, (1.0, 0.58, 0.32), (0.95, 0.62, 0.42), 1.2, 2.4, 0.11),
}
TIMES["night"] = (38.0, 210.0, 0.35, (0.55, 0.65, 1.0), (0.03, 0.04, 0.07), 1.0, 1.0, 0.0)
CLOUD_LIT = 1.25            # a sunlit cloud's radiance, about a white surface in the sun


def sun_vector(elevation_deg: float, azimuth_deg: float) -> tuple[float, float, float]:
    """The unit vector towards the sun (azimuth 0 = +Y, 90 = +X)."""
    el, az = _math.radians(elevation_deg), _math.radians(azimuth_deg)
    return (_math.cos(el) * _math.sin(az), _math.cos(el) * _math.cos(az), _math.sin(el))


def _world(ctx, elevation: float, azimuth: float, clouds: float, air: float, aerosol: float, gain: float,
           low_sun: bool):
    import bpy

    from .. import nodes

    world = bpy.data.worlds.new("Sky")
    bpy.context.scene.world = world
    tree = world.node_tree
    for node in list(tree.nodes):
        tree.nodes.remove(node)
    out = tree.nodes.new("ShaderNodeOutputWorld")
    sky = nodes.add(tree, "ShaderNodeTexSky", sky_type="MULTIPLE_SCATTERING", sun_disc=False,
                    sun_elevation=_math.radians(elevation), sun_rotation=_math.radians(-azimuth) + _math.pi,
                    altitude=10.0, air_density=air, aerosol_density=aerosol)
    time_node = nodes.add(tree, "ShaderNodeValue")
    time_node.name = "Time"
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    direction = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, coords.outputs["Generated"], direction)
    # The cloud layer: the view ray hits a plane 1 km up; x, y there feed the noise (drifting with time)
    up = nodes.math(tree, "MAXIMUM", direction.outputs["Z"], 0.015)
    reach = nodes.math(tree, "DIVIDE", 1000.0, up)
    px = nodes.math(tree, "ADD", nodes.math(tree, "MULTIPLY", direction.outputs["X"], reach),
                    nodes.math(tree, "MULTIPLY", time_node.outputs[0], 6.0))
    py = nodes.math(tree, "ADD", nodes.math(tree, "MULTIPLY", direction.outputs["Y"], reach),
                    nodes.math(tree, "MULTIPLY", time_node.outputs[0], 2.5))
    position = nodes.add(tree, "ShaderNodeCombineXYZ")
    nodes.link(tree, px, position.inputs["X"])
    nodes.link(tree, py, position.inputs["Y"])
    shapes = nodes.add(tree, "ShaderNodeTexNoise", noise_dimensions="4D", Scale=0.0011, Detail=9.0, Roughness=0.58,
                       Lacunarity=2.1)
    nodes.link(tree, position.outputs[0], shapes)
    evolve = nodes.math(tree, "ADD", nodes.math(tree, "MULTIPLY", time_node.outputs[0], 0.015),
                        ctx.rng("clouds").uniform(0, 100))
    nodes.link(tree, evolve, shapes.inputs["W"])                # the shapes change slowly as they drift
    # Coverage: 0 = clear sky, 1 = mostly overcast; the edge softness keeps the shapes fluffy
    threshold = 0.62 - 0.22 * clouds
    density = nodes.math(tree, "DIVIDE", nodes.math(tree, "SUBTRACT", shapes.outputs["Fac"], threshold), 0.09, clamp=True)
    horizon = nodes.math(tree, "DIVIDE", nodes.math(tree, "SUBTRACT", direction.outputs["Z"], 0.01), 0.12, clamp=True)
    cover = nodes.math(tree, "MULTIPLY", density, horizon)
    lit, shade = ((1.25, 0.82, 0.62, 1.0), (0.42, 0.33, 0.38, 1.0)) if low_sun else ((1.05, 1.04, 1.02, 1.0),
                                                                                    (0.50, 0.53, 0.58, 1.0))
    thickness = nodes.math(tree, "POWER", density, 0.6)
    cloud = nodes.mix_color(tree, thickness, lit, shade)
    sky_gain, cloud_gain = gain, (CLOUD_LIT if not low_sun else CLOUD_LIT * 0.6)
    sky_scaled = nodes.mix_color(tree, 1.0, sky.outputs[0], (sky_gain,) * 3 + (1.0,), blend="MULTIPLY")
    cloud_lit = nodes.mix_color(tree, 1.0, cloud, (cloud_gain,) * 3 + (1.0,), blend="MULTIPLY")
    color = nodes.mix_color(tree, nodes.math(tree, "MULTIPLY", cover, 0.92), sky_scaled, cloud_lit)
    background = nodes.add(tree, "ShaderNodeBackground", Strength=1.0)
    nodes.link(tree, color, background.inputs["Color"])
    nodes.link(tree, background.outputs[0], out.inputs["Surface"])
    first, last = ctx.frame_start, ctx.frame_end
    nodes.animate(tree, 'nodes["Time"].outputs[0].default_value', 0, [first, last],
                  [0.0, (last - first) / float(ctx.fps)], interpolation="LINEAR")
    if hasattr(world, "sun_threshold"):
        world.sun_threshold = 1000.0                      # the Sun light is the sun: nothing extracted twice
    return world


def _night_world(ctx, clouds: float):
    """A dark blue sky, lighter at the horizon, with faint stars hidden by the clouds."""
    import bpy

    from .. import nodes

    world = bpy.data.worlds.new("Night sky")
    bpy.context.scene.world = world
    tree = world.node_tree
    for node in list(tree.nodes):
        tree.nodes.remove(node)
    out = tree.nodes.new("ShaderNodeOutputWorld")
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    sep = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, coords.outputs["Generated"], sep)
    up = nodes.math(tree, "POWER", nodes.math(tree, "MAXIMUM", sep.outputs["Z"], 0.0), 0.5)
    sky = nodes.mix_color(tree, up, (0.012, 0.018, 0.04, 1.0), (0.002, 0.004, 0.012, 1.0))
    stars = nodes.add(tree, "ShaderNodeTexVoronoi", Scale=380.0)
    nodes.link(tree, coords.outputs["Generated"], stars.inputs["Vector"])
    point = nodes.math(tree, "POWER", nodes.math(tree, "SUBTRACT", 1.0, nodes.math(
        tree, "MULTIPLY", stars.outputs["Distance"], 8.0), clamp=True), 8.0)
    few = nodes.math(tree, "GREATER_THAN", stars.outputs["Color"], 0.9)
    sparkle = nodes.math(tree, "MULTIPLY", nodes.math(tree, "MULTIPLY", point, few), (1.0 - clouds) * 1.5)
    color = nodes.mix_color(tree, nodes.math(tree, "MINIMUM", sparkle, 1.0), sky, (0.8, 0.85, 1.0, 1.0))
    background = nodes.add(tree, "ShaderNodeBackground", Strength=1.0)
    nodes.link(tree, color, background.inputs["Color"])
    nodes.link(tree, background.outputs[0], out.inputs["Surface"])
    world.sun_threshold = 1000.0
    return world


HORIZON_DEG = (1.0, 8.0)    # the band of an HDRI's sky whose colour the far land fades into
HDRI_AIR = 0.6              # of that colour: a photo's horizon outshines the land it lights (full strength: milk)


def horizon_colour(pixels, width: int, height: int) -> tuple | None:
    """The median colour of an equirectangular sky's band just above the horizon (HORIZON_DEG), all round: the
    colour of the air distant mountains fade into (the median: the sun's disc in the band does not count)."""
    import numpy as np

    data = np.asarray(pixels, dtype=np.float32).reshape(height, width, -1)[:, :, :3]
    rows = [int((90.0 + e) / 180.0 * height) for e in HORIZON_DEG]   # Blender keeps the bottom row first
    band = data[min(rows):max(rows) + 1].reshape(-1, 3)
    if not len(band):
        return None
    colour = np.median(band, axis=0)
    return tuple(float(v) for v in np.clip(colour, 0.0, 50.0))


def _hdri_world(ctx, hdri: dict) -> bool:
    import os

    import bpy

    from .. import nodes

    from ..missing import record

    path = os.path.join(ctx.assets_dir or "", hdri.get("pack", "polyhaven"), (hdri.get("files") or {}).get("hdr", ""))
    if not ctx.assets_dir or not os.path.isfile(path):
        record("sky", hdri.get("id", ""), path, "Blender's physical sky of the time of day")
        return False
    world = bpy.data.worlds.new("HDRI sky")
    bpy.context.scene.world = world
    tree = world.node_tree
    for node in list(tree.nodes):
        tree.nodes.remove(node)
    out = tree.nodes.new("ShaderNodeOutputWorld")
    env = tree.nodes.new("ShaderNodeTexEnvironment")
    env.image = bpy.data.images.load(path, check_existing=True)
    background = nodes.add(tree, "ShaderNodeBackground", Strength=1.0)
    nodes.link(tree, env.outputs["Color"], background.inputs["Color"])
    nodes.link(tree, background.outputs[0], out.inputs["Surface"])
    return True


def build(ctx, params: dict) -> dict:
    import bpy
    from mathutils import Vector

    from .. import nodes

    time_of_day = str(params.get("time_of_day", "afternoon"))
    elevation, azimuth, strength, light_color, haze_color, air, aerosol, gain = TIMES.get(time_of_day, TIMES["afternoon"])
    if params.get("azimuth_deg") is not None:
        azimuth = float(params["azimuth_deg"])
    clouds = max(0.0, min(1.0, float(params.get("clouds", 0.35))))
    low_sun = elevation < 10.0
    hdri = bool(params.get("hdri")) and _hdri_world(ctx, params["hdri"])
    if hdri:                      # the air takes the photo's own colour at the horizon (aerial perspective)
        image = next((n.image for n in bpy.context.scene.world.node_tree.nodes if n.type == "TEX_ENVIRONMENT"), None)
        if image is not None and image.size[0] and image.size[1]:
            import numpy as np

            pixels = np.empty(image.size[0] * image.size[1] * image.channels, dtype=np.float32)
            image.pixels.foreach_get(pixels)
            seen = horizon_colour(pixels.reshape(-1, image.channels)[:, :3] if image.channels != 4 else pixels,
                                  image.size[0], image.size[1])
            haze_color = seen or haze_color
    if hdri:
        params = {**params, "sun": False}                      # the photo's own sun lights the scene
    elif time_of_day == "night":
        _night_world(ctx, clouds)
    else:
        _world(ctx, elevation, azimuth, clouds, air, aerosol, gain, low_sun)
    vector = sun_vector(elevation, azimuth)
    objects = []
    if params.get("sun", True):
        light = bpy.data.lights.new("Sun", "SUN")
        light.energy = strength * (1.0 - 0.55 * clouds)            # clouds soften the direct light
        light.color = light_color
        light.angle = _math.radians(0.8 + 3.0 * clouds)
        sun = bpy.data.objects.new("Sun", light)
        bpy.context.scene.collection.objects.link(sun)
        sun.rotation_mode = "QUATERNION"
        sun.rotation_quaternion = Vector(vector).to_track_quat("Z", "Y")
        objects.append(sun.name)
    group = nodes.haze_group()
    group.nodes["HazeColor"].outputs[0].default_value = (*haze_color, 1.0)
    group.nodes["Visibility"].outputs[0].default_value = float(params.get("visibility_m") or 4200.0 - 1800.0 * clouds)
    group.nodes["HazeStrength"].outputs[0].default_value = HDRI_AIR if hdri else (1.0 if not low_sun else 0.55)
    if params.get("interior"):
        group.nodes["Visibility"].outputs[0].default_value = 1.0e9      # no haze across a room
    ctx.progress(f"sky: {time_of_day}, sun {elevation:.0f} deg, clouds {clouds:.2f}" + (", HDRI" if hdri else ""))
    return {"objects": objects, "sun_direction": [round(v, 4) for v in vector], "sun_elevation_deg": elevation,
            "time_of_day": time_of_day, "hdri": bool(hdri)}
