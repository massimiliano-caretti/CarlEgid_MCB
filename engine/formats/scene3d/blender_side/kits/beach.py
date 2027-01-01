"""
Beach: a long sandy shore along X (sea towards -Y), gentle dunes inland, low hills far away; procedural sand with
grain, wind ripples and a wet band at the water's edge that is darker and glossier. The ground mesh is denser where
the camera works (near the shore, |x| < 120 m) and coarse towards the horizon, which the shared haze melts into the sky.

params: {"length_m": 600, "wet_band_m": 3.0, "dunes": 0.6}
result: {"objects": [...], "ground": "Sand", "shore_slope": 0.045, "beach_slope": 0.035}
registers ctx.paths["shoreline"]: y = 0, z = 0, along +X, every 10 m; and ctx.paths["track"] (unless a kit made
one): TRACK_Y m inland, every 2 m, z on the sand, where the people run (result "ground": the sand object's name).
"""

from __future__ import annotations

KIT = "beach"
ORDER = 10

UNDERWATER_SLOPE = 0.045        # the sea floor goes down 4.5 cm per metre (the ocean kit tints the shallows from it)
BEACH_SLOPE = 0.035             # the beach rises 3.5 cm per metre inland
SPACING = {"preview": 2.0, "standard": 1.0, "high": 0.7}     # metres between vertices near the camera's working area


def _axis(fine: float, spans: list[tuple[float, float, float]], far: list[float]) -> list[float]:
    """Coordinates: spans of (start, end, step multiplier of `fine`), then the far coarse values; sorted, unique."""
    values: set[float] = set(far)
    for start, end, multiple in spans:
        step = fine * multiple
        count = max(1, int(round((end - start) / step)))
        values.update(round(start + (end - start) * i / count, 4) for i in range(count + 1))
    return sorted(values)


TRACK_Y = 4.0                  # the people's track: firm sand just above the wet band, before the dunes (38 m on)


def terrain_height(x, y, rng_values: list[float], dunes: float):
    """The ground height (numpy arrays): sea floor, beach, dunes, far hills. Deterministic for the seed values."""
    import numpy as np

    p = rng_values
    z = np.where(y < 0, np.maximum(y * UNDERWATER_SLOPE, -4.0), y * BEACH_SLOPE)
    z = z + 0.05 * np.sin(x * 0.11 + p[0]) * np.sin(y * 0.09 + p[1]) * (y > -2)
    rise = np.clip((y - 38.0) / 34.0, 0.0, 1.0)
    rise = rise * rise * (3 - 2 * rise)
    field = (np.sin(x * 0.045 + y * 0.03 + p[2]) * 0.9 + np.sin(x * 0.021 - y * 0.05 + p[3]) * 1.1
             + np.sin(x * 0.11 + y * 0.083 + p[4]) * 0.35)
    z = z + rise * dunes * (2.2 + field)
    far = np.clip((y - 260.0) / 1600.0, 0.0, 1.0)
    z = z + far * (28.0 + 14.0 * np.sin(x * 0.0021 + p[5]) + 6.0 * np.sin(x * 0.0057 + p[6]))
    return z


def _sand_material(wet_top: float):
    from .. import nodes

    mat, tree = nodes.material("Sand")
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    sep = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, coords.outputs["Object"], sep)
    # Colour: dry sand with large soft patches and fine grain; dune grass far inland
    patches = nodes.add(tree, "ShaderNodeTexNoise", Scale=0.035, Detail=4.0, Roughness=0.55)
    nodes.link(tree, coords.outputs["Object"], patches)
    grain = nodes.add(tree, "ShaderNodeTexNoise", Scale=180.0, Detail=2.0)
    nodes.link(tree, coords.outputs["Object"], grain)
    dry = nodes.ramp(tree, patches.outputs["Fac"], [(0.35, (0.50, 0.37, 0.21, 1)), (0.65, (0.60, 0.46, 0.28, 1))])
    dry_color = nodes.mix_color(tree, 0.12, dry.outputs[0], grain.outputs["Color"], blend="OVERLAY")
    wet = nodes.math(tree, "SUBTRACT", 1.0, nodes.math(tree, "DIVIDE", nodes.math(tree, "SUBTRACT", sep.outputs["Y"], wet_top), 1.6), clamp=True)
    wet_color = nodes.mix_color(tree, 0.65, dry_color, (0.30, 0.23, 0.15, 1.0), blend="MULTIPLY")
    color = nodes.mix_color(tree, wet, dry_color, wet_color)
    grass_mask = nodes.add(tree, "ShaderNodeTexNoise", Scale=0.08, Detail=3.0)
    nodes.link(tree, coords.outputs["Object"], grass_mask)
    inland = nodes.math(tree, "DIVIDE", nodes.math(tree, "SUBTRACT", sep.outputs["Y"], 55.0), 40.0, clamp=True)
    grass = nodes.math(tree, "MULTIPLY", inland, nodes.math(tree, "GREATER_THAN", grass_mask.outputs["Fac"], 0.52))
    color = nodes.mix_color(tree, grass, color, (0.20, 0.24, 0.10, 1.0))
    # Relief: wind ripples (bands across the wind, distorted) and grain, both flattened where the sand is wet
    ripples = nodes.add(tree, "ShaderNodeTexWave", wave_type="BANDS", bands_direction="Y", Scale=0.9,
                        Distortion=6.0, Detail=3.0)
    nodes.link(tree, coords.outputs["Object"], ripples)
    relief = nodes.math(tree, "ADD", nodes.math(tree, "MULTIPLY", ripples.outputs["Fac"], 0.7),
                        nodes.math(tree, "MULTIPLY", grain.outputs["Fac"], 0.3))
    bump = nodes.add(tree, "ShaderNodeBump", Distance=0.02)
    nodes.link(tree, nodes.math(tree, "MULTIPLY", relief, nodes.math(tree, "SUBTRACT", 1.0, nodes.math(tree, "MULTIPLY", wet, 0.85))),
               bump.inputs["Height"])
    bsdf = nodes.add(tree, "ShaderNodeBsdfPrincipled")
    nodes.link(tree, color, bsdf.inputs["Base Color"])
    roughness = nodes.math(tree, "SUBTRACT", 0.92, nodes.math(tree, "MULTIPLY", wet, 0.47))
    nodes.link(tree, roughness, bsdf.inputs["Roughness"])
    nodes.link(tree, bump.outputs["Normal"], bsdf.inputs["Normal"])
    nodes.link(tree, nodes.hazed(tree, bsdf.outputs[0]), nodes.output(tree).inputs["Surface"])
    return mat


def build(ctx, params: dict) -> dict:
    from .. import nodes

    rng = ctx.rng("beach")
    seeds = [rng.uniform(0, 6.283) for _ in range(8)]
    length = float(params.get("length_m", 600.0))
    dunes = max(0.0, min(1.5, float(params.get("dunes", 0.6))))
    wet_band = max(0.5, min(8.0, float(params.get("wet_band_m", 3.0))))
    fine = SPACING.get(ctx.quality, 1.0)
    half = max(150.0, length / 2)
    xs = _axis(fine, [(-120.0, 120.0, 1.0), (-half, -120.0, 3.0), (120.0, half, 3.0)],
               [-20000.0, -6000.0, -2000.0, -800.0, 800.0, 2000.0, 6000.0, 20000.0])
    ys = _axis(fine, [(-60.0, -10.0, 2.0), (-10.0, 30.0, 0.5), (30.0, 120.0, 1.5), (120.0, 400.0, 6.0)],
               [900.0, 1800.0, 4000.0, 9000.0])
    group = nodes.collection("Beach")
    sand = nodes.grid_object("Sand", xs, ys, lambda x, y: terrain_height(x, y, seeds, dunes), group)
    sand.data.materials.append(_sand_material(wet_band))
    nodes.tag_ground(sand)
    ctx.paths["shoreline"] = [(float(x), 0.0, 0.0) for x in range(int(-half), int(half) + 1, 10)]
    # The people's track on the firm sand, ON the ground (the actors kit keeps the path's z under the soles)
    import numpy as np

    track_x = np.arange(-half, half + 0.1, 2.0)
    track_z = terrain_height(track_x, np.full_like(track_x, TRACK_Y), seeds, dunes)
    ctx.paths.setdefault("track", [(float(x), TRACK_Y, float(z)) for x, z in zip(track_x, track_z)])
    ctx.progress(f"beach: {len(sand.data.vertices)} vertices")
    return {"objects": [sand.name], "ground": sand.name, "shore_slope": UNDERWATER_SLOPE,
            "beach_slope": BEACH_SLOPE, "wet_band_m": wet_band, "vertices": len(sand.data.vertices)}
