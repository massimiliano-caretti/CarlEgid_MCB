"""
Which renderer draws a 3D scene (pure Python, deterministic): EEVEE on the GPU for most scenes; Cycles on the GPU
where light must really pass through things (glass, water: refraction, the fish seen through the bowl, caustics) or
where the person asked for high quality; Cycles on the CPU where no GPU can be used. A preview stays on EEVEE.

    transmissive(steps) -> bool                     glass or water: an object, a container holding water, a lake
    choose(steps, quality, wanted="auto", gpu=True) -> Choice(engine, device, reason)
    min_free_mb(choice) -> int                      the free GPU memory a GPU render needs before it starts

`wanted` is scene3d.render: "auto" (this choice), "eevee" (always EEVEE on the GPU) or "cycles" (Cycles on the CPU,
the owner's explicit choice, as before). Cycles' sample and bounce budget per quality is the look kit's
(blender_side/kits/look.py, CYCLES_GPU); the measured cost per frame is in docs/SCENE3D.md.
"""

from __future__ import annotations

from dataclasses import dataclass

TRANSMISSIVE = ("glass", "water")
# Free VRAM (MiB) a GPU job needs before it starts. EEVEE 1280x720 peaks at about 1.2 GB (below it renders black);
# Cycles on the GPU with the denoiser on the GPU peaked at 1.9 GB for the goldfish bowl in a dressed room at
# 1280x720 (docs/SCENE3D.md); with less free it runs out of memory, and EEVEE draws the scene instead
MIN_FREE_MB = {"eevee": 1400, "cycles": 2200}
REASONS = ("high quality: rendered with Cycles", "glass and water: rendered with Cycles")


@dataclass(frozen=True)
class Choice:
    engine: str            # "eevee" | "cycles"
    device: str            # "GPU" | "CPU"
    reason: str = ""       # why, for the result's notes ("" for the usual EEVEE)


def transmissive(steps: list[dict]) -> bool:
    """Whether the scene's objects hold glass or water (a fishbowl's wall, its water, a glass vase), or its landscape
    a lake or a river."""
    for step in steps:
        params = step.get("params") or {}
        if step.get("kit") == "landscape" and (params.get("pools") or params.get("streams")):
            return True
        if step.get("kit") != "objects":
            continue
        for obj in (step.get("params") or {}).get("objects") or []:
            if obj.get("material") in TRANSMISSIVE or obj.get("water"):
                return True
    return False


def choose(steps: list[dict], quality: str, wanted: str = "auto", gpu: bool = True) -> Choice:
    """The renderer of a scene (see the module docstring)."""
    wanted = (wanted or "auto").lower()
    if wanted == "cycles":
        return Choice("cycles", "CPU", "")
    if not gpu:
        return Choice("cycles", "CPU", "no GPU device here: rendered with Cycles on the CPU (slower)")
    if wanted == "eevee" or quality == "preview":
        return Choice("eevee", "GPU")
    if quality == "high":
        return Choice("cycles", "GPU", "high quality: rendered with Cycles on the GPU (path tracing)")
    if transmissive(steps):
        return Choice("cycles", "GPU", "glass and water: rendered with Cycles on the GPU for real refraction")
    return Choice("eevee", "GPU")


def min_free_mb(choice: Choice) -> int:
    """The free GPU memory (MiB) the choice needs before a GPU job starts; 0 on the CPU."""
    return MIN_FREE_MB.get(choice.engine, 0) if choice.device == "GPU" else 0
