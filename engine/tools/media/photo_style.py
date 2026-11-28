"""
A photo, made as a photo: the one helper every image path calls (generate_image with or without reference images,
the picture of the person herself, the first frame of a video of her, edit_image, POST /v1/images/generations).

  request_of(context)              the person's request of the turn ("" = none: an API call, a direct tool call)
  plan(request, prompt, config, ...)   a PhotoPlan when a photo is asked (photo_intent.wants_photo), else None: the
                                   caller then builds exactly what it built before (byte-identical)
  plan_for(context, ...)           the same, with the GPU's memory measured once and comfyui.photo_preset read
  PhotoPlan.config                 the model section with the preset's steps (the graphs read "steps" from it)
  PhotoPlan.record / .note()       what the image's record keeps: the preset, steps, size and model

The prompt becomes a photo prompt (photo_prompt.py), the steps and size come from the photo preset
(engine/integrations/comfyui/photo_preset.py), a size the person asked for is kept.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from engine.integrations.comfyui import photo_preset
from engine.tools.media.photo_intent import wants_photo
from engine.tools.media.photo_prompt import photo_prompt

logger = logging.getLogger(__name__)
_VRAM: dict[str, int | None] = {}


@dataclass(frozen=True)
class PhotoPlan:
    prompt: str
    preset: photo_preset.Preset
    width: int | None
    height: int | None
    model: str
    base: dict = field(default_factory=dict, repr=False)

    @property
    def config(self) -> dict:
        """The model section with the preset's steps (unchanged when the preset keeps the section's own)."""
        return {**self.base, "steps": self.preset.steps} if self.preset.steps else dict(self.base)

    @property
    def steps(self) -> int | None:
        return self.preset.steps or _int(self.base.get("steps"))

    @property
    def record(self) -> dict:
        return {"photo_preset": self.preset.name, "steps": self.steps, "width": self.width or _int(self.base.get("width")),
                "height": self.height or _int(self.base.get("height")), "model": self.model}

    def note(self) -> str:
        found = self.record
        size = f"{found['width']}x{found['height']}" if found["width"] and found["height"] else "the model's size"
        return (f"photo preset {found['photo_preset']}: {found['steps'] or 'default'} steps, {size}, "
                f"model {found['model']}")


def _int(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def request_of(context: Any) -> str:
    return str(getattr(getattr(context, "delegation", None), "request_text", "") or "")


def plan(request: str, prompt: str, config: dict, *, of_self: bool = False, vram_mb: int | None = None,
         override: dict | None = None, width: int | None = None, height: int | None = None,
         edit: bool = False) -> PhotoPlan | None:
    """The photo plan of one generation, None when no photo is asked (see the module docstring)."""
    if not wants_photo(request, prompt, of_self):
        return None
    preset = photo_preset.choose(config or {}, vram_mb, override)
    chosen_width, chosen_height = preset.size(width, height)
    return PhotoPlan(photo_prompt(prompt, edit=edit, person=of_self), preset, chosen_width, chosen_height,
                     str((config or {}).get("unet") or (config or {}).get("checkpoint") or ""), dict(config or {}))


async def gpu_memory_mb() -> int | None:
    """The GPU's total memory in MB, measured once (None = no NVIDIA GPU or no answer)."""
    if "total" not in _VRAM:
        try:
            from engine.llm.residency.gpu_memory import query_gpu_memory

            found = await query_gpu_memory()
            _VRAM["total"] = int(found.total_mb) if found.available and found.total_mb else None
        except Exception as exc:                      # the preset falls back to the section's own size
            logger.debug("GPU memory not read for the photo preset: %s", exc)
            _VRAM["total"] = None
    return _VRAM["total"]


def preset_override(settings: Any) -> dict:
    return dict(getattr(getattr(settings, "comfyui", None), "photo_preset", None) or {})


async def plan_for(context: Any, prompt: str, config: dict, *, request: str | None = None, of_self: bool = False,
                   width: int | None = None, height: int | None = None, edit: bool = False) -> PhotoPlan | None:
    """plan() for a tool call: the turn's request, the GPU measured, the settings' override."""
    asked = request_of(context) if request is None else request
    if not wants_photo(asked, prompt, of_self):
        return None
    services = getattr(context, "services", None)
    vram = await gpu_memory_mb() if photo_preset.measured(config or {}) else None   # no preset: nothing to measure
    return plan(asked, prompt, config, of_self=of_self, vram_mb=vram,
                override=preset_override(getattr(services, "settings", None)), width=width, height=height, edit=edit)


def record_files(context: Any, files: list, found: PhotoPlan) -> None:
    """The plan in each file's record (its description in the chat's file store): what made the picture."""
    store = getattr(getattr(context, "services", None), "files", None)
    conversation = getattr(context, "conversation_id", None)
    if store is None or not conversation:
        return
    for path in files:
        try:
            info = store.register(conversation, path, origin="generated")
            if not info.get("description"):
                store.set_description(info["id"], found.note())
        except Exception as exc:                      # the picture is delivered all the same
            logger.debug("Photo preset not recorded for %s: %s", path, exc)


__all__ = ["PhotoPlan", "gpu_memory_mb", "plan", "plan_for", "preset_override", "record_files", "request_of"]
