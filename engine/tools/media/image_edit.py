"""
Editing of existing images with ComfyUI.

  edit_image     edit guided by a description (the whole image or only an area)
                 - area: rectangle in percentages [left, top, right, bottom] -> feathered mask
                 - strength: 0.2 light retouch ... 0.9 almost a new image
                 - several variants with different seeds
  upscale_image  enlarges 4x with Real-ESRGAN (sharp details, suitable for printing)
"""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from engine.integrations.comfyui.workflows import build_image_edit_workflow, build_upscale_workflow, random_seed
from engine.core.i18n import msg
from engine.formats.photos import PhotoError
from engine.formats.photos.convert import png_for_tools
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media import photo_style
from engine.tools.media.generation import run_comfy_workflow
from engine.core.service_views import SettingsView

MASK_FEATHER_RATIO = 0.03      # feathering of the area's edges (fraction of the shorter side)
MAX_VARIANTS = 4
UPSCALE_MODEL = "RealESRGAN_x4plus.pth"


def build_region_mask(image_path: Path, region: list[float], target: Path) -> Path:
    """White mask (= to change) on the rectangle given in percentages, with feathered edges."""
    with Image.open(image_path) as image:
        width, height = image.size
    left, top, right, bottom = (max(0.0, min(100.0, float(v))) for v in region)
    if right <= left or bottom <= top:
        raise ValueError("invalid region: [left, top, right, bottom] in percentages are needed, with right>left and bottom>top")
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rectangle(
        [left / 100 * width, top / 100 * height, right / 100 * width, bottom / 100 * height], fill=255,
    )
    feather = max(2, int(min(width, height) * MASK_FEATHER_RATIO))
    mask.filter(ImageFilter.GaussianBlur(feather)).convert("RGB").save(target)
    return target


def build_painted_mask(image_path: Path, painted_mask: Path, target: Path) -> Path:
    """
    Mask drawn by the user with the brush (any size, light strokes = area to change):
    resized to the image, made black/white and feathered at the edges.
    """
    with Image.open(image_path) as image:
        size = image.size
    with Image.open(painted_mask) as painted:
        if painted.mode in ("RGBA", "LA"):                       # transparent background: the strokes are the opaque part
            mask = painted.getchannel("A")
        else:
            mask = painted.convert("L")
        mask = mask.resize(size).point(lambda value: 255 if value > 40 else 0)
    if mask.getbbox() is None:
        raise ValueError("the mask is empty: paint the area to change")
    feather = max(2, int(min(size) * MASK_FEATHER_RATIO))
    mask.filter(ImageFilter.GaussianBlur(feather)).convert("RGB").save(target)
    return target


def resolve_image(raw: str) -> Path:
    path = Path(os.path.expanduser(raw or "")).resolve()
    if not path.is_file():
        raise ValueError(f"image not found: {path}")
    return path


class EditImageTool(Tool):
    path_scope = "file_read"                       # path rules (deny on a folder) and the network-user guard
    path_arguments = ("path", "mask_path")
    paths_from_process_cwd = True                  # resolve_image: os.path.expanduser + resolve
    name = "edit_image"
    visual_output = "image"                     # looked at before it is told (loop/visual_check.py)
    visual_repair = True
    group = "media"
    description = (
        "EDITS an existing image according to a description IN ENGLISH of the desired result (e.g. 'same photo, "
        "sunset sky, warm light'). region (or mask_path) changes only an area: to remove / replace an object "
        "describe what must be there in its place. To find where an object is, first ask analyze_image for its "
        "position in percentages. The original is kept."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Image to edit"},
            "prompt": {"type": "string", "description": "Description in English of the result"},
            "strength": {"type": "number", "default": 0.55, "description": "0.2 light ... 0.9 strong (0.05-1, clamped)"},
            "region": {"type": "array", "items": {"type": "number"}, "description": "[left, top, right, bottom] in %"},
            "mask_path": {"type": "string", "description": "Painted mask (light = change), instead of region"},
            "variants": {"type": "integer", "default": 1, "description": "Versions, 1-4, clamped"},
        },
        "required": ["path", "prompt"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Edit the image {path}: {prompt}", path=arguments.get("path"), prompt=arguments.get("prompt"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            source = resolve_image(str(arguments.get("path", "")))
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        prompt = str(arguments.get("prompt", "")).strip()
        if not prompt:
            return ToolResult.failure("empty description")
        try:
            # the denoise of the workflow: outside (0, 1] ComfyUI refuses the job. Only a missing strength takes the
            # default: 0 is a request for the lightest change (0.05), not for the default 0.55
            raw_strength = arguments.get("strength")
            strength = max(0.05, min(float(0.55 if raw_strength in (None, "") else raw_strength), 1.0))
            variants = max(1, min(int(arguments.get("variants") or 1), MAX_VARIANTS))
        except (TypeError, ValueError):
            return ToolResult.failure("strength must be a number from 0.05 to 1 and variants a whole number")
        services: SettingsView = context.services
        config = services.settings.comfyui.image_model
        keep_unmasked = bool(getattr(services.settings.comfyui, "edit_keep_unmasked", False))
        # A photo edit (photo_style.py): photo words in the prompt, the photo preset's steps and pixels; else as before
        photo = await photo_style.plan_for(context, prompt, config, edit=True)
        megapixels = {}
        if photo is not None:
            prompt, config = photo.prompt, photo.config
            if photo.width and photo.height:
                megapixels = {"megapixels": round(photo.width * photo.height / 1_000_000, 2)}
        produced: list[Path] = []
        with tempfile.TemporaryDirectory(prefix="carlegid-edit-") as tmp:
            try:
                source = await asyncio.to_thread(png_for_tools, source, Path(tmp))   # PSD / RAW / EXR / HEIC -> PNG
            except (PhotoError, OSError, ValueError) as exc:
                return ToolResult.failure(f"image not readable: {exc}")
            uploads = {"11": source}
            mask_name = None
            if arguments.get("mask_path") or arguments.get("region"):
                try:
                    if arguments.get("mask_path"):
                        uploads["14"] = build_painted_mask(source, resolve_image(str(arguments["mask_path"])), Path(tmp) / "mask.png")
                    else:
                        uploads["14"] = build_region_mask(source, list(arguments["region"])[:4], Path(tmp) / "mask.png")
                except (ValueError, TypeError, OSError) as exc:
                    return ToolResult.failure(str(exc))
                mask_name = "placeholder"
            # comfyui.edit_keep_unmasked (on by default since F066's GPU runs): outside the area, the picture's own pixels
            keep = {"keep_unmasked": True} if mask_name and keep_unmasked else {}
            for number in range(variants):
                if variants > 1:
                    await context.status(msg("Image editing: version {number}/{total}", number=number + 1, total=variants))
                workflow = build_image_edit_workflow(config, prompt, "placeholder", strength, mask_name,
                                                     seed=random_seed(), **megapixels, **keep)
                produced += await run_comfy_workflow(context, workflow, uploads=uploads)
        if not produced:
            return ToolResult.failure("ComfyUI produced no images")
        if photo is not None:
            photo_style.record_files(context, produced, photo)
            return ToolResult(f"Image edited ({photo.note()}): " + ", ".join(str(p) for p in produced), files=produced)
        return ToolResult("Image edited: " + ", ".join(str(p) for p in produced), files=produced)


class UpscaleImageTool(Tool):
    path_scope = "file_read"
    paths_from_process_cwd = True
    name = "upscale_image"
    group = "media"
    description = "Enlarges an image 4x (Real-ESRGAN, ComfyUI): sharper, for printing."
    input_schema = {"type": "object", "properties": {"path": {"type": "string", "description": "Image"}},
                    "required": ["path"]}
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        try:
            source = resolve_image(str(arguments.get("path", "")))
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        with tempfile.TemporaryDirectory(prefix="carlegid-upscale-") as tmp:
            try:
                source = await asyncio.to_thread(png_for_tools, source, Path(tmp))   # PSD / RAW / EXR / HEIC -> PNG
            except (PhotoError, OSError, ValueError) as exc:
                return ToolResult.failure(f"image not readable: {exc}")
            files = await run_comfy_workflow(context, build_upscale_workflow("placeholder", UPSCALE_MODEL),
                                             uploads={"1": source})
        if not files:
            return ToolResult.failure("upscaling failed")
        with Image.open(files[0]) as result:
            size = f"{result.width}x{result.height}"
        return ToolResult(f"Image upscaled ({size}): {files[0]}", files=files)
