"""
Video actions started from the interface (buttons on the video attachments of the chat):

  POST /api/videos/extend      continues a video from its last frame (one or more chained prompts)
  POST /api/videos/audio       adds a soundtrack (music / ambience / narration) to a video
  GET  /api/videos/jobs/{id}   state and progress of the job
  POST /api/videos/jobs/{id}/resume   resumes a job cut by a crash or a shutdown, or an extension that failed after
                               some of its steps (ComfyUI killed or out of memory): an extension starts from its first
                               missing step (the steps already done are files on disk), a soundtrack starts again

Generating video takes minutes, so the work runs as a background job: the interface polls it,
shows the progress lines and reloads the chat when it is done. The results are added to the
conversation like the image edits (routes_images.py): a user message with the source video and an
assistant message with the new videos. No language model in the loop, except to turn the
instructions into English prompts.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.agents.chat.runner import ChatRunner
from engine.api.dependencies import current_user_id, get_chat_runner, get_services, owned_conversation
from engine.api.routes.files.images import english_prompt
from engine.core import stream_events
from engine.core.i18n import localization_fields, msg
from engine.app.container import EngineServices
from engine.api.contracts import typed
from engine.api.contracts.media_jobs import VideoJob
from engine.tools.framework.base import ToolContext
from engine.tools.media.video_editing import AUDIO_MODES, VideoEditingError, ffmpeg_available
from engine.tools.media.video import MAX_EXTENSIONS, add_soundtrack, extend_video_chain, soundtrack_for_result
from engine.core.service_views import ConversationStorage, ModelJobs, Scheduling

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/videos", tags=["videos"])

MAX_PROMPT_CHARS = 1000
MAX_NARRATION_CHARS = 2000
MAX_FINISHED_JOBS = 50

# Jobs of this engine process: {job_id: job}; only the latest finished ones are kept
JOBS: dict[str, dict[str, Any]] = {}


class ExtendRequest(BaseModel):
    file_id: str
    prompts: list[str] = Field(default_factory=list)
    audio: str = "none"
    narration_text: str = ""
    audio_style: str = ""


class AudioRequest(BaseModel):
    file_id: str
    audio: str
    narration_text: str = ""
    audio_style: str = ""
    keep_original_audio: bool = False


def _public(job: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in job.items() if not key.startswith("_")}


def _prune_jobs() -> None:
    finished = [job_id for job_id, job in JOBS.items() if job["state"] != "running"]
    for job_id in finished[:-MAX_FINISHED_JOBS]:
        JOBS.pop(job_id, None)


def _source_video(services: ConversationStorage, file_id: str, user_id: str | None, runner: ChatRunner) -> tuple[dict, dict]:
    if not ffmpeg_available():
        raise HTTPException(status_code=503, detail=msg("ffmpeg is not installed"))
    source = services.files.get(file_id)
    if not source or source.get("kind") != "video" or not Path(source["path"]).exists():
        raise HTTPException(status_code=404, detail=msg("Video not found"))
    conversation = owned_conversation(services, source["conversation_id"], user_id)
    if runner.is_busy(conversation["id"]):
        raise HTTPException(status_code=409, detail=msg("Wait for the answer to finish"))
    if any(job["conversation_id"] == conversation["id"] and job["state"] == "running" for job in JOBS.values()):
        raise HTTPException(status_code=409, detail=msg("Another video is already being processed in this chat"))
    return source, conversation


def _audio_mode(value: str, narration_text: str) -> str:
    mode = (value or "none").strip().lower()
    if mode not in AUDIO_MODES:
        raise HTTPException(status_code=400, detail=msg("Unknown audio option: {mode}", mode=mode))
    if mode == "narration" and not narration_text.strip():
        raise HTTPException(status_code=400, detail=msg("Write the text of the narration"))
    if len(narration_text) > MAX_NARRATION_CHARS:
        raise HTTPException(status_code=400, detail=msg("The narration is too long"))
    return mode


def _notify_job(services: Scheduling, job: dict, conversation: dict) -> None:
    """A video job ended (minutes after it started): the bell and, when enabled, a push to the user's devices."""
    scheduler = getattr(services, "scheduler", None)
    if not scheduler:
        return
    title = conversation.get("title") or ""
    if job["state"] == "done":
        heading = msg("🎬 Video ready: {title}", title=title) if job["kind"] == "extend" else msg("🎵 Soundtrack ready: {title}", title=title)
        body = msg("The new video is in the chat.")
    else:
        heading = msg("⚠️ Video processing failed: {title}", title=title)
        body = str(job.get("error") or "")[:300]
    try:
        scheduler.tasks.notify(job.get("_user_id"), heading, body, conversation["id"])
    except Exception as exc:                    # a notification never breaks the job
        logger.warning("Video job notification not saved: %s", exc)


def _start_job(services: EngineServices, conversation: dict, user_id: str | None, kind: str, work,
               spec: dict | None = None, job_id: str | None = None) -> dict[str, Any]:
    """
    Runs `work(context, job)` in the background; it returns (files, text of the user message, source attachment).
    spec: the request, journaled so a job cut by a crash can be resumed (resume_job); job_id: the resumed job's id.
    """
    job = {"id": job_id or uuid.uuid4().hex, "kind": kind, "conversation_id": conversation["id"], "state": "running",
           "status": msg("Starting"), "status_key": "Starting", "status_params": {}, "error": None, "message": None,
           "_user_id": user_id}

    async def emit(event: stream_events.StreamEvent) -> None:
        if event.type == "status":
            text = event.data.get("text", "")
            job.update(status=str(text), status_key=event.data.get("key"), status_params=event.data.get("params") or {})

    async def run() -> None:
        context = ToolContext(conversation_id=conversation["id"], model_name="", services=services, emit=emit, user_id=user_id)
        try:
            files, user_text, source = await work(context, job)
            produced = [services.files.register(conversation["id"], path, origin="generated") for path in files]
            store = services.conversations
            store.add_message(conversation["id"], "user", user_text, attachments=[source])
            job["message"] = store.add_message(conversation["id"], "assistant", "", attachments=produced)
            job["state"] = "done"
            _notify_job(services, job, conversation)
        except Exception as exc:                # reported to the interface, which shows it in a toast
            logger.warning("Video job %s failed: %s", job["id"], exc, exc_info=not isinstance(exc, VideoEditingError))
            job.update(state="error", error=str(exc)[-500:])
            _notify_job(services, job, conversation)
        finally:
            job.pop("_task", None)
            if journal and job["state"] == "error":        # steps already done: resumable from the first missing one
                journal.fail_job(job["id"], job.get("error") or "")
            elif journal and job["state"] != "running":    # cancelled by a shutdown: stays journaled (interrupted)
                journal.finish_job(job["id"])

    _prune_jobs()
    JOBS[job["id"]] = job
    journal = services.turn_journal          # crash-safe resume: a job cut by a crash is reported as interrupted
    if journal:
        journal.record_job(job["id"], conversation["id"], user_id, kind, spec)
    job["_task"] = asyncio.create_task(run())
    return _public(job)


@router.post("/extend", **typed(VideoJob))
async def extend_video(request: ExtendRequest, user_id: str | None = Depends(current_user_id),
                       services: EngineServices = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    source, conversation = _source_video(services, request.file_id, user_id, runner)
    instructions = [p.strip()[:MAX_PROMPT_CHARS] for p in request.prompts if p and p.strip()]
    if not instructions:
        raise HTTPException(status_code=400, detail=msg("Describe what should happen next"))
    if len(instructions) > MAX_EXTENSIONS:
        raise HTTPException(status_code=400, detail=msg("At most {count} extensions at a time", count=MAX_EXTENSIONS))
    mode = _audio_mode(request.audio, request.narration_text)
    spec = {"file_id": request.file_id, "instructions": instructions, "prompts": [], "audio": mode,
            "narration_text": request.narration_text, "audio_style": request.audio_style}
    return _start_job(services, conversation, user_id, "extend", _extend_work(services, source, spec), spec)


def _extend_work(services: ModelJobs, source: dict, spec: dict, done: list[str] | None = None):
    """
    The work of an extension job: prompts in English (kept in the journal), the chain of steps (each completed step
    journaled), the soundtrack. done: files of the steps a crashed run already produced (a resume continues after).
    """
    async def work(context: ToolContext, job: dict):
        journal = services.turn_journal
        finished = [Path(path) for path in (done or []) if Path(path).exists()]
        if not spec["prompts"]:
            await context.status(msg("Preparing the prompts"))
            spec["prompts"] = [await english_prompt(services, text) for text in spec["instructions"]]
            if journal:
                journal.record_job(job["id"], job["conversation_id"], job.get("_user_id"), "extend", spec)
        prompts = spec["prompts"]
        produced = [str(path) for path in finished]

        def step_done(output: Path) -> None:
            produced.append(str(output))
            if journal:
                journal.job_progress(job["id"], produced)

        start = finished[-1] if finished else Path(source["path"])
        if finished and journal:
            journal.job_progress(job["id"], produced)        # a second crash still resumes after these steps
        if finished:
            await context.status(msg("Resuming from extension {index} of {total}", index=len(finished) + 1, total=len(prompts)))
        files = finished + await extend_video_chain(context, start, prompts[len(finished):], on_step=step_done,
                                                    first_index=len(finished) + 1, total=len(prompts))
        audio_files, _ = await soundtrack_for_result(
            context, files[-1], {"audio": spec["audio"], "narration_text": spec["narration_text"],
                                 "audio_style": spec["audio_style"]}, default_mood=prompts[-1])
        return files + audio_files, "🎬 " + " → ".join(spec["instructions"]), source

    return work


@router.post("/audio", **typed(VideoJob))
async def add_audio(request: AudioRequest, user_id: str | None = Depends(current_user_id),
                    services: EngineServices = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    source, conversation = _source_video(services, request.file_id, user_id, runner)
    mode = _audio_mode(request.audio, request.narration_text)
    if mode == "none":
        raise HTTPException(status_code=400, detail=msg("Choose the kind of audio"))

    spec = {"file_id": request.file_id, "audio": mode, "narration_text": request.narration_text,
            "audio_style": request.audio_style, "keep_original_audio": request.keep_original_audio}
    return _start_job(services, conversation, user_id, "audio", _audio_work(source, spec), spec)


def _audio_work(source: dict, spec: dict):
    """The work of a soundtrack job (one step: a resume starts it again)."""
    async def work(context: ToolContext, job: dict):
        narration = str(spec.get("narration_text") or "")
        output, _ = await add_soundtrack(context, Path(source["path"]), spec["audio"], narration,
                                         str(spec.get("audio_style") or "").strip(),
                                         keep_original_audio=bool(spec.get("keep_original_audio")))
        return [output], f"🎵 {spec['audio']}" + (f": {narration.strip()}" if narration.strip() else ""), source

    return work


@router.post("/jobs/{job_id}/resume", **typed(VideoJob))
async def resume_job(job_id: str, user_id: str | None = Depends(current_user_id),
                     services: EngineServices = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    """
    A job cut by a crash or a shutdown, resumed on the user's click (never by itself: it holds the GPU for minutes).
    An extension continues from its first missing step; a soundtrack starts again.
    """
    journal = services.turn_journal
    interrupted = journal.interrupted_job(job_id, user_id) if journal else None
    if not interrupted:
        raise HTTPException(status_code=404, detail=msg("Job not found"))
    spec = interrupted["spec"]
    if not spec.get("file_id"):
        raise HTTPException(status_code=409, detail=msg("This job cannot be resumed: start it again from the video"))
    source, conversation = _source_video(services, spec["file_id"], user_id, runner)
    if interrupted["kind"] == "extend":
        work = _extend_work(services, source, spec, interrupted["done"])
    elif interrupted["kind"] == "audio":
        work = _audio_work(source, spec)
    else:
        raise HTTPException(status_code=409, detail=msg("This job cannot be resumed: start it again from the video"))
    return _start_job(services, conversation, user_id, interrupted["kind"], work, spec, job_id=job_id)


@router.get("/jobs/{job_id}", **typed(VideoJob))
async def job_status(job_id: str, user_id: str | None = Depends(current_user_id)):
    job = JOBS.get(job_id)
    if not job or job.get("_user_id") != user_id:
        raise HTTPException(status_code=404, detail=msg("Job not found"))
    return {**_public(job), **localization_fields(job.get("error"), "error_")}
