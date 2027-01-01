"""
Look: the render engine and the picture's finish, by quality.

EEVEE (the GPU): temporal samples, ray-traced reflections and fast global illumination from "standard" up, soft
shadows, motion blur, a gentle bloom in the compositor. Cycles (the CPU fallback when the GPU cannot be used, or when
asked): adaptive samples with OpenImageDenoise, few bounces (an outdoor scene needs no more). Both: AgX colour
management with a medium-high contrast look, the exposure of the time of day.

The engine comes from the plan's render settings (ctx.results["_render"]: engine eevee|cycles, device, samples,
threads); params may override the exposure.

params: {"exposure": 0.0, "bloom": true, "transmission": true (glass and water in the scene: Cycles gets the
         bounces light needs to cross a glass wall, the water and the glass again)}
A composed scene's lighting kit may set the exposure (ctx.results["lighting"]["exposure"]: a room, space).
result: {"engine": "BLENDER_EEVEE", "device": "GPU", "samples": 32}
"""

from __future__ import annotations

KIT = "look"
ORDER = 85

EEVEE_SAMPLES = {"preview": 8, "standard": 16, "high": 32}
# Cycles on the CPU (measured, 960x540, 20 threads): 24 samples + accurate denoising 8.1 s a frame, 8 samples + fast
# denoising 3.0 s with the same look after OpenImageDenoise; the bounces and the fast GI changed nothing measurable
CYCLES_SAMPLES = {"preview": 8, "standard": 12, "high": 32}
# Cycles on the GPU (glass and water, or high quality): the samples, the noise threshold of adaptive sampling, the
# light paths a bowl needs (glass, water, glass again, out) and the indirect clamp that keeps caustic fireflies out.
# Measured at 1280x720 on an RTX 3070 Laptop (goldfish bowl in a dressed room): the cost is linear in the samples,
# about 0.09 s each, and after OpenImageDenoise with albedo and normals 16 samples look the same as 128
# (16: 1.7 s a frame, 32: 3.1 s, 128: 11 s; EEVEE 0.48 s). Motion blur and refractive caustics cost nothing measurable
# Landscapes are lit by the open sky: after two diffuse bounces the light is already right, and the lake needs only its
# reflection and one refraction into the shallows. Capping the paths keeps thousands of instanced leaves cheap.
OUTDOOR = {"bounces": 6, "diffuse": 2, "glossy": 2, "transmission": 4, "transparent": 4}
CYCLES_GPU = {
    "preview": {"samples": 12, "threshold": 0.08, "min_samples": 4, "bounces": 10, "transmission": 8, "clamp": 8.0},
    "standard": {"samples": 16, "threshold": 0.05, "min_samples": 8, "bounces": 12, "transmission": 10,
                 "clamp": 10.0},
    "high": {"samples": 64, "threshold": 0.02, "min_samples": 16, "bounces": 16, "transmission": 12,
             "clamp": 16.0},
}
EXPOSURE = {"morning": 0.0, "noon": -0.2, "afternoon": -0.1, "sunset": 0.3, "night": 1.0}


def _eevee(scene, quality: str, samples: int, render: dict) -> None:
    eevee = scene.eevee
    eevee.taa_render_samples = samples
    eevee.use_shadows = True
    eevee.shadow_ray_count = 1 if quality == "preview" else 2
    eevee.shadow_step_count = 4 if quality == "preview" else 8
    eevee.shadow_resolution_scale = 0.5 if quality == "preview" else 1.0
    # Screen-space ray tracing at half resolution: the sea's reflections need it (without it the water reflects only
    # the world probe and reads flat). Its cost is part of the per-frame times in docs/SCENE3D.md; plan["render"]
    # ["raytracing"] = false turns it off
    eevee.use_raytracing = bool(render.get("raytracing", True))
    eevee.ray_tracing_method = "SCREEN"
    eevee.ray_tracing_options.resolution_scale = "2" if quality != "high" else "1"
    eevee.ray_tracing_options.use_denoise = True
    eevee.use_fast_gi = bool(render.get("fast_gi", quality != "preview"))
    eevee.fast_gi_method = "GLOBAL_ILLUMINATION"
    eevee.fast_gi_resolution = "2"
    eevee.use_volumetric_shadows = False


def _gpu_devices(kind_order=("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL")) -> str:
    """Turns on the first GPU backend Blender finds (OptiX first on NVIDIA); returns it, "" when there is none."""
    import bpy

    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
    except (KeyError, AttributeError):
        return ""
    for kind in kind_order:
        try:
            prefs.compute_device_type = kind
        except TypeError:
            continue
        prefs.get_devices()
        if any(d.type == kind for d in prefs.devices):
            for d in prefs.devices:
                d.use = d.type == kind
            return kind
    return ""


def _outdoor(cycles) -> None:
    """The light paths of an open landscape (OUTDOOR): sky light needs few bounces, leaves and water stay cheap."""
    cycles.max_bounces, cycles.diffuse_bounces = OUTDOOR["bounces"], OUTDOOR["diffuse"]
    cycles.glossy_bounces, cycles.transmission_bounces = OUTDOOR["glossy"], OUTDOOR["transmission"]
    cycles.transparent_max_bounces, cycles.volume_bounces = OUTDOOR["transparent"], 0
    cycles.caustics_refractive = False


def _cycles(scene, quality: str, samples: int, device: str, threads: int, transmission: bool = False,
            gpu_denoise: bool = True, caustics: bool = True, outdoor: bool = False) -> tuple[str, str]:
    """Cycles on the CPU (the fallback) or on the GPU (glass and water, high quality: CYCLES_GPU): (device, backend)."""
    cycles = scene.cycles
    backend = _gpu_devices() if device == "GPU" else ""
    cycles.device = "GPU" if backend else "CPU"
    cycles.use_adaptive_sampling = True
    cycles.use_denoising = True
    cycles.denoiser = "OPENIMAGEDENOISE"
    cycles.use_light_tree = True
    cycles.caustics_reflective = cycles.caustics_refractive = False
    if backend:
        budget = CYCLES_GPU.get(quality, CYCLES_GPU["standard"])
        cycles.samples = samples
        cycles.adaptive_threshold = budget["threshold"]
        cycles.adaptive_min_samples = budget["min_samples"]
        cycles.max_bounces, cycles.diffuse_bounces, cycles.glossy_bounces = budget["bounces"], 3, 4
        cycles.transmission_bounces, cycles.transparent_max_bounces = budget["transmission"], 8
        cycles.volume_bounces = 0
        # refraction through the bowl lights the table (soft caustics); fireflies are clamped and blurred
        cycles.caustics_refractive = transmission and bool(caustics)
        cycles.blur_glossy = 1.0
        cycles.sample_clamp_direct, cycles.sample_clamp_indirect = 0.0, budget["clamp"]
        cycles.denoising_use_gpu = bool(gpu_denoise)
        cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
        cycles.denoising_prefilter = "ACCURATE"
        cycles.denoising_quality = "HIGH" if quality == "high" else "BALANCED"
        scene.render.use_persistent_data = True           # the still room is synced and built once, not every frame
        if outdoor:
            _outdoor(cycles)
        return "GPU", backend
    cycles.samples = samples
    cycles.adaptive_threshold = 0.04 if quality == "preview" else 0.02
    fast = quality != "high"                      # accurate denoising cost 1.7 s of a 4.6 s frame on the CPU
    cycles.denoising_prefilter = "FAST" if fast else "ACCURATE"
    cycles.denoising_quality = "FAST" if fast else "HIGH"
    cycles.max_bounces, cycles.diffuse_bounces, cycles.glossy_bounces = 6, 2, 2
    cycles.transparent_max_bounces, cycles.transmission_bounces = 8, 2
    if transmission:                       # glass wall, water, glass wall again, and back out
        cycles.max_bounces, cycles.transmission_bounces = 10, 8
    if outdoor:
        _outdoor(cycles)
    if threads > 0:
        scene.render.threads_mode = "FIXED"
        scene.render.threads = threads
    return "CPU", ""


def _fast_denoise(scene) -> None:
    """The faster denoiser (the pace's choice when time is short: engine/formats/scene3d/pacing.py)."""
    scene.cycles.denoising_prefilter = "FAST"
    scene.cycles.denoising_quality = "FAST"


def pace(scene, quality: str, control: dict, render: dict) -> None:
    """
    The engine's plan for the frames left (control.json, engine/formats/scene3d/pacing.py): EEVEE instead of
    Cycles, the samples, the render scale (scaled up on encode), the faster denoiser. Applied between two chunks.
    """
    if control.get("engine") == "eevee" and scene.render.engine != "BLENDER_EEVEE":
        scene.render.use_persistent_data = False             # Cycles' kept scene freed before EEVEE starts
        scene.render.engine = "BLENDER_EEVEE"
        _eevee(scene, quality, int(control.get("samples") or EEVEE_SAMPLES.get(quality, 16)), render)
    samples = int(control.get("samples") or 0)
    if samples > 0:
        if scene.render.engine == "BLENDER_EEVEE":
            scene.eevee.taa_render_samples = samples
        else:
            scene.cycles.samples = samples
    scene.render.resolution_percentage = max(10, min(100, int(control.get("scale") or 100)))
    if control.get("denoise") == "fast" and scene.render.engine == "CYCLES":
        _fast_denoise(scene)


def _bloom(scene, strength: float) -> bool:
    """A soft bloom on the brightest highlights (sun glints on the sea); False when the compositor refused it."""
    import bpy

    try:
        tree = bpy.data.node_groups.new("Scene3D Finish", "CompositorNodeTree")
        tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        layers = tree.nodes.new("CompositorNodeRLayers")
        glare = tree.nodes.new("CompositorNodeGlare")
        glare.inputs["Type"].default_value = "Bloom"
        glare.inputs["Quality"].default_value = "Medium"
        glare.inputs["Threshold"].default_value = 1.2
        glare.inputs["Strength"].default_value = strength
        glare.inputs["Size"].default_value = 0.6
        output = tree.nodes.new("NodeGroupOutput")
        tree.links.new(layers.outputs["Image"], glare.inputs["Image"])
        tree.links.new(glare.outputs["Image"], output.inputs[0])
        scene.compositing_node_group = tree
        scene.render.use_compositing = True
        return True
    except (KeyError, TypeError, AttributeError, RuntimeError):
        return False


def build(ctx, params: dict) -> dict:
    import bpy

    scene = bpy.context.scene
    render = dict(ctx.results.get("_render") or {})
    engine = str(render.get("engine", "eevee"))
    quality = ctx.quality
    notes = []
    if engine == "cycles":
        table = CYCLES_GPU if render.get("device") == "GPU" else None
        default = table.get(quality, table["standard"])["samples"] if table else CYCLES_SAMPLES.get(quality, 64)
        samples = int(render.get("samples") or default)
        scene.render.engine = "CYCLES"
        device, backend = _cycles(scene, quality, samples, str(render.get("device", "CPU")),
                                  int(render.get("threads") or 0), bool(params.get("transmission")),
                                  bool(render.get("gpu_denoise", True)), bool(render.get("caustics", True)),
                                  bool(params.get("outdoor")))
        if render.get("denoise") == "fast":
            _fast_denoise(scene)
    else:
        samples = int(render.get("samples") or EEVEE_SAMPLES.get(quality, 32))
        scene.render.engine = "BLENDER_EEVEE"
        _eevee(scene, quality, samples, render)
        device, backend = "GPU", ""
    scene.render.film_transparent = False
    scene.render.filter_size = 1.5
    blur = quality != "preview" and render.get("motion_blur", True)
    scene.render.use_motion_blur = bool(blur)
    scene.render.motion_blur_shutter = 0.5
    view = scene.view_settings
    view.view_transform = "AgX"
    view.look = "AgX - Medium High Contrast"
    time_of_day = (ctx.results.get("sky") or {}).get("time_of_day", "afternoon")
    lighting = (ctx.results.get("lighting") or {}).get("exposure")
    default = EXPOSURE.get(time_of_day, 0.0) if lighting is None else float(lighting)
    view.exposure = float(params.get("exposure", default))
    scene.display_settings.display_device = "sRGB"
    scene.sequencer_colorspace_settings.name = "sRGB"
    if params.get("bloom", True) and quality != "preview":
        if not _bloom(scene, 0.35 if time_of_day != "sunset" else 0.6):
            notes.append("bloom not available in this Blender")
    where = f"{device} {backend}".strip()
    ctx.progress(f"look: {scene.render.engine} {where}, {samples} samples, motion blur {'on' if blur else 'off'}")
    return {"objects": [], "engine": scene.render.engine, "device": device, "samples": samples, "notes": notes}
