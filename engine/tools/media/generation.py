"""
Multimedia tools: generation of images and videos (ComfyUI) and of audio (Piper).

  - generate_image  text -> image with Z-Image Turbo
  - generate_video  text (+ optional start image) -> video with Wan 2.2
  - text_to_audio   text -> audio file (wav/mp3/ogg) with the Italian Piper voice

With an 8 GB GPU the Ollama LLMs and the ComfyUI models do not fit in memory
together: before generating, the LLMs are unloaded; afterwards ComfyUI is
freed (behaviour configurable in settings.yaml).
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from engine.integrations.comfyui.workflows import (MAX_VIDEO_FRAMES, REFERENCE_UPLOAD_NODES,
                                                   build_reference_image_workflow, build_text_to_image_workflow,
                                                   build_video_workflow, video_length)
from engine.core.i18n import msg
from engine.assistant.speech.transcription_quality import QUALITY_PARAMETER, decide_async, status_text, transcribe_kwargs
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media import photo_style, self_identity
from engine.tools.media.video_editing import AUDIO_PARAMETERS, VideoEditingError, ensure_mp4, probe_media
from engine.core.platform.processes import communicate
from engine.core.service_views import MediaBackends, SettingsView


# ---------------------------------------------------------------------------
# Shared execution of the ComfyUI workflows
# ---------------------------------------------------------------------------

async def run_comfy_workflow(context: ToolContext, workflow: dict, start_image: Path | None = None,
                             uploads: dict[str, Path] | None = None) -> list[Path]:
    """
    Runs a ComfyUI workflow. `uploads` = {node_id: local file}: the file is uploaded to ComfyUI
    and its name is put in the "image" field of the node (LoadImage / LoadImageMask).
    No run leaves anything in ComfyUI's folders (engine/integrations/comfyui/run_folders.py); its files go to the
    chat's working folder, in the media folder of its person or of CarlEgid (engine/storage/media_home.py).
    """
    services = context.services
    await services.comfy_server.ensure_running(on_status=context.status)
    from engine.integrations.comfyui.run_folders import ComfyRun

    run = await ComfyRun.begin(services.comfy, services.settings.comfyui,
                               getattr(services.settings.paths, "data_dir", None))
    try:
        uploads = dict(uploads or {})
        if start_image is not None:
            uploads["11"] = start_image
        for node_id, path in uploads.items():
            workflow[node_id]["inputs"]["image"] = await run.upload(path)

        gpu = services.ollama.gpu
        if gpu.generation_busy:
            await context.status(msg("Queued for the GPU: {count} generations before this one", count=gpu.queued_generations))
        async with gpu.exclusive():
            return await _generate_with_exclusive_gpu(context, run.place(workflow), run)
    finally:
        await run.finish()


async def _generate_with_exclusive_gpu(context: ToolContext, workflow: dict, run) -> list[Path]:
    """Part of the generation that holds the GPU on its own (see llm/gpu_coordinator.py)."""
    services = context.services
    settings = services.settings.comfyui
    if settings.free_llm_vram_before:
        await context.status(msg("Freeing the GPU from the language models"))
        await services.ollama.unload_all()

    try:
        from engine.integrations.comfyui.self_heal import queue_with_recovery

        prompt_id = await queue_with_recovery(services, workflow, context.status)   # a deleted model folder
        run.queued(prompt_id)
        await context.status(msg("Generation in progress on ComfyUI..."))
        node_types = {node_id: node["class_type"] for node_id, node in workflow.items()}
        outputs = await services.comfy.wait_for_outputs(
            prompt_id, settings.generation_timeout_s, on_progress=context.status, node_types=node_types,
            ended=getattr(services.comfy_server, "ended_here", None),     # killed mid-run: fails now, not at the timeout
        )
        run.produced(prompt_id, outputs)
        target_dir = context.workspace / "outputs"
        return [await services.comfy.download_output(ref, target_dir) for ref in outputs]
    finally:
        if settings.free_comfy_vram_after:
            await services.comfy.free_memory()


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

MIN_IMAGE_SIDE = 256
MAX_IMAGE_SIDE = 1536


def clamp_dimension(value) -> int | None:
    """Requested dimension limited to a safe range; None = use the default of the configuration."""
    try:
        return max(MIN_IMAGE_SIDE, min(MAX_IMAGE_SIDE, int(value))) if value else None
    except (TypeError, ValueError):
        return None


class GenerateImageTool(Tool):
    name = "generate_image"
    group = "media"
    description = (
        "Generates a NEW image from a text description (ComfyUI, comfyui.image_model). Write the prompt in ENGLISH, "
        "detailed: subject, style, lighting, framing, colours; a photo in camera words, never 3D/render. Omit "
        "width/height (configured size, faster) unless a size or format is asked: 'large' 1024x1024, 'very large' "
        "1536x1536, 'small' 512x512, '16:9' 1024x576, '9:16' 576x1024, '4:3' 1024x768. To change one: edit_image."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "prompt": {"type": "string", "description": "Detailed description in English"},
            "width": {"type": "integer", "description": "Pixels, only if asked (256-1536, clamped)"},
            "height": {"type": "integer", "description": "Pixels, only if asked (256-1536, clamped)"},
            "seed": {"type": "integer", "description": "Seed to reproduce a result"},
        },
        "required": ["prompt"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)
    path_scope = "file_read"
    path_arguments = ("reference_image",)
    # comfyui.reference_model set (FLUX.2 [klein]): pictures that keep a person / object of reference images, her own
    # face first (tool_variants.py: off = the class schema and description, byte-identical)
    REFERENCE_DESCRIPTION = (
        " PHOTOS OF YOURSELF: set of_yourself=true and the image the owner chose as you is the reference, so the "
        "picture really shows you (photorealistic, any scene: describe the scene and what you do, not your face; "
        "turned toward the camera when the person should recognise you); "
        "never say you cannot. reference_image: a picture whose person or object must appear in the new one.")
    REFERENCE_PROPERTIES = {
        "of_yourself": {"type": "boolean", "description": "true when the picture shows YOU"},
        "reference_image": {"type": "string", "description": "Path of an image whose subject must appear"},
    }

    def set_references(self, on: bool) -> None:
        cls = type(self)
        self.description = cls.description + (cls.REFERENCE_DESCRIPTION if on else "")
        self.input_schema = {**cls.input_schema, "properties": {**cls.input_schema["properties"],
                                                                 **cls.REFERENCE_PROPERTIES}} if on else cls.input_schema

    def permission_summary(self, arguments: dict) -> str:
        return msg("Generate an image: {prompt}", prompt=arguments.get("prompt"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        prompt = str(arguments.get("prompt", "")).strip()
        if not prompt:
            return ToolResult.failure("empty prompt")
        width = clamp_dimension(arguments.get("width"))
        height = clamp_dimension(arguments.get("height"))
        services: SettingsView = context.services
        settings = services.settings.comfyui
        references = reference_images(arguments, context) if (settings.reference_model or {}).get("unet") else []
        if isinstance(references, str):
            return ToolResult.failure(references)
        mine = bool(references) and of_herself(arguments, context)
        model = settings.reference_model if references else settings.image_model
        # A photo asked (photo_style.py): a photo prompt, the photo preset's steps and size; else all as before
        photo = await photo_style.plan_for(context, prompt, model, of_self=mine or of_herself(arguments, context),
                                           width=width, height=height)
        if photo is not None:
            prompt, model, width, height = photo.prompt, photo.config, photo.width, photo.height
        if references:
            if mine:                                                         # FLUX.2 names its references "image 1"...
                prompt = SELF_PREFIX + prompt                              # measured live: the face is kept with it
            workflow = build_reference_image_workflow(model, prompt, len(references), width=width,
                                                      height=height, seed=arguments.get("seed"))
            files = await run_comfy_workflow(context, workflow, uploads=dict(zip(REFERENCE_UPLOAD_NODES, references)))
        else:
            workflow = build_text_to_image_workflow(model, prompt, width=width, height=height,
                                                    seed=arguments.get("seed"))
            files = await run_comfy_workflow(context, workflow)
        if not files:
            return ToolResult.failure("ComfyUI produced no images")
        text = "Image generated: " + ", ".join(str(f) for f in files)
        if photo is not None:
            photo_style.record_files(context, files, photo)
            text = f"Image generated ({photo.note()}): " + ", ".join(str(f) for f in files)
        return ToolResult(text, files=files)


SELF_PREFIX = "The person from image 1, with exactly the same face, eyes, hair and features: "
# A picture of HER, even when the model left of_yourself out (live 2026-11-05 and 2026-11-06: "<her name>
# cycling on a countryside road..." and "photorealistic self-portrait of <her name>..." both called without it, so her chosen image was
# never the reference and the owner said she looked nothing like herself): her name or a self-portrait in the prompt.
# The name and the face are those of the person SERVING the turn (self_identity.py: an account's own person, his own)
of_herself = self_identity.of_the_person


def reference_images(arguments: dict, context: ToolContext) -> list[Path] | str:
    """The reference files of a call: her own face (of_yourself), then reference_image; a reason when missing."""
    found: list[Path] = []
    if of_herself(arguments, context):
        mine = self_identity.portrait(context)
        if mine is None:
            return self_identity.NO_PORTRAIT
        found.append(mine)
    if arguments.get("reference_image"):
        path = Path(os.path.expanduser(str(arguments["reference_image"]))).resolve()
        if not path.is_file():
            return f"reference image not found: {path}"
        found.append(path)
    return found[:len(REFERENCE_UPLOAD_NODES)]


class GenerateVideoTool(Tool):
    name = "generate_video"
    path_scope = "file_read"
    path_arguments = ("start_image_path",)
    paths_from_process_cwd = True
    group = "media"
    description = (
        "Short video clip from an English prompt (comfyui.video_model; slow), optionally animating a start image. "
        "Over the length limit nothing is made: you get the limit. Soundtrack: audio. Continue: extend_video."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "prompt": {"type": "string", "description": "Scene and motion, English"},
            "start_image_path": {"type": "string", "description": "Image to animate"},
            "of_yourself": {"type": "boolean", "description": "Of YOU"},
            "duration_seconds": {"type": "number", "description": "Seconds asked"},
            "length_frames": {"type": "integer", "description": "Frames"},
            **AUDIO_PARAMETERS,
        },
        "required": ["prompt"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Generate a video (long operation, uses the GPU): {prompt}", prompt=arguments.get("prompt"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: SettingsView = context.services
        config = services.settings.comfyui.video_model
        fps = float(config.get("fps", 24) or 24)
        # The length asked, checked BEFORE anything runs (live 2026-11-22: "at least 12 s" got a 2 s clip, and she
        # said so only after generating): over the model's cap nothing is generated and the limit is told
        frames, seconds, too_long = self_identity.video_frames(arguments, config, video_length_cap(config))
        if too_long:
            most = (video_length_cap(config) - 1) / fps
            return ToolResult.failure(TOO_LONG.format(asked=seconds, most=most, fps=fps))
        start_image = None
        if arguments.get("start_image_path"):
            start_image = Path(os.path.expanduser(arguments["start_image_path"])).resolve()
            if not start_image.is_file():
                return ToolResult.failure(f"start image not found: {start_image}")
        elif of_herself(arguments, context):
            # A video of HER starts from her own face (live 2026-11-11 and 2026-11-22: text only, a stranger's face)
            start_image = await self_start_image(context, str(arguments.get("prompt", "")), config)
            if start_image is None:
                return ToolResult.failure(self_identity.NO_PORTRAIT)
        workflow = build_video_workflow(
            config, str(arguments.get("prompt", "")),
            start_image_name="placeholder" if start_image else None, length=frames,
        )
        # local import: the client needs websockets, absent from a minimal install that still lists this tool
        from engine.integrations.comfyui.comfyui_client import ComfyUIError
        try:
            files = await run_comfy_workflow(context, workflow, start_image=start_image)
        except ComfyUIError as exc:          # failed, interrupted in ComfyUI or over its time: a clear state, no file
            return ToolResult.failure(NOT_MADE.format(reason=exc))
        if not files:
            return ToolResult.failure("ComfyUI produced no videos")
        converted = [await convert_webp_to_mp4(f, fps) for f in files]
        length, note = await checked_length(converted[0], video_length(config, frames), fps)
        text = f"Video generated ({length}): " + ", ".join(str(f) for f in converted) + note
        if converted[0].suffix.lower() == ".mp4":
            from engine.tools.media.video import soundtrack_for_result      # local import: video_tools imports this module

            audio_files, audio_text = await soundtrack_for_result(context, converted[0], arguments,
                                                                  default_mood=str(arguments.get("prompt", "")))
            converted, text = converted + audio_files, text + audio_text
        return ToolResult(text, files=converted)


TOO_LONG = ("Not generated: the person asked for {asked:.0f} s, and one clip of this video model lasts at most "
            "{most:.0f} s (at {fps:.0f} fps). Tell them this limit now, BEFORE generating anything, and offer a "
            "{most:.0f}-second clip, or that clip continued with extend_video to reach the length they asked.")


NOT_MADE = ("Video NOT generated: {reason}. No video file was saved; tell the person the generation did not finish "
            "and offer to run it again.")


async def checked_length(video: Path, frames: int, fps: float) -> tuple[str, str]:
    """
    (length to report, note) of a generated clip: the file itself is probed, so the length told is the one it really
    has; a file that differs from the `frames` asked by more than one frame gets a note. A clip that stayed WEBP or
    cannot be read reports the asked length, saying it was not checked.
    """
    asked = frames / fps
    if video.suffix.lower() != ".mp4":
        return f"{(frames - 1) / fps:.1f} s", "\nNote: the clip stayed WEBP; its length was not checked."
    try:
        info = await probe_media(video)
    except (VideoEditingError, OSError, ValueError) as exc:
        return f"{(frames - 1) / fps:.1f} s", f"\nNote: the length of the file could not be checked ({exc})."
    note = ""
    if abs(info.duration - asked) > 1.0 / fps + 1e-3:
        note = (f"\nNote: {frames} frames were asked ({asked:.2f} s at {fps:g} fps) but the file lasts "
                f"{info.duration:.2f} s: tell the person the real length.")
    return f"{info.duration:.2f} s, {round(info.duration * (info.fps or fps))} frames at {info.fps or fps:g} fps", note


def video_length_cap(config: dict) -> int:
    """The most frames of one clip (comfyui.video_model.max_length, else the workflow's cap)."""
    try:
        return max(1, int(config.get("max_length") or MAX_VIDEO_FRAMES))
    except (TypeError, ValueError):
        return MAX_VIDEO_FRAMES


async def self_start_image(context: ToolContext, prompt: str, video_config: dict) -> Path | None:
    """The first frame of a video of her: her face in the scene (comfyui.reference_model: a still made with her own
    image as the reference, at the video's size), else her own image itself; None = no image of her exists."""
    face = self_identity.portrait(context)
    if face is None:
        return None
    services: SettingsView = context.services
    reference = services.settings.comfyui.reference_model or {}
    if not reference.get("unet"):
        return face
    photo = await photo_style.plan_for(context, prompt, reference, of_self=True, width=video_config.get("width"),
                                       height=video_config.get("height"))     # her still, as a photo of her
    if photo is not None:
        prompt, reference = photo.prompt, photo.config
    workflow = build_reference_image_workflow(reference, SELF_PREFIX + prompt, 1,
                                              width=video_config.get("width"), height=video_config.get("height"))
    stills = await run_comfy_workflow(context, workflow, uploads={REFERENCE_UPLOAD_NODES[0]: face})
    return stills[0] if stills else face


async def convert_webp_to_mp4(path: Path, fps: float = 24.0) -> Path:
    """Converts the WEBP animation produced by ComfyUI to MP4 (more compatible); if it fails it keeps the WEBP."""
    return await ensure_mp4(path, fps)


AUDIO_FORMATS = ("mp3", "wav", "ogg")


class TextToAudioTool(Tool):
    name = "text_to_audio"
    group = "media"
    description = ("Converts a text into a spoken audio FILE (Piper voice). To answer the user aloud in the chat use "
                   "speak_replies instead.")
    input_schema = {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "Text to speak"},
            "format": {"type": "string", "enum": list(AUDIO_FORMATS), "default": "mp3", "description": "Audio format"},
            "voice": {"type": "string", "description": "Piper voice name"},
            "filename": {"type": "string", "description": "File name without extension"},
        },
        "required": ["text"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        text = str(arguments.get("text", "")).strip()
        if not text:
            return ToolResult.failure("empty text")
        audio_format = str(arguments.get("format") or "mp3").lower().lstrip(".")
        if audio_format not in AUDIO_FORMATS:
            return ToolResult.failure(f"unknown audio format {audio_format!r}: use one of {', '.join(AUDIO_FORMATS)}")
        await context.status(msg("Synthesizing the audio"))
        services: MediaBackends = context.services
        wav_bytes = await asyncio.to_thread(services.tts.synthesize, text, arguments.get("voice"))
        requested = re.sub(r"[^\w\-]+", "_", Path(str(arguments.get("filename") or "")).stem).strip("_")
        stem = requested or f"audio_{datetime.now():%Y%m%d_%H%M%S}"
        outputs = context.workspace / "outputs"
        from engine.tools.media.subtitles import unique_output
        if audio_format == "wav":
            wav_path = unique_output(outputs, stem, ".wav")                # never replaces an earlier delivery
            wav_path.write_bytes(wav_bytes)
            return ToolResult(f"Audio created: {wav_path}", files=[wav_path])
        # The intermediate WAV lives in the scratch folder (CarlEgid's own): removing it never touches a
        # same-named WAV delivered earlier in outputs/ (deletion guard)
        from engine.coding.workspace.scratch import scratch_dir
        wav_path = scratch_dir(context) / f"{stem}.wav"
        wav_path.write_bytes(wav_bytes)
        target = unique_output(outputs, stem, f".{audio_format}")
        try:
            process = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path), str(target),
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await communicate(process)                            # a stopped turn never leaves ffmpeg converting
            returncode = process.returncode
        except OSError:                                                   # ffmpeg not installed: the WAV is delivered
            returncode = None
        if returncode != 0:
            delivered = unique_output(outputs, stem, ".wav")
            shutil.move(str(wav_path), str(delivered))
            return ToolResult(f"Conversion failed, WAV audio: {delivered}", files=[delivered])
        wav_path.unlink(missing_ok=True)
        return ToolResult(f"Audio created: {target}", files=[target])


MAX_TRANSCRIBE_BYTES = 1024 * 1024 * 1024       # whole file in memory for the speech-to-text engine


class TranscribeAudioTool(Tool):
    name = "transcribe_audio"
    path_scope = "file_read"
    paths_from_process_cwd = True
    group = "media"
    description = (
        "Transcribes an audio or video file (wav, mp3, ogg, m4a, mp4...) into text with faster-whisper, saved as "
        "<name>_transcript.txt.")
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Audio / video file"},
            "language": {"type": "string", "description": "Language code ('auto': detect)"},
            "quality": QUALITY_PARAMETER,
        },
        "required": ["path"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        path = Path(os.path.expanduser(str(arguments.get("path", "")))).resolve()
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        size = path.stat().st_size
        if size > MAX_TRANSCRIBE_BYTES:
            return ToolResult.failure(f"file too large to transcribe ({size // (1024 * 1024)} MB, limit "
                                      f"{MAX_TRANSCRIBE_BYTES // (1024 * 1024)} MB): extract or cut the audio first "
                                      "(e.g. ffmpeg -i video.mp4 -vn -ac 1 -ar 16000 audio.ogg)")
        # Fast or accurate model: the user's words, else a question with an estimate for this file (ends the turn)
        decision = await decide_async(context, path, arguments.get("quality"))   # review 2026-10-29
        if decision.question is not None:
            return decision.question
        from engine.assistant.speech.model_download import ensure_speech_model

        refusal = await ensure_speech_model(context, decision.quality)    # the one-time download asks first (D80)
        if refusal:
            return ToolResult.failure(refusal)
        services: MediaBackends = context.services
        stt = services.stt
        await context.status(status_text(path, stt, decision.quality))
        language = arguments.get("language")
        options = transcribe_kwargs(decision.quality)
        # The file is read in the worker thread too: a large recording must not block the event loop
        text = await asyncio.to_thread(lambda: stt.transcribe(path.read_bytes(), None if language == "auto" else language,
                                                              **options))
        from engine.tools.media.subtitles import unique_output
        outputs = context.workspace / "outputs"
        outputs.mkdir(parents=True, exist_ok=True)
        target = unique_output(outputs, f"{path.stem}_transcript", ".txt")      # never replaces an earlier transcript
        target.write_text(text, encoding="utf-8")
        note = f"({decision.note})\n" if decision.note else ""
        return ToolResult(f"{note}Transcript (saved in {target}):\n{text}", files=[target])


MAX_MUSIC_SECONDS = 240


def lyrics_language(lyrics: str) -> str | None:
    """'it' / 'en' when the lyrics clearly are (ACE-Step 1.5 sings in the language it is told); None = configured."""
    from engine.domains.arts.writing.text import guess_language

    return guess_language(lyrics) or None


class GenerateMusicTool(Tool):
    name = "generate_music"
    group = "media"
    description = (
        "Text-to-music: a new piece (MP3) from a style text (ACE-Step model, ComfyUI); slow. Uses NO data: "
        "sonifying measurements or spectra is music_create sonify. Scores, MIDI: create_score, create_midi."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "style": {"type": "string", "description": "Genre, instruments, mood, voice, tempo, e.g. 'pop, female "
                                                       "vocals, 110 bpm'"},
            "lyrics": {"type": "string", "default": "[instrumental]",
                       "description": "Words with [verse] / [chorus], or [instrumental]"},
            "seconds": {"type": "number", "default": 60, "description": "Duration, 5-240"},
        },
        "required": ["style"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Compose a piece of music ({seconds}s): {style}",
                   seconds=arguments.get("seconds") or 60, style=arguments.get("style"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations.comfyui.workflows import build_music_workflow

        services: SettingsView = context.services
        config = services.settings.comfyui.music_model
        if not config:
            return ToolResult.failure("music model not configured (comfyui.music_model)")
        try:
            seconds = max(5.0, min(float(arguments.get("seconds") or 60), MAX_MUSIC_SECONDS))
        except (TypeError, ValueError):
            return ToolResult.failure("seconds must be a number (5-240)")
        lyrics = str(arguments.get("lyrics") or "[instrumental]")
        workflow = build_music_workflow(config, str(arguments.get("style", "")), lyrics, seconds,
                                        language=lyrics_language(lyrics))
        files = await run_comfy_workflow(context, workflow)
        if not files:
            return ToolResult.failure("ComfyUI produced no audio")
        return ToolResult("Piece of music created: " + ", ".join(str(f) for f in files), files=files)
