"""
The Videos API (proposal item 08), OpenAI API spec 2.3.0 (v1_shapes.py): a client written for OpenAI's /v1/videos
works against CarlEgid's own video model (comfyui.video_model, the generate_video tool's pipeline: video_jobs.py).

  POST   /v1/videos                       JSON or multipart/form-data {prompt, model, seconds, size,
                                          input_reference (an image file; in JSON a data: URL, or {"image_url": one})}
                                          -> the video object at once, "queued"; the generation runs in the background
  GET    /v1/videos                       ?after=&limit=(1-100, 20)&order=(desc|asc) -> {object: "list", data,
                                          first_id, last_id, has_more}
  GET    /v1/videos/{video_id}            the video object (status, progress 0-100, error {code, message})
  GET    /v1/videos/{video_id}/content    ?variant=video|thumbnail|spritesheet -> the file, streamed (FileResponse)
  DELETE /v1/videos/{video_id}            stops it when it runs and forgets it -> {id, object: "video.deleted",
                                          deleted: true}; the files stay on disk (the API never removes a user's file)
  POST   /v1/videos/{video_id}/remix      {prompt} -> a new video with the source's settings and start image (its
                                          input_reference, else its first frame), remixed_from_video_id set

The video object: {id ("video_<32 hex>"), object "video", model (the local model that makes it), status (queued |
in_progress | completed | failed), progress, created_at, completed_at, expires_at (null: kept until deleted), size
(the size actually made), seconds, quality ("standard"), error, remixed_from_video_id}.

The rules of /v1/images/generations hold: the /v1 key check, a project or collection key is refused (agent only), a
network user's key gets one heavy request at a time (429 when one of his runs), the generation waits for the chat
turns in progress and queues on GpuCoordinator.exclusive. Every video belongs to the account of the key (another
account's id answers 404). Every error has OpenAI's body {"error": {message, type, param, code}}. Nothing but this
module loads at start-up; the status routes read memory only.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import re
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from engine.api.compat.common import check_api_key, check_raw_model_access, json_object_body
from engine.api.compat.gpu_admission import caller_access
from engine.api.compat.v1_shapes import error, invalid, unavailable
from engine.api.dependencies import get_services
from engine.core.service_views import CompatMedia

router = APIRouter(prefix="/v1", tags=["OpenAI compatibility"])

MAX_PROMPT_CHARS = 32_000
MAX_REFERENCE_BYTES = 25 * 1024 * 1024
DEFAULT_LIMIT, MAX_LIMIT = 20, 100
VARIANTS = ("video", "thumbnail", "spritesheet")
VIDEO_ID = re.compile(r"^video_[0-9a-f]{32}$")
DATA_URL = re.compile(r"^data:image/[\w.+-]+;base64,", re.IGNORECASE)
CODES = {401: "invalid_api_key", 403: "permission_denied", 413: "file_too_large", 415: "unsupported_media_type",
         429: "rate_limit_exceeded"}
CREATE_BODY = {"requestBody": {"required": True, "content": {
    "multipart/form-data": {"schema": {"type": "object", "required": ["prompt"], "properties": {
        "prompt": {"type": "string"}, "model": {"type": "string"},
        "seconds": {"type": "string", "enum": ["4", "8", "12"]}, "size": {"type": "string"},
        "input_reference": {"type": "string", "format": "binary"}}}},
    "application/json": {"schema": {"type": "object", "required": ["prompt"], "properties": {
        "prompt": {"type": "string"}, "model": {"type": "string"},
        "seconds": {"type": "string", "enum": ["4", "8", "12"]}, "size": {"type": "string"},
        "input_reference": {"type": "string", "description": "a data: URL of an image"}}}}}}}
REMIX_BODY = {"requestBody": {"required": True, "content": {"application/json": {"schema": {
    "type": "object", "required": ["prompt"], "properties": {"prompt": {"type": "string"}}}}}}}


def refusal(exc: HTTPException) -> JSONResponse:
    """An HTTPException of the shared checks in OpenAI's error body (its Retry-After kept)."""
    status = exc.status_code
    kind = "authentication_error" if status == 401 else "server_error" if status >= 500 else "invalid_request_error"
    return error(str(exc.detail), status, kind, code=CODES.get(status), headers=getattr(exc, "headers", None))


def not_found(video_id: str) -> JSONResponse:
    return error(f"No video found with id '{video_id[:80]}'", 404, param="video_id", code="video_not_found")


def _admitted(request: Request, services: CompatMedia, form: bool = False) -> JSONResponse | None:
    try:
        check_api_key(request, services, allow_form=form)
        check_raw_model_access(request)
    except HTTPException as exc:
        return refusal(exc)
    return None


def _store(services: CompatMedia):
    from engine.api.compat import video_store

    return video_store.store_for(services.settings)


def _owner(request: Request) -> str:
    from engine.api.compat.video_jobs import owner_key

    return owner_key(caller_access(request))


def _mine(request: Request, services: CompatMedia, video_id: str) -> dict | None:
    if not VIDEO_ID.match(video_id):
        return None
    return _store(services).get(_owner(request), video_id)


def _decoded_reference(value) -> bytes | str | None:
    """The bytes of a JSON input_reference (a data: URL, or {"image_url": one}); a reason when refused."""
    if value in (None, ""):
        return None
    url = value.get("image_url") if isinstance(value, dict) else value
    if isinstance(url, dict):
        url = url.get("url")
    if not isinstance(url, str) or not DATA_URL.match(url):
        return "input_reference must be an image file (multipart) or a data: URL of an image (no download, no file_id)"
    try:
        return base64.b64decode(url.split(",", 1)[1], validate=True)
    except (binascii.Error, ValueError):
        return "input_reference: the data: URL is not valid base64"


async def _fields(request: Request) -> tuple[dict, bytes | None] | JSONResponse:
    """The request's fields and its start image bytes (multipart or JSON)."""
    from engine.api.dependencies import read_upload

    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
        try:
            body = await json_object_body(request)
        except HTTPException as exc:
            return refusal(exc)
        reference = _decoded_reference(body.get("input_reference"))
        if isinstance(reference, str):
            return invalid(reference, "input_reference")
        return body, reference
    try:
        form = await request.form(max_files=1, max_fields=20)
    except Exception:                                    # a malformed multipart body
        return invalid("Send the request as JSON or as multipart/form-data")
    try:
        fields = {name: form.get(name) for name in ("prompt", "model", "seconds", "size")}
        if any(value is not None and not isinstance(value, str) for value in fields.values()):
            return invalid("prompt, model, seconds and size are text fields")
        upload = form.get("input_reference")
        if upload is None or upload == "":
            return fields, None
        if isinstance(upload, str):                       # a data: URL sent as a text field
            reference = _decoded_reference(upload)
            return invalid(reference, "input_reference") if isinstance(reference, str) else (fields, reference)
        try:
            return fields, await read_upload(upload, MAX_REFERENCE_BYTES)
        except HTTPException as exc:
            return refusal(exc)
    finally:
        await form.close()


async def _create(request: Request, services: CompatMedia, fields: dict, reference: bytes | None = None,
                  start_image: str = "", source: dict | None = None) -> JSONResponse | dict:
    """Checks the fields, then records and starts the video (a remix passes its source's settings)."""
    from engine.api.compat import video_jobs, video_previews, video_store
    from engine.core.ids import new_id

    prompt = fields.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        return invalid("prompt is required", "prompt")
    if len(prompt) > MAX_PROMPT_CHARS:
        return invalid(f"prompt is longer than {MAX_PROMPT_CHARS} characters", "prompt")
    if fields.get("model") is not None and not isinstance(fields.get("model"), str):
        return invalid("model must be a string", "model")
    config = dict(getattr(services.settings.comfyui, "video_model", None) or {})
    seconds = video_jobs.seconds_of(source["seconds"] if source else fields.get("seconds"), config)
    if isinstance(seconds, str):
        return invalid(seconds, "seconds", code="unsupported_value")
    size = (source["width"], source["height"]) if source else video_jobs.size_of(fields.get("size"), config)
    if size is None:
        return invalid(f'size must be "<width>x<height>" (e.g. "1280x720"), at most {video_jobs.MAX_ASPECT:g}:1',
                       "size")
    png = None
    if reference is not None:
        png = await asyncio.to_thread(video_previews.as_png, reference) if reference else None
        if png is None:
            return invalid("input_reference must be a PNG, JPEG or WebP image", "input_reference")
    if getattr(services, "comfy", None) is None or getattr(services, "comfy_server", None) is None:
        return unavailable("Video generation is off on this CarlEgid (the media feature)")
    if not config.get("unet_gguf"):
        return unavailable("No video model is set on this CarlEgid (comfyui.video_model)")
    access = caller_access(request)
    owner = video_jobs.owner_key(access)
    if video_jobs.network_busy(services.settings, access, owner):
        return error("Another request of yours of this kind is still running: try again when it has finished", 429,
                     code="rate_limit_exceeded", headers={"Retry-After": "5"})
    video_id = f"video_{new_id()}"
    if png is not None:
        start_image = await video_jobs.save_reference(services, video_id, png)
    record = {"id": video_id, "owner": owner, "model": video_jobs.model_name(config), "status": video_store.QUEUED,
              "progress": 0, "created_at": int(time.time()), "completed_at": None, "size": f"{size[0]}x{size[1]}",
              "seconds": seconds[0], "quality": "standard", "error": None,
              "remixed_from_video_id": source["id"] if source else None, "width": size[0], "height": size[1],
              "frames": seconds[1], "start_image": start_image, "files": {}}
    store = video_store.store_for(services.settings)
    store.add(record)
    await store.save()
    video_jobs.start(services, access, record, prompt, Path(start_image) if start_image else None)
    request.state.v1_model = record["model"]                      # the API monitor's model
    return video_store.public(record)


@router.post("/videos", openapi_extra=CREATE_BODY)
async def create_video(request: Request, services: CompatMedia = Depends(get_services)):
    refused = _admitted(request, services, form=True)    # the key is checked before the upload is read
    if refused is not None:
        return refused
    found = await _fields(request)
    if isinstance(found, JSONResponse):
        return found
    return await _create(request, services, *found)


@router.get("/videos")
async def list_videos(request: Request, services: CompatMedia = Depends(get_services)):
    from engine.api.compat.video_store import public

    refused = _admitted(request, services)
    if refused is not None:
        return refused
    query = request.query_params
    order = query.get("order") or "desc"
    if order not in ("asc", "desc"):
        return invalid("order must be asc or desc", "order")
    limit_text = query.get("limit") or str(DEFAULT_LIMIT)
    if not limit_text.isdigit() or not 1 <= int(limit_text) <= MAX_LIMIT:
        return invalid(f"limit must be between 1 and {MAX_LIMIT}", "limit")
    try:
        records, has_more = _store(services).page(_owner(request), query.get("after") or None, int(limit_text), order)
    except KeyError:
        return invalid("after must be the id of one of your videos", "after")
    data = [public(record) for record in records]
    return {"object": "list", "data": data, "first_id": data[0]["id"] if data else None,
            "last_id": data[-1]["id"] if data else None, "has_more": has_more}


@router.get("/videos/{video_id}")
async def retrieve_video(video_id: str, request: Request, services: CompatMedia = Depends(get_services)):
    from engine.api.compat.video_store import public

    refused = _admitted(request, services)
    if refused is not None:
        return refused
    record = _mine(request, services, video_id)
    return public(record) if record is not None else not_found(video_id)


@router.get("/videos/{video_id}/content", response_class=FileResponse)
async def video_content(video_id: str, request: Request, services: CompatMedia = Depends(get_services)):
    from engine.api.compat.video_previews import media_type
    from engine.api.compat.video_store import COMPLETED

    refused = _admitted(request, services)
    if refused is not None:
        return refused
    variant = request.query_params.get("variant") or "video"
    if variant not in VARIANTS:
        return invalid("variant must be video, thumbnail or spritesheet", "variant")
    record = _mine(request, services, video_id)
    if record is None:
        return not_found(video_id)
    if record.get("status") != COMPLETED:
        return error(f"Video '{video_id}' is {record.get('status')}: its content exists once it is completed", 404,
                     param="video_id", code="video_not_ready")
    path = Path(str((record.get("files") or {}).get(variant) or ""))
    if not path.name or not await asyncio.to_thread(path.is_file):
        return error(f"Video '{video_id}' has no {variant} on this computer", 404, param="variant",
                     code="variant_not_found")
    return FileResponse(path, media_type=media_type(path), filename=f"{video_id}_{variant}{path.suffix.lower()}")


@router.delete("/videos/{video_id}")
async def delete_video(video_id: str, request: Request, services: CompatMedia = Depends(get_services)):
    from engine.api.compat import video_jobs

    refused = _admitted(request, services)
    if refused is not None:
        return refused
    record = _mine(request, services, video_id)
    if record is None:
        return not_found(video_id)
    store = _store(services)
    store.drop(video_id)                                  # forgotten first: the cancelled job finds no record
    video_jobs.jobs().stop(record["owner"], video_id)
    await store.save()
    return {"id": video_id, "object": "video.deleted", "deleted": True}


@router.post("/videos/{video_id}/remix", openapi_extra=REMIX_BODY)
async def remix_video(video_id: str, request: Request, services: CompatMedia = Depends(get_services)):
    refused = _admitted(request, services)
    if refused is not None:
        return refused
    try:
        body = await json_object_body(request)
    except HTTPException as exc:
        return refusal(exc)
    source = _mine(request, services, video_id)
    if source is None:
        return not_found(video_id)
    files = source.get("files") or {}
    start = ""
    for path in (source.get("start_image"), files.get("thumbnail")):     # its start image, else its first frame
        if path and await asyncio.to_thread(Path(str(path)).is_file):
            start = str(path)
            break
    return await _create(request, services, {"prompt": body.get("prompt")}, start_image=start, source=source)
