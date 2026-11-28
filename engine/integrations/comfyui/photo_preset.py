"""
The photo preset: the sampling steps and the size of a photo, the best this computer's GPU allows (the owner,
2026-11-25), chosen by measurement on the approved FLUX 3 Klein piano test (seed 42, the same prompt), recorded in
data/CARLEGID_SYSTEM/media/photo_preset_bench/2026-11-25/README.md.

  choose(config, vram_mb, override)   the Preset for a photo made with `config` (comfyui.image_model or
                                      reference_model) on a GPU of vram_mb MB (None = unknown)

Only a FLUX 3 model has measured presets (TIERS, by the GPU's total memory, the largest first): a smaller card gets a
smaller picture and the same steps, so it stays fast without moving more of the model out of the GPU. Another model,
or an unknown GPU, keeps the section's own steps and size: only the prompt becomes a photo prompt (preset "photo").
comfyui.photo_preset overrides the chosen values ({steps, width, height}); {enabled: false} switches the preset off
(the section's own steps and size; the photo prompt stays).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.integrations.comfyui import flux3


@dataclass(frozen=True)
class Preset:
    name: str
    steps: int | None          # None = the section's own
    width: int | None
    height: int | None

    def size(self, width: int | None, height: int | None) -> tuple[int | None, int | None]:
        """The size of the picture: the one asked when the person asked for one, else the preset's."""
        return (width, height) if (width or height) else (self.width, self.height)


# (least GPU memory in MB, preset): measured on an 8 GB RTX 3070 Laptop GPU (FLUX 3 Klein Q8_0 GGUF, 2026-11-25)
TIERS = (
    (7500, Preset("photo-flux3-8gb", 20, 1024, 1024)),
    (5500, Preset("photo-flux3-6gb", 20, 896, 896)),
    (0, Preset("photo-flux3-small", 20, 768, 768)),
)
PLAIN = Preset("photo", None, None, None)


def measured(config: dict[str, Any]) -> bool:
    """The model has measured presets (a FLUX 3 model): only then the GPU's memory chooses one."""
    return flux3.is_flux3(config)


def choose(config: dict[str, Any], vram_mb: int | None, override: dict[str, Any] | None = None) -> Preset:
    """The photo preset for this model and GPU (see the module docstring)."""
    override = dict(override or {})
    if override.get("enabled") is False:
        return PLAIN
    found = PLAIN
    if measured(config) and vram_mb:
        found = next(preset for least, preset in TIERS if vram_mb >= least)
    values = {key: _positive(override.get(key)) for key in ("steps", "width", "height")}
    if not any(values.values()):
        return found
    return Preset(str(override.get("name") or f"{found.name}+settings"),
                  values["steps"] or found.steps, values["width"] or found.width, values["height"] or found.height)


def _positive(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


__all__ = ["PLAIN", "TIERS", "Preset", "choose", "measured"]
