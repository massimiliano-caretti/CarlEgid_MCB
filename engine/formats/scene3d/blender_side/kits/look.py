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


def _cycles(scene, quality: str, samples: int, device: str, threads: int, transmission: bool = False) -> str:
    import bpy

    cycles = scene.cycles
    cycles.samples = samples
    cycles.use_adaptive_sampling = True
    cycles.adaptive_threshold = 0.04 if quality == "preview" else 0.02
    cycles.use_denoising = True
    cycles.denoiser = "OPENIMAGEDENOISE"
    fast = quality != "high"                      # accurate denoising cost 1.7 s of a 4.6 s frame on the CPU
    cycles.denoising_prefilter = "FAST" if fast else "ACCURATE"
    cycles.denoising_quality = "FAST" if fast else "HIGH"
    cycles.max_bounces, cycles.diffuse_bounces, cycles.glossy_bounces = 6, 2, 2
    cycles.transparent_max_bounces, cycles.transmission_bounces = 8, 2
    if transmission:                       # glass wall, water, glass wall again, and back out
        cycles.max_bounces, cycles.transmission_bounces = 10, 8
    cycles.caustics_reflective = cycles.caustics_refractive = False
    chosen = "CPU"
    if device == "GPU":
        try:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            for kind in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
                try:
                    prefs.compute_device_type = kind
                except TypeError:
                    continue
                prefs.get_devices()
                if any(d.type == kind for d in prefs.devices):
                    for d in prefs.devices:
                        d.use = d.type == kind
                    chosen = "GPU"
                    break
        except (KeyError, AttributeError):
            chosen = "CPU"
    cycles.device = chosen
    if threads > 0:
        scene.render.threads_mode = "FIXED"
        scene.render.threads = threads
    return chosen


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
        samples = int(render.get("samples") or CYCLES_SAMPLES.get(quality, 64))
        scene.render.engine = "CYCLES"
        device = _cycles(scene, quality, samples, str(render.get("device", "CPU")), int(render.get("threads") or 0),
                         bool(params.get("transmission")))
    else:
        samples = int(render.get("samples") or EEVEE_SAMPLES.get(quality, 32))
        scene.render.engine = "BLENDER_EEVEE"
        _eevee(scene, quality, samples, render)
        device = "GPU"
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
    ctx.progress(f"look: {scene.render.engine} {device}, {samples} samples, motion blur {'on' if blur else 'off'}")
    return {"objects": [], "engine": scene.render.engine, "device": device, "samples": samples, "notes": notes}
