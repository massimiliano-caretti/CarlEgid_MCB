"""
POST /v1/images/edits (item C3 of docs/research/2026-12-07-colibri-compared.md), OpenAI API spec 2.3.0
(v1_shapes.py): the edit_image tool's own path (engine/tools/media/image_edit.py, the ComfyUI edit workflow of
comfyui.image_model), called through invoke_tool like the painted edit of the interface (strict arguments, path
rules, one audit row), with the rules of /v1/images/generations (images.py): the /v1 key check (multipart only
without an Origin header), a project or collection key refused (agent only), one heavy request at a time for a
network user's key, and every picture first waits for the chat turns in progress (gpu_admission.before_generation),
then queues on GpuCoordinator.exclusive: an API client never takes the VRAM from a live chat.

  multipart/form-data {image (one PNG / JPEG / WebP file; "image[]" with one file is the same), mask (optional: a PNG
  with an alpha channel and the image's width and height, its transparent pixels are the area to edit), prompt,
  n (1-MAX_IMAGES), size ("auto" | "<w>x<h>", each side 256-1536: the result is resized to it; "auto" keeps the
  edit's own size), response_format ("b64_json", the default, | "url": a data: URL, as generations),
  output_format (png | jpeg | webp), model / quality / input_fidelity / background (auto | opaque) / user
  (accepted, the configured model edits)}
  -> {created, data: [{b64_json | url}], output_format, size}

The edit model takes one picture: two or more images answer 400. Each file is at most MAX_FILE_BYTES (413, as the
input_reference of /v1/videos) and MAX_PIXELS pixels. OpenAI's mask (transparent = edit) becomes the tool's painted
mask (white = edit). The uploads are copied to a temporary folder of the "v1-images" workspace and removed after the
request; the edited pictures stay where generations keeps its own. No backend able to edit (the media feature off,
no image model, ComfyUI not starting) answers 503; nothing is ever downloaded here.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import tempfile
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from engine.api.compat import images
from engine.api.compat.common import check_api_key, check_raw_model_access
from engine.api.compat.gpu_admission import before_generation, caller_access
from engine.api.compat.v1_shapes import error, invalid, refusal, unavailable
from engine.api.dependencies import get_services, read_upload
from engine.api.disconnect import answer_unless_disconnected
from engine.api.network_limits import heavy_slot
from engine.core.service_views import CompatMedia

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["OpenAI compatibility"])

MAX_FILE_BYTES = 25 * 1024 * 1024          # as /v1/videos' input_reference
MAX_PIXELS = 40_000_000                    # a 40 MP photo; the edit itself works near 1 MP
MAX_FORM_FILES = 17                        # OpenAI's 16 images and a mask: more is a malformed request
IMAGE_FORMATS = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}
TEXT_FIELDS = ("prompt", "model", "n", "size", "response_format", "output_format", "quality", "input_fidelity",
               "background", "user", "stream")
EDIT_FORM = {"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
    "type": "object", "required": ["image", "prompt"], "properties": {
        "image": {"type": "string", "format": "binary"},
        "mask": {"type": "string", "format": "binary",
                 "description": "PNG with an alpha channel, the image's size: transparent = the area to edit"},
        "prompt": {"type": "string"}, "model": {"type": "string"},
        "n": {"type": "integer", "minimum": 1, "maximum": images.MAX_IMAGES},
        "size": {"type": "string", "description": "auto or <width>x<height>, each side 256-1536"},
        "response_format": {"type": "string", "enum": ["b64_json", "url"], "default": "b64_json"},
        "output_format": {"type": "string", "enum": list(images.FORMATS), "default": "png"},
        "user": {"type": "string"}}}}}}}


class EditFailed(Exception):
    """The edit tool answered with an error (its message, without the "ERROR: " prefix)."""


# ---------------------------------------------------------------------------
# The uploads
# ---------------------------------------------------------------------------

def _has_alpha(picture) -> bool:
    return picture.mode in ("RGBA", "LA", "PA", "RGBa", "La") or (picture.mode == "P" and "transparency" in picture.info)


def inspect_image(data: bytes) -> tuple[str, tuple[int, int]] | str:
    """(Pillow's format, (width, height)) of a whole, readable PNG / JPEG / WebP; else the reason it is refused."""
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as picture:
            if picture.format not in IMAGE_FORMATS:
                return "image must be a PNG, JPEG or WebP file"
            if picture.width * picture.height > MAX_PIXELS:
                return f"image is larger than {MAX_PIXELS // 1_000_000} megapixels"
            picture.load()                                 # a truncated file is refused here, not in ComfyUI
            return picture.format, picture.size
    except (UnidentifiedImageError, Image.DecompressionBombError):
        return "image must be a PNG, JPEG or WebP file"
    except (OSError, ValueError, SyntaxError) as exc:
        return f"image is not readable: {exc}"


def edit_area(data: bytes, size: tuple[int, int], target: Path) -> str | None:
    """
    OpenAI's mask as the tool's painted mask: a white pixel where the mask is transparent (alpha < 128), black
    elsewhere, saved at `target`. The reason it is refused, else None.
    """
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as mask:
            if mask.format != "PNG":
                return "mask must be a PNG file"
            if mask.size != size:
                return f"mask must have the image's width and height ({size[0]}x{size[1]})"
            if not _has_alpha(mask):
                return "mask must have an alpha channel: its transparent pixels are the area to edit"
            alpha = mask.convert("RGBA").getchannel("A")
    except (UnidentifiedImageError, Image.DecompressionBombError):
        return "mask must be a PNG file"
    except (OSError, ValueError, SyntaxError) as exc:
        return f"mask is not readable: {exc}"
    area = alpha.point(lambda value: 255 if value < 128 else 0)
    if area.getbbox() is None:
        return "mask has no transparent pixels: there is nothing to edit"
    area.save(target, format="PNG")
    return None


def _uploads(form) -> tuple[list, object] | str:
    """The image files and the mask of the form; the reason when one of them is not a file."""
    pictures = [item for key in ("image", "image[]") for item in form.getlist(key)]
    if not pictures:
        return "image is required"
    if any(isinstance(item, str) for item in pictures):
        return "image must be an uploaded file (multipart/form-data), not text"
    mask = form.get("mask")
    if isinstance(mask, str) and mask:
        return "mask must be an uploaded PNG file, not text"
    return pictures, mask or None


def _fields(form) -> dict | JSONResponse:
    """The text fields, checked: {prompt, n, size, response_format, output_format, model}."""
    fields = {name: form.get(name) for name in TEXT_FIELDS}
    for name, value in fields.items():
        if value is not None and not isinstance(value, str):
            return invalid(f"{name} must be a text field", name)
    prompt = fields["prompt"]
    if not prompt or not prompt.strip():
        return invalid("prompt is required", "prompt")
    if len(prompt) > images.MAX_PROMPT_CHARS:
        return invalid(f"prompt is longer than {images.MAX_PROMPT_CHARS} characters", "prompt")
    try:
        count = int(fields["n"] or 1)
    except ValueError:
        count = 0
    if not 1 <= count <= images.MAX_IMAGES:
        return invalid(f"n must be between 1 and {images.MAX_IMAGES}", "n")
    size = images.parse_size(fields["size"])
    if size is None:
        return invalid("size must be auto or <width>x<height>", "size")
    reply_as = fields["response_format"] or "b64_json"
    if reply_as not in ("b64_json", "url"):
        return invalid("response_format must be b64_json or url", "response_format")
    output_format = fields["output_format"] or "png"
    if output_format not in images.FORMATS:
        return invalid("output_format must be png, jpeg or webp", "output_format")
    if (fields["background"] or "auto") not in ("auto", "opaque"):
        return invalid("background must be auto or opaque: this CarlEgid does not make transparent pictures",
                       "background")
    if (fields["stream"] or "false").strip().lower() not in ("false", "0"):
        return invalid("stream is not offered by this endpoint", "stream")
    return {"prompt": prompt, "n": count, "size": size, "response_format": reply_as, "output_format": output_format,
            "model": fields["model"] or ""}


# ---------------------------------------------------------------------------
# The edit
# ---------------------------------------------------------------------------

def _resized(path: Path, output_format: str, size: tuple[int | None, int | None]) -> bytes:
    """The picture in the asked format, at the asked size when one was given."""
    if size[0] is None or size[1] is None:
        return images.picture_bytes(path, output_format)
    from PIL import Image

    with Image.open(path) as picture:
        picture = picture.resize((size[0], size[1]), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        (picture.convert("RGB") if output_format == "jpeg" else picture).save(buffer, format=output_format.upper())
        return buffer.getvalue()


def _size_of(data: bytes) -> str:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as picture:
        return f"{picture.width}x{picture.height}"


async def edit(services: CompatMedia, source: Path, mask: Path | None, prompt: str, count: int) -> list[Path]:
    """`count` edits of `source`, one at a time, each after the chat turns in progress (the tool's own path)."""
    from engine.agents.loop.invoke import ORIGIN_API, invoke_tool
    from engine.tools.media.image_edit import EditImageTool

    context = images.tool_context(services)
    tool = EditImageTool()
    arguments = {"path": str(source), "prompt": prompt, "variants": 1}
    if mask is not None:
        arguments["mask_path"] = str(mask)
    files: list[Path] = []
    for _ in range(count):
        await before_generation(services)
        result = await invoke_tool(services, context, tool.name, arguments, ORIGIN_API, tool=tool)
        if not result.ok:
            raise EditFailed(str(result.output).removeprefix("ERROR: "))
        files += list(result.files)[:1]
    return files


def _workspace_tmp(services: CompatMedia) -> Path:
    """The folder for the request's uploads (inside CarlEgid's data, removed after the request)."""
    return images.tool_context(services).workspace / "downloads"


async def _read_pictures(form) -> tuple[bytes, bytes | None] | JSONResponse:
    """The bytes of the one image and of the mask (413 past MAX_FILE_BYTES)."""
    found = _uploads(form)
    if isinstance(found, str):
        return invalid(found, "mask" if found.startswith("mask") else "image")
    pictures, mask = found
    if len(pictures) > 1:
        return invalid("this CarlEgid edits one image per request: send a single image", "image")
    try:
        data = await read_upload(pictures[0], MAX_FILE_BYTES)
        mask_data = await read_upload(mask, MAX_FILE_BYTES) if mask is not None else None
    except HTTPException as exc:
        return refusal(exc)
    if not data:
        return invalid("image is empty", "image")
    if mask is not None and not mask_data:
        return invalid("mask is empty", "mask")
    return data, mask_data


def _unavailable(services: CompatMedia) -> JSONResponse | None:
    if getattr(services, "comfy", None) is None or getattr(services, "comfy_server", None) is None:
        return unavailable("Image editing is off on this CarlEgid (the media feature)")
    if not getattr(services.settings.comfyui, "image_model", None):
        return unavailable("No image model is set on this CarlEgid (comfyui.image_model)")
    return None


@router.post("/images/edits", openapi_extra=EDIT_FORM)
async def images_edits(request: Request, services: CompatMedia = Depends(get_services)):
    try:
        check_api_key(request, services, allow_form=True)    # the key is checked before the upload is read
        check_raw_model_access(request)
    except HTTPException as exc:
        return refusal(exc)
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
        return error("Send the edit as multipart/form-data (image, prompt, optional mask)", 415,
                     code="unsupported_media_type")
    try:
        form = await request.form(max_files=MAX_FORM_FILES, max_fields=30)
    except Exception:                                        # a malformed multipart body, too many parts
        return invalid("Send the edit as multipart/form-data with one image file")
    try:
        fields = _fields(form)
        if isinstance(fields, JSONResponse):
            return fields
        request.state.v1_model = fields["model"]             # the API monitor's model (a form, not JSON)
        pictures = await _read_pictures(form)
        if isinstance(pictures, JSONResponse):
            return pictures
    finally:
        await form.close()
    data, mask_data = pictures
    seen = await asyncio.to_thread(inspect_image, data)
    if isinstance(seen, str):
        return invalid(seen, "image")
    if (off := _unavailable(services)) is not None:
        return off
    image_format, image_size = seen
    folder = _workspace_tmp(services)
    with tempfile.TemporaryDirectory(prefix="v1-edit-", dir=folder) as tmp:
        source = Path(tmp) / f"image{IMAGE_FORMATS[image_format]}"
        source.write_bytes(data)
        mask = None
        if mask_data is not None:
            mask = Path(tmp) / "mask.png"
            problem = await asyncio.to_thread(edit_area, mask_data, image_size, mask)
            if problem:
                return invalid(problem, "mask")
        answer = await _run(request, services, source, mask, fields)
    return answer


async def _run(request: Request, services: CompatMedia, source: Path, mask: Path | None,
               fields: dict) -> JSONResponse | Response | dict:
    try:
        async with heavy_slot(services.settings, caller_access(request)):
            files = await answer_unless_disconnected(request, edit(services, source, mask, fields["prompt"],
                                                                   fields["n"]))
    except HTTPException as exc:                              # 429 (a network user's other job), 503 (a long chat)
        return refusal(exc)
    except EditFailed as exc:
        logger.warning("/v1/images/edits: the edit tool failed: %s", exc)
        return unavailable(f"The image edit failed: {exc}", 502)
    except (RuntimeError, OSError, TimeoutError, KeyError) as exc:   # ComfyUI not starting, a model missing, timeout
        logger.warning("/v1/images/edits failed: %s", exc)
        return unavailable(f"The image edit failed: {type(exc).__name__}: {exc}")
    if not isinstance(files, list):                                  # the client went away
        return files
    if not files:
        return unavailable("ComfyUI produced no images", 502)
    output_format = fields["output_format"]
    pictures = await asyncio.to_thread(images.answer_pictures, files, output_format, services.settings,
                                       caller_access(request).owner,
                                       lambda path: _resized(path, output_format, fields["size"]))   # marked after
    encoded = [base64.b64encode(picture).decode("ascii") for picture in pictures]
    data = [{"b64_json": text} if fields["response_format"] == "b64_json"
            else {"url": f"data:{images.FORMATS[output_format]};base64,{text}"} for text in encoded]
    return {"created": int(time.time()), "data": data, "output_format": output_format,
            "size": await asyncio.to_thread(_size_of, pictures[0])}
