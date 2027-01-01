"""
The generations of the /v1/videos API (engine/api/compat/videos.py): what a request asks, mapped onto CarlEgid's
own video model, and the background job that makes it.

  seconds_of(value, config)   OpenAI's "4" / "8" / "12" (any whole number of seconds is accepted) -> (seconds, frames
                              at the model's fps); a length over one clip of the model (comfyui.video_model
                              max_length, as generate_video) is refused with the limit, never cut short
  size_of(value, config)      "<w>x<h>" -> the model's own size with the asked shape: the configured pixel area
                              (comfyui.video_model width x height, what this GPU was set up for) is never exceeded,
                              the aspect ratio (at most MAX_ASPECT) is kept, each side a multiple of 32
  start(...)                  the job, in a task of this API's own StudioJobs registry (engine/api/media_studio/jobs.py,
                              not the Media studio page's): the network user's heavy slot, the wait for the chat
                              turns in progress (gpu_admission.before_generation), then the SAME pipeline as the
                              generate_video tool (build_video_workflow, run_comfy_workflow on GpuCoordinator.exclusive,
                              the WebP -> MP4 conversion), then the thumbnail and spritesheet (video_previews.py);
                              each file with the machine-readable "AI-generated" mark (engine/storage/ai_mark.py: a
                              network user's always, the owner's unless he turned media.ai_mark off)

The tool's progress lines become the video's progress (0-100): the sampler's steps fill 5-90. Cancelling the task
(DELETE) stops the generation as the tools stop on cancellation; the record then says "cancelled".
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from engine.api.compat import video_store
from engine.api.compat.gpu_admission import before_generation
from engine.api.network_limits import DEFAULT_HEAVY_JOBS_PER_USER, HEAVY_JOBS, heavy_slot
from engine.core.service_views import CompatMedia
from engine.security.auth.access_policy import Access

logger = logging.getLogger(__name__)

WORKSPACE_ID = "v1-videos"
DEFAULT_SECONDS = "4"
MAX_SECONDS = 60
MAX_ASPECT = 4.0
MIN_SIDE = 128
SIZE = re.compile(r"^\s*(\d{2,5})\s*x\s*(\d{2,5})\s*$")
CONVERTING = "Converting the video"
PHASES = {"Saving the video...": 90, "Decoding the result...": 88, CONVERTING: 95}

_JOBS: Any = None


def jobs() -> Any:
    """This API's task registry (made at the first video: nothing exists until a client asks for one)."""
    global _JOBS
    if _JOBS is None:
        from engine.api.media_studio.jobs import StudioJobs

        _JOBS = StudioJobs()
    return _JOBS


def owner_key(access: Access) -> str:
    from engine.api.media_studio.jobs import owner_key as key_of

    return key_of(access.user_id)


# --------------------------------------------------------------------------- #
# What the request asks
# --------------------------------------------------------------------------- #

def _fps(config: dict) -> float:
    try:
        return float(config.get("fps", 24) or 24)
    except (TypeError, ValueError):
        return 24.0


def longest_seconds(config: dict) -> int:
    from engine.tools.media.generation import video_length_cap

    return max(1, int((video_length_cap(config) - 1) // _fps(config)))


def seconds_of(value: Any, config: dict) -> tuple[str, int] | str:
    """(seconds as the API writes them, frames) or the reason the value is refused."""
    if value in (None, ""):
        value = DEFAULT_SECONDS
    text = str(value).strip() if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    if not text.isdigit() or not 1 <= int(text) <= MAX_SECONDS:
        return 'seconds must be a whole number of seconds as a string, such as "4", "8" or "12"'
    most = longest_seconds(config)
    if int(text) > most:
        return f"seconds: one clip of this video model lasts at most {most} s; ask for {most} or fewer"
    return text, int(math.ceil(int(text) * _fps(config))) + 1


def _side(value: float) -> int:
    return max(MIN_SIDE, int(round(value / 32)) * 32)


def size_of(value: Any, config: dict) -> tuple[int, int] | None:
    """(width, height) the model makes for the asked size, None when the size is not "<w>x<h>"."""
    width, height = int(config.get("width", 832) or 832), int(config.get("height", 480) or 480)
    if value in (None, ""):
        return _side(width), _side(height)
    found = SIZE.match(value) if isinstance(value, str) else None
    if not found:
        return None
    asked_w, asked_h = int(found.group(1)), int(found.group(2))
    if not asked_w or not asked_h or max(asked_w / asked_h, asked_h / asked_w) > MAX_ASPECT:
        return None
    scale = min(1.0, math.sqrt(width * height / (asked_w * asked_h)))
    return _side(asked_w * scale), _side(asked_h * scale)


def model_name(config: dict) -> str:
    return Path(str(config.get("unet_gguf") or "video")).stem


def network_busy(settings: Any, access: Access, key: str) -> bool:
    """A network user already has a heavy request (a video of his included) running: one at a time."""
    limit = int(getattr(getattr(settings, "server", None), "network_heavy_jobs_per_user",
                        DEFAULT_HEAVY_JOBS_PER_USER) or 0)
    if access.owner or limit <= 0:
        return False
    store = video_store.store_for(settings)                    # what the client sees: a completed video is done
    mine = sum(record.get("owner") == key and record.get("status") in video_store.ACTIVE
               for record in store.records.values())
    return mine >= limit or HEAVY_JOBS.running(str(access.user_id or "")) >= limit


def context_for(services: CompatMedia, emit: Any) -> Any:
    from engine.tools.framework.base import ToolContext

    return ToolContext(conversation_id=WORKSPACE_ID, model_name="", services=services, emit=emit,
                       computer_access=False)


async def save_reference(services: CompatMedia, video_id: str, png: bytes) -> str:
    """The start image's file in the API's working folder (its downloads/), never over another file."""
    from engine.storage.output_names import free_sibling

    async def no_window(_event) -> None:
        return None
    folder = context_for(services, no_window).workspace / "downloads"
    target = free_sibling(folder / f"{video_id}_reference.png")
    await asyncio.to_thread(target.write_bytes, png)
    return str(target)


# --------------------------------------------------------------------------- #
# The job
# --------------------------------------------------------------------------- #

def progress_of(data: dict) -> int | None:
    params = data.get("params") or {}
    step, total = params.get("step"), params.get("total")
    if isinstance(step, int) and isinstance(total, int) and total > 0:
        return 5 + 85 * min(max(step, 0), total) // total
    return PHASES.get(str(data.get("key") or data.get("text") or ""), None)


async def generate(services: CompatMedia, context: Any, record: dict, prompt: str, start_image: Path | None,
                   owner: bool = False) -> dict:
    """The video and its pictures ({"video", "thumbnail"?, "spritesheet"?} paths), as generate_video makes it; owner:
    the request is the owner's (his media.ai_mark applies; anybody else's files are always marked)."""
    from engine.storage import ai_mark
    from engine.api.compat import video_previews
    from engine.integrations.comfyui.workflows import build_video_workflow
    from engine.tools.media.generation import convert_webp_to_mp4, run_comfy_workflow

    config = services.settings.comfyui.video_model
    workflow = build_video_workflow(config, prompt, start_image_name="placeholder" if start_image else None,
                                    width=record["width"], height=record["height"], length=record["frames"])
    outputs = await run_comfy_workflow(context, workflow, start_image=start_image)
    if not outputs:
        raise RuntimeError("ComfyUI produced no video")
    await context.status(CONVERTING)
    video = await convert_webp_to_mp4(outputs[0], _fps(config))
    pictures = await asyncio.to_thread(video_previews.make, outputs[0], video)
    await asyncio.to_thread(ai_mark.mark_files, [*outputs[:1], video, *pictures.values()], services.settings, owner)
    return {"video": str(video), **pictures}


def _failure(code: str, message: str) -> dict:
    return {"code": code, "message": str(message)[:1000]}


REFUSALS = {429: "rate_limit_exceeded", 503: "gpu_busy"}


def start(services: CompatMedia, access: Access, record: dict, prompt: str, start_image: Path | None) -> None:
    """Runs the record's generation in the background; the record follows it (status, progress, error, files)."""
    from engine.api.media_studio import jobs as studio_jobs

    store, registry, key, video_id = video_store.store_for(services.settings), jobs(), record["owner"], record["id"]

    async def emit(event: Any) -> None:
        if getattr(event, "type", "") != "status":
            return
        found = store.records.get(video_id)
        progress = progress_of(dict(getattr(event, "data", {}) or {}))
        if found is not None and progress is not None and found.get("status") == video_store.IN_PROGRESS:
            found["progress"] = max(int(found.get("progress") or 0), min(99, progress))

    context = context_for(services, emit)

    async def work(job: Any) -> None:
        try:
            async with heavy_slot(services.settings, access):
                await before_generation(services)
                store.update(video_id, status=video_store.IN_PROGRESS, progress=1)
                registry.update(key, job, state=studio_jobs.RUNNING)
                await store.save()
                files = await generate(services, context, record, prompt, start_image, access.owner)
        except asyncio.CancelledError:
            store.update(video_id, status=video_store.FAILED, error=_failure("cancelled", "The generation was stopped"))
            store.save_now()
            raise
        except HTTPException as refused:            # the network limit, or the chat's GPU wait ran out
            store.update(video_id, status=video_store.FAILED,
                         error=_failure(REFUSALS.get(refused.status_code, "refused"), refused.detail))
        except Exception as exc:                     # a failure of the generation is the video's, never the engine's
            logger.warning("/v1/videos generation failed: %s: %s", type(exc).__name__, exc)
            store.update(video_id, status=video_store.FAILED,
                         error=_failure("generation_failed", f"{type(exc).__name__}: {exc}"))
        else:
            store.update(video_id, status=video_store.COMPLETED, progress=100, completed_at=int(time.time()),
                         files=files)
        await store.save()

    registry.start(key, studio_jobs.Job(video_id, "v1_video", "video", WORKSPACE_ID), work)
