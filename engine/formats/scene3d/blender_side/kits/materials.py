"""
The composer's materials (runs inside Blender; bpy imported in the functions): one call per (kind, colour, finish),
cached, so twenty goldfish share one material.

    get(kind, color, shade={}, engine="eevee", texture=None, root="") -> bpy material

Kinds: glass (a real transmissive wall: Cycles refracts it, EEVEE ray-traces the refraction), glass_dark (car and
house windows), water, fin (a fish's thin membrane: translucent, its rays and pale edge from the mesh's fin_u / fin_v
attributes), wood, metal, plastic, fabric, ceramic, stone, emissive, rubber, paper, fur, skin, scales,
paint, wax, leaf, bark, sand, grass, plaster, cloud, window, facade. `shade` adds a finish a builder asked for
(pebbles, pattern, spots, wool, bands, craters, stripes, tiles, glossy, strength, thin, glow, screen, painting...).
`texture` is an installed PBR set ({"files": {"diffuse", "normal", "rough"}}) laid on with box projection, so no UVs.
Every material goes through the shared haze (nodes.hazed), as the beach's do.
"""

from __future__ import annotations

import math
import os

from .. import nodes
from .lib_fish import scale_palette

_CACHE: dict = {}
WATER_TINT = (0.76, 0.92, 0.88)     # what the water does to the light through a glass that holds it (EEVEE)
KINDS = ("glass", "glass_dark", "water", "wood", "metal", "plastic", "fabric", "ceramic", "stone", "emissive",
         "rubber", "paper", "fur", "skin", "scales", "paint", "wax", "leaf", "bark", "sand", "grass", "plaster",
         "cloud", "window", "facade", "fin")


def reset() -> None:
    _CACHE.clear()


def _key(kind, color, shade, engine, texture):
    rgb = tuple(round(float(c), 3) for c in tuple(color)[:3])
    flat = tuple(sorted((k, str(v)) for k, v in (shade or {}).items()))
    tex = (texture or {}).get("id", "") if texture else ""
    return kind, rgb, flat, engine, tex


def get(kind: str, color, shade: dict | None = None, engine: str = "eevee", texture: dict | None = None,
        root: str = ""):
    shade = dict(shade or {})
    kind = kind if kind in KINDS else "plastic"
    key = _key(kind, color, shade, engine, texture)
    if key in _CACHE:
        return _CACHE[key]
    rgba = tuple(float(c) for c in tuple(color)[:3]) + (1.0,)
    mat, tree = nodes.material(f"{kind} {len(_CACHE) + 1}")
    builder = globals().get(f"_{kind}", _plastic)
    surface = builder(mat, tree, rgba, shade, engine)
    if texture and root and kind in ("wood", "stone", "fabric", "metal", "plaster", "sand", "grass") and \
            not shade.get("glow"):                           # a lamp's shade keeps its glow (_fabric)
        surface = _textured(tree, surface, texture, root, shade) or surface
    if shade.get("marks") and surface is not None:          # spots, stripes, a belly, a rim (lib_variants)
        from .materials_marks import marked

        surface = marked(tree, surface, shade["marks"])
    if surface is not None:
        nodes.link(tree, nodes.hazed(tree, surface), nodes.output(tree).inputs["Surface"])
    if shade.get("thin"):
        mat.use_backface_culling = False
    _CACHE[key] = mat
    return mat


# ---- helpers -------------------------------------------------------------------------------------------------------

def _bsdf(tree, rgba, **inputs):
    bsdf = nodes.add(tree, "ShaderNodeBsdfPrincipled")
    if isinstance(rgba, tuple):
        bsdf.inputs["Base Color"].default_value = rgba
    else:
        nodes.link(tree, rgba, bsdf.inputs["Base Color"])
    for name, value in inputs.items():
        socket = bsdf.inputs.get(name.replace("_", " "))
        if socket is None:
            continue
        if isinstance(value, (int, float, tuple)):
            socket.default_value = value
        else:
            nodes.link(tree, value, socket)
    return bsdf


def _object_coords(tree, scale: float = 1.0):
    coords = nodes.add(tree, "ShaderNodeTexCoord")
    if scale == 1.0:
        return coords.outputs["Object"]
    mapping = nodes.add(tree, "ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (scale, scale, scale)
    nodes.link(tree, coords.outputs["Object"], mapping.inputs["Vector"])
    return mapping.outputs[0]


def _noise(tree, vector, scale, detail=4.0, roughness=0.5, distortion=0.0):
    noise = nodes.add(tree, "ShaderNodeTexNoise", Scale=scale, Detail=detail, Roughness=roughness,
                      Distortion=distortion)
    nodes.link(tree, vector, noise.inputs["Vector"])
    return noise


def _varied(tree, rgba, amount: float, scale: float, vector=None):
    """The colour varied by a soft noise (a little darker and lighter patches)."""
    vector = vector or _object_coords(tree)
    noise = _noise(tree, vector, scale)
    dark = tuple(c * (1.0 - amount) for c in rgba[:3]) + (1.0,)
    light = tuple(min(1.0, c * (1.0 + amount)) for c in rgba[:3]) + (1.0,)
    return nodes.mix_color(tree, noise.outputs["Fac"], dark, light), noise


def _bump(tree, height, strength=0.3, distance=0.01):
    bump = nodes.add(tree, "ShaderNodeBump", Strength=strength, Distance=distance)
    nodes.link(tree, height, bump.inputs["Height"])
    return bump.outputs["Normal"]


# ---- kinds ---------------------------------------------------------------------------------------------------------

def _glass(mat, tree, rgba, shade, engine):
    # clear glass with the faint green of real soda-lime glass, seen most through its rim
    tint = tuple((0.92 + 0.08 * c) * g for c, g in zip(rgba[:3], (0.97, 1.0, 0.98))) + (1.0,)
    if shade.get("waterline") and engine != "cycles":
        return _glass_with_water(mat, tree, tint, shade)
    bsdf = _bsdf(tree, tint, Roughness=0.005, IOR=1.5, Transmission_Weight=1.0)
    if engine != "cycles":
        mat.surface_render_method = "DITHERED"
        mat.use_raytrace_refraction = True
        mat.thickness_mode = "SLAB"
        thickness = nodes.add(tree, "ShaderNodeValue")
        thickness.outputs[0].default_value = 0.004
        nodes.link(tree, thickness.outputs[0], nodes.output(tree).inputs["Thickness"])
    mat.use_transparent_shadow = True
    return _shadow_clear(tree, bsdf.outputs[0], tint) if engine == "cycles" else bsdf.outputs[0]


def _shadow_clear(tree, surface, tint):
    """
    Cycles: the surface as it is to the camera, but clear (a little tinted) to shadow rays. A path tracer's shadow
    rays stop at a refracting surface, so what is inside a glass bowl full of water (the fish, the gravel) would get
    no direct light at all, only faint, filtered caustics, and read pale and grey behind the glass's reflections.
    """
    path = nodes.add(tree, "ShaderNodeLightPath")
    clear = nodes.add(tree, "ShaderNodeBsdfTransparent")
    clear.inputs["Color"].default_value = tint
    mix = nodes.add(tree, "ShaderNodeMixShader")
    nodes.link(tree, path.outputs["Is Shadow Ray"], mix.inputs[0])
    nodes.link(tree, surface, mix.inputs[1])
    nodes.link(tree, clear.outputs[0], mix.inputs[2])
    return mix.outputs[0]


def _glass_with_water(mat, tree, tint, shade):
    """
    EEVEE: a container's glass that shows its water. EEVEE refracts one layer, so the water body behind the glass
    cannot be seen through it; the glass itself carries the water: a faint blue-green below the waterline (shade
    waterline: its height in the part's own coordinates) and a thin, brighter, less clear band on the line, the
    meniscus, which reads as the water's edge all round the bowl. The fish stays in plain view (measured on stills).
    """
    line, band = float(shade["waterline"]), float(shade.get("band", 0.003))
    z = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, _object_coords(tree), z.inputs[0])
    below = nodes.math(tree, "LESS_THAN", z.outputs["Z"], line)
    edge = nodes.math(tree, "LESS_THAN", nodes.math(tree, "ABSOLUTE", nodes.math(tree, "SUBTRACT", z.outputs["Z"],
                                                                                  line)), band)
    water = tuple(c * w for c, w in zip(tint[:3], WATER_TINT)) + (1.0,)
    color = nodes.mix_color(tree, edge, nodes.mix_color(tree, below, tint, water), (0.95, 1.0, 1.0, 1.0))
    bsdf = _bsdf(tree, color, Roughness=nodes.math(tree, "ADD", 0.01, nodes.math(tree, "MULTIPLY", edge, 0.25)),
                 IOR=1.45, Transmission_Weight=nodes.math(tree, "SUBTRACT", 1.0,
                                                          nodes.math(tree, "MULTIPLY", edge, 0.45)))
    mat.surface_render_method = "DITHERED"
    mat.use_raytrace_refraction = True
    mat.thickness_mode = "SLAB"
    thickness = nodes.add(tree, "ShaderNodeValue")
    thickness.outputs[0].default_value = 0.004
    nodes.link(tree, thickness.outputs[0], nodes.output(tree).inputs["Thickness"])
    mat.use_transparent_shadow = True
    return bsdf.outputs[0]


def _glass_dark(mat, tree, rgba, shade, engine):
    return _bsdf(tree, rgba, Roughness=0.05, Metallic=0.0, Coat_Weight=1.0, Specular_IOR_Level=0.8).outputs[0]


def _water(mat, tree, rgba, shade, engine):
    """
    Water. Cycles: a clear body with a faint blue-green absorption volume, its own surface and meniscus traced
    (the EEVEE helper parts, shade surface/meniscus, are invisible there). EEVEE refracts one layer only: seen
    through the glass wall the water would vanish, so there the glass itself carries it (_glass_with_water) and the
    surface and meniscus parts draw the waterline seen from above.
    """
    if engine == "cycles":
        if shade.get("surface") or shade.get("meniscus"):
            mat.use_transparent_shadow = True
            clear = nodes.add(tree, "ShaderNodeBsdfTransparent")
            clear.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
            return clear.outputs[0]
        tint = (0.88, 0.97, 0.95, 1.0)
        coords = _object_coords(tree)
        ripple = _noise(tree, coords, 60.0, 3.0)
        bsdf = _bsdf(tree, tint, Roughness=0.02, IOR=1.333, Transmission_Weight=1.0,
                     Normal=_bump(tree, ripple.outputs["Fac"], 0.05, 0.002))
        # a faint blue-green body: the deeper the water the light crosses, the greener it gets (a bowl's 25 cm
        # tint a little; the far side of a tank more)
        absorb = nodes.add(tree, "ShaderNodeVolumeAbsorption", Density=1.6)
        absorb.inputs["Color"].default_value = (0.62, 0.9, 0.84, 1.0)
        nodes.link(tree, absorb.outputs[0], nodes.output(tree).inputs["Volume"])
        mat.use_transparent_shadow = True
        return _shadow_clear(tree, bsdf.outputs[0], (1.0, 1.0, 1.0, 1.0))
    tint = rgba if rgba[:3] != (1.0, 1.0, 1.0) else (0.86, 0.95, 0.96, 1.0)
    coords = _object_coords(tree)
    ripple = _noise(tree, coords, 60.0, 3.0)
    normal = _bump(tree, ripple.outputs["Fac"], 0.05, 0.002)
    transmission, rough, coat = 1.0, 0.02, 0.0
    if shade.get("sheet"):                         # an opaque vessel's water, seen only from above
        return _surface_sheet(mat, tree, tuple(0.85 * c for c in rgba[:3]) + (1.0,), normal)
    if shade.get("surface"):
        tint = tuple(0.85 * c for c in rgba[:3]) + (1.0,)
        transmission, rough, coat = 0.72, 0.04, 1.0
    elif shade.get("meniscus"):
        tint = tuple(min(1.0, 0.25 + c) for c in rgba[:3]) + (1.0,)
        transmission, rough, coat = 0.35, 0.12, 1.0
    mat.use_transparent_shadow = True
    mat.surface_render_method = "DITHERED"
    mat.use_raytrace_refraction = True
    mat.thickness_mode = "SPHERE"
    return _bsdf(tree, tint, Roughness=rough, IOR=1.333, Transmission_Weight=transmission, Coat_Weight=coat,
                 Coat_Roughness=0.03, Normal=normal).outputs[0]


def _surface_sheet(mat, tree, tint, normal):
    """EEVEE: an opaque vessel's water surface as a clear sheet reflecting at grazing angles (Fresnel), not a second
    refracting layer, which hid what swims below (goldfish in a ceramic bowl were a grey disc). Glass keeps its disc."""
    sheen = _bsdf(tree, tint, Roughness=0.04, Coat_Weight=1.0, Coat_Roughness=0.03, Normal=normal)
    mix = nodes.add(tree, "ShaderNodeMixShader")
    nodes.link(tree, nodes.add(tree, "ShaderNodeLayerWeight", Blend=0.25).outputs["Fresnel"], mix.inputs[0])
    nodes.link(tree, nodes.add(tree, "ShaderNodeBsdfTransparent").outputs[0], mix.inputs[1])
    nodes.link(tree, sheen.outputs[0], mix.inputs[2])
    mat.use_transparent_shadow = True
    mat.surface_render_method = "BLENDED"
    return mix.outputs[0]


def _wood(mat, tree, rgba, shade, engine):
    coords = _object_coords(tree)
    stretch = nodes.add(tree, "ShaderNodeMapping")
    stretch.inputs["Scale"].default_value = (1.0, 8.0, 1.0)
    nodes.link(tree, coords, stretch.inputs["Vector"])
    rings = nodes.add(tree, "ShaderNodeTexWave", wave_type="RINGS", Scale=3.0, Distortion=8.0, Detail=3.0)
    nodes.link(tree, stretch.outputs[0], rings.inputs["Vector"])
    dark = tuple(c * 0.78 for c in rgba[:3]) + (1.0,)
    grain = nodes.math(tree, "POWER", rings.outputs["Fac"], 2.5)
    color = nodes.mix_color(tree, grain, rgba, dark)
    return _bsdf(tree, color, Roughness=0.45, Coat_Weight=0.25, Coat_Roughness=0.2,
                 Normal=_bump(tree, rings.outputs["Fac"], 0.05, 0.002)).outputs[0]


def _metal(mat, tree, rgba, shade, engine):
    color, noise = _varied(tree, rgba, 0.06, 30.0)
    rough = nodes.math(tree, "ADD", 0.22, nodes.math(tree, "MULTIPLY", noise.outputs["Fac"], 0.12))
    return _bsdf(tree, color, Metallic=1.0, Roughness=rough).outputs[0]


def _plastic(mat, tree, rgba, shade, engine):
    rough = 0.15 if shade.get("glossy") else 0.38
    if shade.get("peel"):
        noise = _noise(tree, _object_coords(tree), 220.0, 2.0)
        return _bsdf(tree, rgba, Roughness=0.35, Normal=_bump(tree, noise.outputs["Fac"], 0.15, 0.001)).outputs[0]
    return _bsdf(tree, rgba, Roughness=rough, Specular_IOR_Level=0.5).outputs[0]


def _fabric(mat, tree, rgba, shade, engine):
    coords = _object_coords(tree)
    weave = nodes.add(tree, "ShaderNodeTexWave", wave_type="BANDS", Scale=180.0, Distortion=1.0)
    nodes.link(tree, coords, weave.inputs["Vector"])
    color, _noise_node = _varied(tree, rgba, 0.08, 6.0, coords)
    if shade.get("pattern"):
        checker = nodes.add(tree, "ShaderNodeTexChecker", Scale=6.0)
        nodes.link(tree, coords, checker.inputs["Vector"])
        color = nodes.mix_color(tree, nodes.math(tree, "MULTIPLY", checker.outputs["Fac"], 0.35), color,
                                tuple(c * 0.55 for c in rgba[:3]) + (1.0,))
    if shade.get("stripes"):
        stripes = nodes.add(tree, "ShaderNodeTexGradient", gradient_type="RADIAL")
        nodes.link(tree, coords, stripes.inputs["Vector"])
        sharp = nodes.math(tree, "GREATER_THAN", nodes.math(tree, "FRACT", nodes.math(tree, "MULTIPLY",
                                                                                      stripes.outputs["Fac"], 8.0)),
                           0.5)
        color = nodes.mix_color(tree, sharp, color, (0.85, 0.75, 0.15, 1.0))
    inputs = {"Roughness": 0.85, "Sheen_Weight": 0.5, "Sheen_Roughness": 0.4,
              "Normal": _bump(tree, weave.outputs["Fac"], 0.08, 0.001)}
    if shade.get("glow"):
        # a lamp shade lit from inside: it glows warm, the bulb's light does the rest
        inputs.update(Subsurface_Weight=0.6, Subsurface_Radius=(0.3, 0.25, 0.2), Emission_Color=(1.0, 0.75, 0.45, 1.0),
                      Emission_Strength=4.0 * float(shade["glow"]))
    if shade.get("petal"):
        inputs.update(Subsurface_Weight=0.4, Roughness=0.5)
    surface = _bsdf(tree, color, **inputs).outputs[0]
    return _dim_in_glass(tree, surface, 0.7) if shade.get("glow") else surface


def _dim_in_glass(tree, surface, amount: float):
    """A glowing surface (a lamp's shade) dimmer to the rays a glass or water reflects or lets through (Cycles' light
    path: a soft reflection in a fish bowl, not a bright flat patch), mixed with a black emission; straight, as is."""
    path = nodes.add(tree, "ShaderNodeLightPath")
    seen = nodes.math(tree, "MAXIMUM", path.outputs["Is Glossy Ray"], path.outputs["Is Transmission Ray"])
    mix = nodes.add(tree, "ShaderNodeMixShader")
    nodes.link(tree, nodes.math(tree, "MULTIPLY", seen, amount), mix.inputs[0])
    nodes.link(tree, surface, mix.inputs[1])
    nodes.link(tree, nodes.add(tree, "ShaderNodeEmission", Strength=0.0).outputs[0], mix.inputs[2])
    return mix.outputs[0]


def _ceramic(mat, tree, rgba, shade, engine):
    if shade.get("tiles"):
        coords = _object_coords(tree)
        bricks = nodes.add(tree, "ShaderNodeTexBrick", {"Mortar Size": 0.01}, Scale=3.0)
        bricks.inputs["Color1"].default_value = rgba
        bricks.inputs["Color2"].default_value = tuple(c * 0.8 for c in rgba[:3]) + (1.0,)
        nodes.link(tree, coords, bricks.inputs["Vector"])
        return _bsdf(tree, bricks.outputs["Color"], Roughness=0.6,
                     Normal=_bump(tree, bricks.outputs["Fac"], 0.3, 0.02)).outputs[0]
    return _bsdf(tree, rgba, Roughness=0.12, Coat_Weight=0.4, Coat_Roughness=0.05).outputs[0]


def _stone(mat, tree, rgba, shade, engine):
    coords = _object_coords(tree)
    if shade.get("bands"):
        sep = nodes.add(tree, "ShaderNodeSeparateXYZ")
        nodes.link(tree, coords, sep)
        warp = _noise(tree, coords, 1.5, 4.0)
        band = nodes.math(tree, "SINE", nodes.math(tree, "ADD", nodes.math(tree, "MULTIPLY", sep.outputs["Z"], 1.4),
                                                   nodes.math(tree, "MULTIPLY", warp.outputs["Fac"], 2.0)))
        color = nodes.mix_color(tree, nodes.math(tree, "ADD", nodes.math(tree, "MULTIPLY", band, 0.5), 0.5),
                                tuple(c * 0.55 for c in rgba[:3]) + (1.0,), tuple(min(1, c * 1.3) for c in rgba[:3])
                                + (1.0,))
        return _bsdf(tree, color, Roughness=0.8).outputs[0]
    if shade.get("craters"):
        cells = nodes.add(tree, "ShaderNodeTexVoronoi", Scale=0.6)
        nodes.link(tree, coords, cells.inputs["Vector"])
        color, noise = _varied(tree, rgba, 0.3, 0.5, coords)
        return _bsdf(tree, color, Roughness=0.95, Normal=_bump(tree, cells.outputs["Distance"], 0.5, 0.2)).outputs[0]
    if shade.get("pebbles"):
        cells = nodes.add(tree, "ShaderNodeTexVoronoi", Scale=350.0)
        nodes.link(tree, coords, cells.inputs["Vector"])
        # aquarium gravel: pebbles of the colour asked, darker and lighter, a few nearly white
        tone = nodes.ramp(tree, cells.outputs["Color"], [(0.0, tuple(c * 0.3 for c in rgba[:3]) + (1,)),
                                                          (0.45, tuple(c * 0.75 for c in rgba[:3]) + (1,)),
                                                          (0.85, tuple(min(1.0, c * 1.15) for c in rgba[:3]) + (1,)),
                                                          (1.0, (0.85, 0.83, 0.78, 1))])
        return _bsdf(tree, tone.outputs[0], Roughness=0.7,
                     Normal=_bump(tree, cells.outputs["Distance"], 0.8, 0.002)).outputs[0]
    color, noise = _varied(tree, rgba, 0.35, 3.0, coords)
    fine = _noise(tree, coords, 25.0, 6.0, 0.6)
    height = nodes.math(tree, "ADD", noise.outputs["Fac"], nodes.math(tree, "MULTIPLY", fine.outputs["Fac"], 0.4))
    return _bsdf(tree, color, Roughness=float(shade.get("rough", 0.75)),
                 Normal=_bump(tree, height, 0.6, 0.03)).outputs[0]


def _emissive(mat, tree, rgba, shade, engine):
    emission = nodes.add(tree, "ShaderNodeEmission", Strength=float(shade.get("strength", 5.0)))
    emission.inputs["Color"].default_value = rgba
    if shade.get("screen"):
        coords = _object_coords(tree)
        noise = _noise(tree, coords, 3.0, 2.0)
        color = nodes.mix_color(tree, noise.outputs["Fac"], rgba, (0.15, 0.25, 0.45, 1.0))
        nodes.link(tree, color, emission.inputs["Color"])
    return emission.outputs[0]


def _rubber(mat, tree, rgba, shade, engine):
    if shade.get("pattern"):                                    # a football's panels
        coords = _object_coords(tree)
        cells = nodes.add(tree, "ShaderNodeTexVoronoi", Scale=6.0, feature="F1")
        nodes.link(tree, coords, cells.inputs["Vector"])
        spots = nodes.math(tree, "LESS_THAN", cells.outputs["Distance"], 0.22)
        color = nodes.mix_color(tree, spots, rgba, (0.02, 0.02, 0.02, 1.0))
        return _bsdf(tree, color, Roughness=0.4).outputs[0]
    return _bsdf(tree, rgba, Roughness=0.3 if shade.get("glossy") else 0.6, Coat_Weight=0.5 if shade.get(
        "glossy") else 0.0).outputs[0]


def _paper(mat, tree, rgba, shade, engine):
    if shade.get("painting"):                                   # an abstract landscape on the canvas
        coords = _object_coords(tree)
        noise = _noise(tree, coords, 2.5, 6.0, 0.6, 1.5)
        tone = nodes.ramp(tree, noise.outputs["Fac"], [(0.3, (0.08, 0.15, 0.3, 1)), (0.5, (0.65, 0.45, 0.2, 1)),
                                                        (0.7, (0.12, 0.3, 0.12, 1))])
        return _bsdf(tree, tone.outputs[0], Roughness=0.7).outputs[0]
    color, _ = _varied(tree, rgba, 0.1, 40.0)
    return _bsdf(tree, color, Roughness=0.8).outputs[0]


def _fur(mat, tree, rgba, shade, engine):
    coords = _object_coords(tree)
    color, noise = _varied(tree, rgba, 0.2, 8.0, coords)
    if shade.get("spots"):
        cells = nodes.add(tree, "ShaderNodeTexVoronoi", Scale=2.2)
        nodes.link(tree, coords, cells.inputs["Vector"])
        spot = nodes.math(tree, "LESS_THAN", cells.outputs["Distance"], 0.32)
        color = nodes.mix_color(tree, spot, color, (0.03, 0.025, 0.02, 1.0))
    if shade.get("stripes"):                                    # a zebra's dark bands across the body
        bands = nodes.add(tree, "ShaderNodeTexWave", wave_type="BANDS", bands_direction="X", Scale=1.6,
                          Distortion=3.0, Detail=1.0)
        nodes.link(tree, coords, bands.inputs["Vector"])
        band = nodes.math(tree, "GREATER_THAN", bands.outputs["Fac"], 0.55)
        color = nodes.mix_color(tree, band, color, (0.02, 0.02, 0.02, 1.0))
    strands = _noise(tree, coords, 400.0, 2.0)
    return _bsdf(tree, color, Roughness=0.75, Sheen_Weight=0.8, Sheen_Roughness=0.35,
                 Normal=_bump(tree, strands.outputs["Fac"], 0.25, 0.002)).outputs[0]


def _skin(mat, tree, rgba, shade, engine):
    color, noise = _varied(tree, rgba, 0.1, 6.0)
    belly = nodes.add(tree, "ShaderNodeSeparateXYZ")
    nodes.link(tree, nodes.add(tree, "ShaderNodeTexCoord").outputs["Generated"], belly)
    pale = nodes.math(tree, "SUBTRACT", 1.0, nodes.math(tree, "DIVIDE", belly.outputs["Z"], 0.45), clamp=True)
    color = nodes.mix_color(tree, pale, color, tuple(min(1.0, c * 1.8 + 0.25) for c in rgba[:3]) + (1.0,))
    return _bsdf(tree, color, Roughness=0.35, Subsurface_Weight=0.15, Coat_Weight=0.3).outputs[0]


def _scales(mat, tree, rgba, shade, engine):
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


def _fin(mat, tree, rgba, shade, engine):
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


def _paint(mat, tree, rgba, shade, engine):
    return _bsdf(tree, rgba, Metallic=0.35, Roughness=0.32, Coat_Weight=1.0, Coat_Roughness=0.03).outputs[0]


def _wax(mat, tree, rgba, shade, engine):
    return _bsdf(tree, rgba, Roughness=0.35, Subsurface_Weight=0.8, Subsurface_Radius=(0.2, 0.15, 0.1),
                 Subsurface_Scale=0.02).outputs[0]


def _leaf(mat, tree, rgba, shade, engine):
    coords = _object_coords(tree)
    color, noise = _varied(tree, rgba, 0.35, 4.0, coords)
    fine = _noise(tree, coords, 40.0, 3.0)
    bsdf = _bsdf(tree, color, Roughness=0.55, Subsurface_Weight=0.3, Subsurface_Radius=(0.2, 0.5, 0.1),
                 Normal=_bump(tree, fine.outputs["Fac"], 0.5, 0.02))
    return bsdf.outputs[0]


def _bark(mat, tree, rgba, shade, engine):
    coords = _object_coords(tree)
    stretch = nodes.add(tree, "ShaderNodeMapping")
    stretch.inputs["Scale"].default_value = (6.0, 6.0, 1.0)
    nodes.link(tree, coords, stretch.inputs["Vector"])
    noise = _noise(tree, stretch.outputs[0], 4.0, 6.0, 0.6, 2.0)
    color = nodes.mix_color(tree, noise.outputs["Fac"], tuple(c * 0.5 for c in rgba[:3]) + (1.0,), rgba)
    return _bsdf(tree, color, Roughness=0.9, Normal=_bump(tree, noise.outputs["Fac"], 0.8, 0.02)).outputs[0]


def _sand(mat, tree, rgba, shade, engine):
    color, noise = _varied(tree, rgba, 0.15, 0.8)
    grain = _noise(tree, _object_coords(tree), 250.0, 2.0)
    return _bsdf(tree, color, Roughness=0.95, Normal=_bump(tree, grain.outputs["Fac"], 0.3, 0.005)).outputs[0]


def _grass(mat, tree, rgba, shade, engine):
    coords = _object_coords(tree)
    patches = _noise(tree, coords, 0.15, 3.0)
    tone = nodes.ramp(tree, patches.outputs["Fac"], [(0.35, (0.05, 0.13, 0.025, 1)), (0.5, rgba),
                                                     (0.7, (0.16, 0.2, 0.05, 1))])
    blades = _noise(tree, coords, 90.0, 4.0, 0.7)
    color = nodes.mix_color(tree, 0.25, tone.outputs[0], blades.outputs["Color"], blend="OVERLAY")
    return _bsdf(tree, color, Roughness=0.85, Sheen_Weight=0.3,
                 Normal=_bump(tree, blades.outputs["Fac"], 0.6, 0.02)).outputs[0]


def _plaster(mat, tree, rgba, shade, engine):
    color, noise = _varied(tree, rgba, 0.04, 2.0)
    fine = _noise(tree, _object_coords(tree), 80.0, 4.0)
    return _bsdf(tree, color, Roughness=0.9, Normal=_bump(tree, fine.outputs["Fac"], 0.1, 0.002)).outputs[0]


def _cloud(mat, tree, rgba, shade, engine):
    diffuse = _bsdf(tree, rgba, Roughness=1.0, Subsurface_Weight=1.0, Subsurface_Radius=(1.0, 1.0, 1.0),
                    Subsurface_Scale=2.0)
    return diffuse.outputs[0]


def _window(mat, tree, rgba, shade, engine):
    glass = _bsdf(tree, (0.03, 0.04, 0.05, 1.0), Roughness=0.05, Coat_Weight=1.0)
    glow = nodes.add(tree, "ShaderNodeEmission", Strength=float(shade.get("strength", 0.6)))
    glow.inputs["Color"].default_value = rgba
    add = nodes.add(tree, "ShaderNodeAddShader")
    nodes.link(tree, glass.outputs[0], add.inputs[0])
    nodes.link(tree, glow.outputs[0], add.inputs[1])
    return add.outputs[0]


def _facade(mat, tree, rgba, shade, engine):
    coords = _object_coords(tree)
    grid = nodes.add(tree, "ShaderNodeTexBrick", {"Mortar Size": 0.35, "Brick Width": 2.5, "Row Height": 3.2},
                     Scale=1.0, Bias=0.0, offset=0.0, squash=1.0)
    grid.inputs["Color1"].default_value = (0.05, 0.06, 0.07, 1.0)
    grid.inputs["Color2"].default_value = (0.3, 0.25, 0.15, 1.0)
    grid.inputs["Mortar"].default_value = rgba
    nodes.link(tree, coords, grid.inputs["Vector"])
    bsdf = _bsdf(tree, grid.outputs["Color"], Roughness=nodes.math(tree, "ADD", 0.1, nodes.math(
        tree, "MULTIPLY", grid.outputs["Fac"], 0.8)))
    return bsdf.outputs[0]


# ---- installed PBR textures (Poly Haven) ---------------------------------------------------------------------------

def _image(tree, path: str, non_color: bool, vector):
    import bpy

    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = bpy.data.images.load(path, check_existing=True)
    if non_color:
        node.image.colorspace_settings.name = "Non-Color"
    node.projection = "BOX"
    node.projection_blend = 0.2
    nodes.link(tree, vector, node.inputs["Vector"])
    return node


def _textured(tree, surface, texture: dict, root: str, shade: dict):
    """A Principled BSDF fed by the texture set (box-projected, about 1 m a tile), replacing the procedural one."""
    files = texture.get("files") or {}
    paths = {k: os.path.join(root, v) for k, v in files.items() if isinstance(v, str)}
    if "diffuse" not in paths or not os.path.isfile(paths["diffuse"]):
        return None
    vector = _object_coords(tree, float(shade.get("tile", 1.0)))
    bsdf = nodes.add(tree, "ShaderNodeBsdfPrincipled")
    nodes.link(tree, _image(tree, paths["diffuse"], False, vector).outputs["Color"], bsdf.inputs["Base Color"])
    if os.path.isfile(paths.get("rough", "")):
        nodes.link(tree, _image(tree, paths["rough"], True, vector).outputs["Color"], bsdf.inputs["Roughness"])
    if os.path.isfile(paths.get("normal", "")):
        normal = nodes.add(tree, "ShaderNodeNormalMap", Strength=1.0)
        nodes.link(tree, _image(tree, paths["normal"], True, vector).outputs["Color"], normal.inputs["Color"])
        nodes.link(tree, normal.outputs["Normal"], bsdf.inputs["Normal"])
    return bsdf.outputs[0]
