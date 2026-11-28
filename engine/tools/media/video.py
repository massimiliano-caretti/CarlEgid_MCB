"""
Video tools built on the image-to-video workflow (ComfyUI) and on ffmpeg (video_editing.py).

  extend_video        continues a video from its last frame, like "extend" in Grok Imagine: the last frame
                      is animated with a new prompt and the clips are joined seamlessly; several
                      extensions can be chained, each with its own prompt. Every step is a new file
                      (the original is kept).
  add_audio_to_video  soundtrack fitted to the length and mood of a video: music, ambience, or a
                      narration (Piper TTS) over a music bed with ducking. The silent version is kept.

The `audio` option is shared with generate_video (media_tools.py), which calls add_soundtrack().
"""

from __future__ import annotations

import asyncio
import math
import uuid
from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.integrations.comfyui.workflows import build_music_workflow, build_video_workflow
from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media import face_anchor, video_plan
from engine.tools.media.generation import MAX_MUSIC_SECONDS, run_comfy_workflow, video_length_cap
from engine.tools.media.video_editing import (
    AUDIO_MODES, AUDIO_PARAMETERS, VideoEditingError, audio_duration, audio_version_name, concat_continuation, ensure_mp4,
    extension_name, extract_last_frame, ffmpeg_available, generation_size, mux_soundtrack, probe_media, silent_source,
)
from engine.core.service_views import MediaBackends, SettingsView

MAX_EXTENSIONS = 5
MIN_MUSIC_SECONDS = 5
DEFAULT_MOOD = "cinematic, atmospheric"
MOOD_QUESTION = ("Describe the mood and setting of this video frame in at most 8 English words, "
                 "as tags for a soundtrack (e.g. 'calm seaside sunset, warm, peaceful'). Reply with the tags only.")

# ACE-Step is a music model: "ambience" is an ambient soundscape (pads, textures), not real sound effects
SOUNDTRACK_TAGS = {
    "music": "instrumental cinematic soundtrack, {mood}, no vocals",
    "ambience": "ambient soundscape, atmospheric textures, field recording, environmental sounds, {mood}, "
                "no melody, no drums, no vocals",
    "narration": "soft instrumental background music, {mood}, calm, low intensity, no vocals",
}


def soundtrack_tags(mode: str, mood: str) -> str:
    return SOUNDTRACK_TAGS.get(mode, SOUNDTRACK_TAGS["music"]).format(mood=(mood or DEFAULT_MOOD).strip().rstrip(".")[:200])


def music_seconds(duration: float) -> float:
    """The music is generated a little longer than the video, then cut and faded out by ffmpeg."""
    return float(max(MIN_MUSIC_SECONDS, min(MAX_MUSIC_SECONDS, math.ceil(duration) + 1)))


def extension_prompts(arguments: dict) -> list[str]:
    """`prompts` (one per extension), or `prompt` repeated `times` times."""
    prompts = arguments.get("prompts")
    if isinstance(prompts, str):
        prompts = [prompts]
    prompts = [str(p).strip() for p in (prompts or []) if str(p).strip()]
    if not prompts and str(arguments.get("prompt") or "").strip():
        try:
            times = int(arguments.get("times") or 1)
        except (TypeError, ValueError):
            times = 1
        prompts = [str(arguments["prompt"]).strip()] * max(1, times)
    return prompts[:MAX_EXTENSIONS]


async def _new_file(output: Path, work) -> None:
    """Awaits the ffmpeg step that writes `output` (a name that did not exist): a failed or stopped step leaves no
    half-written video behind."""
    try:
        await work
    except BaseException:
        output.unlink(missing_ok=True)
        raise


def normalize_audio_mode(value) -> str:
    mode = str(value or "none").strip().lower()
    return {"sfx": "ambience", "ambient": "ambience", "voice": "narration", "voiceover": "narration"}.get(mode, mode)


# ---------------------------------------------------------------------------
# Building blocks (also used by the /api/videos routes)
# ---------------------------------------------------------------------------

async def generate_clip(context: ToolContext, prompt: str, start_image: Path | None = None, length: int | None = None,
                        width: int | None = None, height: int | None = None) -> Path:
    """One clip with the image-to-video workflow, converted to MP4."""
    services: SettingsView = context.services
    config = services.settings.comfyui.video_model
    workflow = build_video_workflow(config, prompt, start_image_name="placeholder" if start_image else None,
                                    width=width, height=height, length=length)
    files = await run_comfy_workflow(context, workflow, start_image=start_image)
    if not files:
        raise VideoEditingError("ComfyUI produced no videos")
    clip = await ensure_mp4(files[0], float(config.get("fps", 24)))
    if clip.suffix.lower() != ".mp4":
        raise VideoEditingError(f"the generated clip could not be converted to MP4: {clip}")
    return clip


async def extend_video_chain(context: ToolContext, source: Path, prompts: list[str], length: int | None = None,
                             on_step=None, first_index: int = 1, total: int | None = None,
                             anchor: Path | None = None) -> list[Path]:
    """
    Chained extensions: every step animates the last frame of the previous result and joins the new
    clip to it. Returns one new file per step (the source is never modified).
    on_step(output): called after every completed step (the job journal records it: a resume starts after it).
    first_index / total: numbering of the status lines when a resumed chain starts from a later step.
    anchor: the person's own face (face_anchor.py, personality.video_face_anchor): every segment starts from the
    last frame with that face restored; None = the plain last frame, as before.
    """
    services: SettingsView = context.services
    config = services.settings.comfyui.video_model
    current = silent_source(source)          # an "_audio" version made by CarlEgid: extend its silent twin
    outputs_dir = context.workspace / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)       # a source outside the chat: the folder may not exist yet
    results: list[Path] = []
    total = total or len(prompts) + first_index - 1
    for index, prompt in enumerate(prompts, first_index):
        await context.status(msg("Extension {index} of {total}: reading the last frame", index=index, total=total))
        info = await probe_media(current)
        frame = await extract_last_frame(current, context.workspace / "scripts" / f"last_frame_{uuid.uuid4().hex[:8]}.png")
        try:
            width, height = generation_size(info.width, info.height, int(config.get("width", 832)), int(config.get("height", 480)))
            start = await face_anchor.anchored_frame(context, frame, anchor, width, height) if anchor else frame
            await context.status(msg("Extension {index} of {total}: generating the continuation", index=index, total=total))
            clip = await generate_clip(context, prompt, start, length, width, height)
        finally:
            frame.unlink(missing_ok=True)
        await context.status(msg("Extension {index} of {total}: joining the clips", index=index, total=total))
        output = extension_name(outputs_dir / f"{current.stem}.mp4")
        await _new_file(output, concat_continuation(current, clip, output))
        results.append(output)
        current = output
        if on_step is not None:
            on_step(output)
    return results


async def video_mood(context: ToolContext, video: Path) -> str:
    """Mood tags for the soundtrack, from a frame of the video described by the vision model."""
    frame = context.workspace / "scripts" / f"mood_frame_{uuid.uuid4().hex[:8]}.png"
    try:
        await extract_last_frame(video, frame)
        services: MediaBackends = context.services
        description = await services.vision.describe_path(frame, MOOD_QUESTION)
        return " ".join(str(description).split())[:200] or DEFAULT_MOOD
    except Exception:                       # the vision model is optional: a generic mood is fine
        return DEFAULT_MOOD
    finally:
        frame.unlink(missing_ok=True)


async def generate_soundtrack_music(context: ToolContext, mode: str, mood: str, duration: float) -> Path:
    services: SettingsView = context.services
    config = services.settings.comfyui.music_model
    workflow = build_music_workflow(config, soundtrack_tags(mode, mood), "[instrumental]", music_seconds(duration),
                                    filename_prefix="chatbot_llm/soundtrack")
    files = await run_comfy_workflow(context, workflow)
    if not files:
        raise VideoEditingError("ComfyUI produced no audio")
    return files[0]


async def add_soundtrack(context: ToolContext, video: Path, mode: str, narration_text: str = "", mood: str = "",
                         voice: str | None = None, keep_original_audio: bool = False) -> tuple[Path, list[str]]:
    """
    Soundtrack muxed into a NEW file '<name>_audio.mp4' (h264 + aac); `video` stays as it is.
    Returns (file, notes for the model).
    """
    mode = normalize_audio_mode(mode)
    if mode not in AUDIO_MODES or mode == "none":
        raise VideoEditingError(f"unknown audio mode: {mode} (use music, ambience or narration)")
    if mode == "narration" and not narration_text.strip():
        raise VideoEditingError("audio=narration needs narration_text")
    info = await probe_media(video)
    notes: list[str] = []
    scripts = context.workspace / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    narration = None
    services: MediaBackends = context.services
    if mode == "narration":
        await context.status(msg("Synthesizing the narration"))
        wav_bytes = await asyncio.to_thread(services.tts.synthesize, narration_text.strip(), voice)
        narration = scripts / f"narration_{uuid.uuid4().hex[:8]}.wav"
        narration.write_bytes(wav_bytes)
        spoken = await audio_duration(narration)
        if spoken + 0.4 > info.duration:
            notes.append(f"the narration lasts {spoken:.1f}s but the video {info.duration:.1f}s: its end was cut "
                         "(use a shorter text or extend the video)")
    music = None
    if services.settings.comfyui.music_model:
        if not mood:
            await context.status(msg("Choosing the mood of the soundtrack"))
            mood = await video_mood(context, video)
        await context.status(msg("Composing the soundtrack ({seconds} s)", seconds=round(info.duration)))
        music = await generate_soundtrack_music(context, mode, mood, info.duration)
        if info.duration > MAX_MUSIC_SECONDS:
            notes.append(f"the music lasts at most {MAX_MUSIC_SECONDS}s: the rest of the video has no music")
    elif mode == "narration":
        notes.append("music model not configured: narration only")
    else:
        raise VideoEditingError("music model not configured (comfyui.music_model)")
    await context.status(msg("Mixing the audio into the video"))
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    output = audio_version_name(outputs / f"{video.stem}.mp4")
    try:
        await _new_file(output, mux_soundtrack(video, output, music=music, narration=narration,
                                               keep_original_audio=keep_original_audio))
    finally:
        if narration:
            narration.unlink(missing_ok=True)
    return output, notes


async def soundtrack_for_result(context: ToolContext, video: Path, arguments: dict, default_mood: str = "") -> tuple[list[Path], str]:
    """Applies the `audio` option of generate_video/extend_video: ([new files], text for the model)."""
    mode = normalize_audio_mode(arguments.get("audio"))
    if mode == "none":
        return [], ""
    try:
        output, notes = await add_soundtrack(context, video, mode, str(arguments.get("narration_text") or ""),
                                             str(arguments.get("audio_style") or default_mood), arguments.get("voice"))
    except (VideoEditingError, OSError, FileNotFoundError) as exc:
        return [], f"\nSoundtrack NOT added: {exc}. The silent video is ready."
    text = f"\nWith audio ({mode}): {output} (silent version kept: {video})"
    return [output], text + "".join(f"\nNote: {note}" for note in notes)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def _seconds(value) -> float | None:
    try:
        seconds = float(str(value).replace(",", ".")) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None
    return seconds if seconds and seconds > 0 else None


class ExtendVideoTool(Tool):
    path_scope = "file_read"                       # source video (resolve_code_path: relative to the project)
    name = "extend_video"
    group = "media"
    description = (
        "EXTENDS a video (generated or the user's): its last frame is animated with a new English prompt "
        "(comfyui.video_model) and appended. Up to 5 extensions, one prompt each. Each step is a new "
        "<name>_extN.mp4, the original kept. Slow. With duration_seconds the first call gives the plan to tell. "
        "Soundtrack: audio."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Video to extend"},
            "prompts": {"type": "array", "items": {"type": "string"},
                        "description": "One English prompt per extension: what happens next"},
            "prompt": {"type": "string", "description": "Single prompt (no prompts), repeated `times` times"},
            "times": {"type": "integer", "default": 1, "description": "Extensions with prompt (max 5)"},
            "duration_seconds": {"type": "number", "description": "Seconds in all"},
            "of_yourself": {"type": "boolean", "description": "Of YOU"},
            "length_frames": {"type": "integer", "description": "Frames per extension"},
            **AUDIO_PARAMETERS,
        },
        "required": ["path"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        prompts = extension_prompts(arguments)
        return msg("Extend a video {count} times (long operation, uses the GPU): {prompt}",
                   count=len(prompts), prompt=" | ".join(prompts))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if not ffmpeg_available():
            return ToolResult.failure("ffmpeg is not installed")
        source = resolve_code_path(str(arguments.get("path", "")), context)
        if not source.is_file():
            return ToolResult.failure(f"video not found: {source}")
        prompts = extension_prompts(arguments)
        if not prompts:
            return ToolResult.failure("give at least one prompt for the continuation (prompts or prompt)")
        length = arguments.get("length_frames")
        asked = _seconds(arguments.get("duration_seconds"))
        if asked:                                  # a total length: segments planned and told BEFORE generating
            services: SettingsView = context.services
            config = services.settings.comfyui.video_model
            have = float((await probe_media(source)).duration or 0.0)
            cap = video_length_cap(config)
            planned = video_plan.plan(asked, have, config, length, MAX_EXTENSIONS, cap)
            if isinstance(planned, str):
                return ToolResult.failure(planned)
            count, length = planned
            if not video_plan.told_before(context, source, asked):
                return ToolResult(video_plan.plan_text(asked, have, count, length, config, MAX_EXTENSIONS, cap))
            prompts = (prompts + [prompts[-1]] * count)[:count]
        anchor = face_anchor.anchor_for(arguments, prompts, context)    # personality.video_face_anchor (off: None)
        try:
            files = await extend_video_chain(context, source, prompts, length, anchor=anchor)
        except VideoEditingError as exc:
            return ToolResult.failure(str(exc))
        info = await probe_media(files[-1])
        lines = [f"Extension {i}: {path}" for i, path in enumerate(files, 1)]
        text = (f"Video extended {len(files)} time(s), original kept ({source}).\n" + "\n".join(lines)
                + f"\nFinal duration {info.duration:.1f}s.")
        audio_files, audio_text = await soundtrack_for_result(context, files[-1], arguments, default_mood=prompts[-1])
        return ToolResult(text + audio_text, files=files + audio_files)


class AddAudioToVideoTool(Tool):
    path_scope = "file_read"
    name = "add_audio_to_video"
    group = "media"
    description = (
        "Adds a SOUNDTRACK to an existing video, fitted to its length: audio=music (instrumental, ComfyUI "
        "comfyui.music_model), ambience (ambient soundscape from the music model), narration (narration_text read "
        "by Piper over soft music that ducks under the voice). Writes a new <name>_audio.mp4; the video is kept. "
        "Music is slow (minutes). New video: generate_video."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Video file"},
            "audio": {"type": "string", "description": "music, ambience or narration"},
            "narration_text": {"type": "string", "description": "Text read aloud (audio=narration)"},
            "audio_style": {"type": "string", "description": "Music mood / genre, English (omitted: from a frame)"},
            "voice": {"type": "string", "description": "Piper voice of the narration"},
            "keep_original_audio": {"type": "boolean", "default": False, "description": "Mix the video's audio in"},
        },
        "required": ["path", "audio"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Add audio ({mode}) to the video {path}", mode=arguments.get("audio"), path=arguments.get("path"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if not ffmpeg_available():
            return ToolResult.failure("ffmpeg is not installed")
        video = resolve_code_path(str(arguments.get("path", "")), context)
        if not video.is_file():
            return ToolResult.failure(f"video not found: {video}")
        try:
            output, notes = await add_soundtrack(
                context, video, str(arguments.get("audio") or ""), str(arguments.get("narration_text") or ""),
                str(arguments.get("audio_style") or ""), arguments.get("voice"), bool(arguments.get("keep_original_audio")),
            )
        except (VideoEditingError, FileNotFoundError) as exc:
            return ToolResult.failure(str(exc))
        text = f"Video with audio: {output} (silent version kept: {video})" + "".join(f"\nNote: {n}" for n in notes)
        return ToolResult(text, files=[output])
