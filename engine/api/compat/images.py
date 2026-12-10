"""
POST /v1/images/generations (UNS-21), OpenAI API spec 2.3.0 (v1_shapes.py): CarlEgid's own image generation, the
same ComfyUI workflow as the generate_image tool (comfyui.image_model, engine/tools/media/generation.py
run_comfy_workflow), so the same GPU rules hold: the language models are unloaded first and the generation queues on
GpuCoordinator.exclusive behind any other one. Before it queues, it waits for the chat turns in progress to end
(gpu_admission.before_generation): an API client never takes the VRAM from a chat answer in progress.

  {prompt, n (1-MAX_IMAGES), size ("auto" | "<w>x<h>", each side 256-1536), response_format ("url" | "b64_json"),
   output_format ("png" | "jpeg" | "webp"), model / quality / style / user (accepted, the configured model draws)}
  -> {created, data: [{url | b64_json, revised_prompt}], output_format, size}

There is no file host for the API: a "url" is a data: URL of the picture. The files stay where the tool keeps its
own (the workspace of the "v1-images" folder), never removed by this route. Every picture carries the machine-readable
"AI-generated" mark (engine/storage/ai_mark.py), written AFTER the JPEG / WEBP encoding (which drops all metadata); a
network user's always, the owner's unless he turned media.ai_mark off. A network user's key gets one heavy
request at a time (engine/api/network_limits.py); a project or collection key is refused (agent only).
POST /v1/images/edits (image_edits.py) shares this module's tool context, sizes and encoding.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import re
import time
from pathlib import Path

from fastapi import APIRouter, Depends, Request

from engine.api.compat.common import check_api_key, check_raw_model_access, json_object_body
from engine.api.compat.gpu_admission import before_generation, caller_access
from engine.api.compat.v1_shapes import invalid, unavailable
from engine.api.dependencies import get_services
from engine.api.disconnect import answer_unless_disconnected
from engine.api.network_limits import heavy_slot
from engine.core.service_views import CompatMedia

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["OpenAI compatibility"])

MAX_IMAGES = 4
MAX_PROMPT_CHARS = 32_000                  # the spec's longest prompt (gpt-image-1)
WORKSPACE_ID = "v1-images"
SIZE = re.compile(r"^\s*(\d{2,5})\s*x\s*(\d{2,5})\s*$")
FORMATS = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp"}


def parse_size(value) -> tuple[int | None, int | None] | None:
    """(width, height) clamped to the generator's range, (None, None) for the configured size, None when invalid."""
    from engine.tools.media.generation import clamp_dimension

    if value in (None, "", "auto"):
        return None, None
    found = SIZE.match(str(value))
    if not found:
        return None
    return clamp_dimension(found.group(1)), clamp_dimension(found.group(2))


def picture_bytes(path: Path, output_format: str) -> bytes:
    """The picture's bytes in the asked format (ComfyUI saves PNG; Pillow converts the others)."""
    data = path.read_bytes()
    if output_format == "png" and path.suffix.lower() == ".png":
        return data
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        buffer = io.BytesIO()
        (image.convert("RGB") if output_format == "jpeg" else image).save(buffer, format=output_format.upper())
        return buffer.getvalue()


def answer_pictures(files: list[Path], output_format: str, settings, owner: bool, encode=None) -> list[bytes]:
    """The answer's pictures (blocking: call it in a thread): each encoded, then marked when wanted; the files kept
    in the workspace are marked too (a network user's always)."""
    from engine.storage import ai_mark

    ai_mark.mark_files(files, settings, owner)
    encode = encode or (lambda path: picture_bytes(path, output_format))
    return [ai_mark.marked(encode(path), output_format, settings, owner) for path in files]


def tool_context(services: CompatMedia):
    from engine.tools.framework.base import ToolContext

    async def emit(_event) -> None:                # no window: the progress lines are not shown
        return None
    return ToolContext(conversation_id=WORKSPACE_ID, model_name="", services=services, emit=emit,
                       computer_access=False)


async def photo_of(services: CompatMedia, prompt: str, width: int | None, height: int | None):
    """The photo plan of a request (photo_style.py: the prompt is the only request an API client sends), else None."""
    from engine.tools.media import photo_style

    return await photo_style.plan_for(tool_context(services), prompt, services.settings.comfyui.image_model,
                                      request=prompt, width=width, height=height)


async def generate(services: CompatMedia, prompt: str, count: int, width: int | None, height: int | None,
                   photo=None) -> list[Path]:
    from engine.integrations.comfyui.workflows import build_text_to_image_workflow
    from engine.tools.media.generation import run_comfy_workflow

    context = tool_context(services)
    model = services.settings.comfyui.image_model
    if photo is not None:                          # a photo: its prompt, the photo preset's steps and size
        prompt, model, width, height = photo.prompt, photo.config, photo.width, photo.height
    files: list[Path] = []
    for _ in range(count):
        await before_generation(services)
        workflow = build_text_to_image_workflow(model, prompt, width=width, height=height)
        files += (await run_comfy_workflow(context, workflow))[:1]
    return files


@router.post("/images/generations")
async def images_generations(request: Request, services: CompatMedia = Depends(get_services)):
    check_api_key(request, services)
    body = await json_object_body(request)
    check_raw_model_access(request)
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return invalid("prompt is required", "prompt")
    if len(prompt) > MAX_PROMPT_CHARS:
        return invalid(f"prompt is longer than {MAX_PROMPT_CHARS} characters", "prompt")
    count = body.get("n", 1)
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= MAX_IMAGES:
        return invalid(f"n must be between 1 and {MAX_IMAGES}", "n")
    size = parse_size(body.get("size"))
    if size is None:
        return invalid("size must be auto or <width>x<height>", "size")
    reply_as = body.get("response_format") or "url"
    if reply_as not in ("url", "b64_json"):
        return invalid("response_format must be url or b64_json", "response_format")
    output_format = body.get("output_format") or "png"
    if output_format not in FORMATS:
        return invalid("output_format must be png, jpeg or webp", "output_format")
    if getattr(services, "comfy", None) is None or getattr(services, "comfy_server", None) is None:
        return unavailable("Image generation is off on this CarlEgid (the media feature)")
    photo = await photo_of(services, prompt, *size)
    try:
        async with heavy_slot(services.settings, caller_access(request)):
            files = await answer_unless_disconnected(request, generate(services, prompt, count, *size, photo=photo))
    except (RuntimeError, OSError, TimeoutError) as exc:          # ComfyUI not installed, not starting, timed out
        logger.warning("/v1/images/generations failed: %s", exc)
        return unavailable(f"The image generation failed: {type(exc).__name__}: {exc}")
    if not isinstance(files, list):                                # the client went away
        return files
    if not files:
        return unavailable("ComfyUI produced no images", 502)
    pictures = await asyncio.to_thread(answer_pictures, files, output_format, services.settings,
                                       caller_access(request).owner)
    encoded = [base64.b64encode(picture).decode("ascii") for picture in pictures]
    data = [{"b64_json": text} if reply_as == "b64_json" else {"url": f"data:{FORMATS[output_format]};base64,{text}"}
            for text in encoded]
    for item in data:
        item["revised_prompt"] = photo.prompt if photo is not None else prompt   # the prompt the picture was made with
    return {"created": int(time.time()), "data": data, "output_format": output_format,
            "size": body.get("size") or "auto"}
