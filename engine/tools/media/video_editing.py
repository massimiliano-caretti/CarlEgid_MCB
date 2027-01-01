"""
ffmpeg operations used by the video tools (no ComfyUI here: everything is testable with small synthetic files).

  probe_media               size, fps, duration, audio and codec of a video (ffprobe)
  ensure_mp4                animated WEBP from ComfyUI -> MP4 h264 (ffmpeg, or Pillow frames piped to ffmpeg)
  extract_last_frame        last frame of a video as PNG (start image of a continuation)
  concat_continuation       base video + continuation clip, same size/fps, first frame of the clip dropped
  mux_soundtrack            music / ambience / narration mixed (with ducking) and muxed as AAC, fitted to the video
  tag_audio_file            title / genre / comment written into an audio file (stream copy, no re-encoding)
  stream_durations          the video and audio streams' own durations (the soundtrack check)

ffmpeg and ffprobe are looked up on the PATH, like the rest of the engine.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from engine.core.platform import spawn
from engine.storage.output_names import free_file, free_sibling

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"
DEFAULT_TIMEOUT_S = 900
AUDIO_RATE = 44100
AUDIO_FORMAT = f"aformat=sample_rates={AUDIO_RATE}:channel_layouts=stereo"
MUSIC_VOLUME = 0.8                  # music alone
MUSIC_UNDER_VOICE_VOLUME = 0.55     # music bed when a narration is present (the ducking lowers it further)
NARRATION_DELAY_MS = 400
MAX_FADE_OUT_S = 2.0
FADE_IN_S = 0.3


AUDIO_MODES = ("none", "music", "ambience", "narration")
# Soundtrack parameters shared by the tools generate_video and extend_video (see video_tools.add_soundtrack). No enum
# on audio: video.normalize_audio_mode also maps aliases (sfx, voiceover...) and an unknown mode is reported by the
# soundtrack step naming the allowed ones.
AUDIO_PARAMETERS = {
    "audio": {"type": "string", "default": "none",
              "description": "none, music, ambience or narration: a soundtrack in a new <name>_audio.mp4"},
    "narration_text": {"type": "string", "description": "Text read aloud (audio=narration)"},
    "audio_style": {"type": "string", "description": "Music mood / genre, English (omitted: the prompt)"},
    "voice": {"type": "string", "description": "Piper voice of the narration"},
}


class VideoEditingError(RuntimeError):
    """An ffmpeg/ffprobe operation failed (the message is meant for the model and the logs)."""


def ffmpeg_available() -> bool:
    return bool(shutil.which(FFMPEG) and shutil.which(FFPROBE))


@dataclass
class MediaInfo:
    width: int
    height: int
    fps: float
    duration: float
    has_audio: bool
    video_codec: str = ""
    pixel_format: str = ""

    @property
    def browser_friendly(self) -> bool:
        """h264 + yuv420p: the video stream can be copied as it is into an MP4 that every browser plays."""
        return self.video_codec == "h264" and self.pixel_format == "yuv420p"


# ---------------------------------------------------------------------------
# Processes
# ---------------------------------------------------------------------------

async def run_command(args: list[str], timeout_s: float = DEFAULT_TIMEOUT_S, stdin_data: bytes | None = None) -> tuple[int, str, str]:
    """Runs a command and returns (exit code, stdout, stderr); on timeout the process is killed."""
    process = await spawn.start(                        # every ffmpeg / ffprobe step off the loop (PERF1)
        *args, stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(stdin_data), timeout=timeout_s)
    except asyncio.TimeoutError:
        await _kill(process)
        return -1, "", f"timed out after {timeout_s:.0f} s"
    except BaseException:                       # the turn was stopped: ffmpeg (its own session) must not keep running
        await _kill(process)
        raise
    return process.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


async def _kill(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:              # it ended in the meantime
            pass
    await asyncio.shield(process.wait())


async def run_ffmpeg(args: list[str], timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
    code, _, err = await run_command(args, timeout_s)
    if code != 0:
        raise VideoEditingError(f"ffmpeg failed: {err.strip()[-600:]}")


def _parse_rate(value: str | None) -> float:
    """'24/1' -> 24.0 ('0/0' or garbage -> 0)."""
    try:
        if value and "/" in value:
            num, den = value.split("/", 1)
            return float(num) / float(den) if float(den) else 0.0
        return float(value or 0)
    except ValueError:
        return 0.0


def _number(value) -> float:
    """A numeric ffprobe field ("N/A", missing or garbage -> 0)."""
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


async def probe_media(path: Path) -> MediaInfo:
    code, out, err = await run_command([FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)], 60)
    if code != 0:
        raise VideoEditingError(f"cannot read {path.name}: {err.strip()[-300:]}")
    data = json.loads(out or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        raise VideoEditingError(f"{path.name} has no video stream")
    fps = _parse_rate(video.get("avg_frame_rate")) or _parse_rate(video.get("r_frame_rate")) or 24.0
    duration = _number(video.get("duration")) or _number((data.get("format") or {}).get("duration"))
    if duration <= 0 and _number(video.get("nb_frames")) > 0:
        duration = _number(video["nb_frames"]) / fps
    return MediaInfo(
        width=int(_number(video.get("width"))), height=int(_number(video.get("height"))), fps=round(fps, 3),
        duration=duration,
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
        video_codec=str(video.get("codec_name") or ""), pixel_format=str(video.get("pix_fmt") or ""),
    )


async def stream_durations(path: Path) -> tuple[float, float]:
    """(video stream, audio stream) durations in seconds, from each stream's own header (0 = no such stream)."""
    code, out, err = await run_command([FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", str(path)], 60)
    if code != 0:
        raise VideoEditingError(f"cannot read {path.name}: {err.strip()[-300:]}")
    streams = json.loads(out or "{}").get("streams") or []

    def first(kind: str) -> float:
        return next((_number(s.get("duration")) for s in streams if s.get("codec_type") == kind), 0.0)
    return first("video"), first("audio")


async def audio_duration(path: Path) -> float:
    code, out, _ = await run_command([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], 60)
    try:
        return float(out.strip().splitlines()[-1]) if code == 0 else 0.0
    except (ValueError, IndexError):
        return 0.0


# ---------------------------------------------------------------------------
# WEBP -> MP4
# ---------------------------------------------------------------------------

def _even(value: int) -> int:
    return max(2, int(value) - int(value) % 2)


H264_OUTPUT = ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]


async def ensure_mp4(path: Path, fps: float = 24.0) -> Path:
    """
    MP4 version of a video produced by ComfyUI. ffmpeg builds older than 8 cannot decode animated
    WEBP, so on failure the frames are read with Pillow and piped to ffmpeg as raw video.
    Returns the original path if every conversion fails.
    """
    if path.suffix.lower() == ".mp4":
        return path
    target = free_name(path.with_suffix(".mp4"))   # never over (nor, on failure, deleting) an existing file
    try:
        code, _, _ = await run_command([FFMPEG, "-y", "-loglevel", "error", "-i", str(path), *H264_OUTPUT, str(target)])
        if code == 0 and target.exists() and target.stat().st_size > 0:
            return target
        target.unlink(missing_ok=True)
        if path.suffix.lower() == ".webp":
            try:
                return await webp_frames_to_mp4(path, target, fps)
            except (VideoEditingError, OSError, ValueError):
                target.unlink(missing_ok=True)
    except BaseException:                   # the turn was stopped mid-conversion: no half-written MP4 left behind
        target.unlink(missing_ok=True)
        raise
    return path


def _read_webp_frames(path: Path) -> tuple[int, int, float, list[bytes]]:
    from PIL import Image, ImageSequence

    with Image.open(path) as image:
        width, height = image.size
        durations, frames = [], []
        for frame in ImageSequence.Iterator(image):
            durations.append(frame.info.get("duration") or 0)
            frames.append(frame.convert("RGB").resize((width, height)).tobytes())
    average_ms = sum(durations) / len(durations) if durations and sum(durations) else 0
    return width, height, (1000.0 / average_ms if average_ms else 0.0), frames


async def webp_frames_to_mp4(path: Path, target: Path, fps: float = 24.0) -> Path:
    width, height, webp_fps, frames = await asyncio.to_thread(_read_webp_frames, path)
    if not frames:
        raise VideoEditingError(f"{path.name} contains no frames")
    # WEBP stores whole milliseconds per frame (24 fps -> 41/42 ms): the configured rate wins when close
    rate = fps if not webp_fps or abs(webp_fps - fps) / fps < 0.1 else round(webp_fps, 3)
    args = [FFMPEG, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}",
            "-r", f"{rate}", "-i", "-", "-vf", f"scale={_even(width)}:{_even(height)}", *H264_OUTPUT, str(target)]
    code, _, err = await run_command(args, stdin_data=b"".join(frames))
    if code != 0 or not target.exists():
        raise VideoEditingError(f"ffmpeg failed: {err.strip()[-400:]}")
    return target


# ---------------------------------------------------------------------------
# Continuation (extend from the last frame)
# ---------------------------------------------------------------------------

async def extract_last_frame(video: Path, target: Path) -> Path:
    """Last frame of the video as a PNG (lossless: it is the first frame of the continuation)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    # Fast path: decode only the last seconds; fallback: decode everything (very short or odd files)
    for seek in (["-sseof", "-3"], []):
        code, _, _ = await run_command([FFMPEG, "-y", "-loglevel", "error", *seek, "-i", str(video), "-map", "0:v:0",
                                        "-update", "1", str(target)], 300)
        if code == 0 and target.exists() and target.stat().st_size > 0:
            return target
    raise VideoEditingError(f"cannot extract the last frame of {video.name}")


def generation_size(width: int, height: int, default_width: int, default_height: int, multiple: int = 32) -> tuple[int, int]:
    """
    Size for generating the continuation: same aspect ratio as the source, about the same
    number of pixels as the configured default of the video model (an 8 GB GPU cannot do 1080p).
    """
    if width <= 0 or height <= 0:
        return default_width, default_height
    area = default_width * default_height
    gen_width = math.sqrt(area * width / height)
    gen_height = area / gen_width
    return (max(multiple, int(round(gen_width / multiple)) * multiple),
            max(multiple, int(round(gen_height / multiple)) * multiple))


def _normalize_video(width: int, height: int, fps: float) -> str:
    return (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:g},format=yuv420p")


def build_concat_command(base: Path, clip: Path, output: Path, base_info: MediaInfo, clip_duration: float,
                         drop_first_frame: bool = True, keep_audio: bool = True) -> list[str]:
    """
    ffmpeg command that appends `clip` to `base` at the size and fps of `base`.
    The first frame of the clip is the last frame of the base (image-to-video starts from it):
    it is dropped so the joint shows no frozen frame. An existing audio track of the base is kept
    and padded with silence over the continuation.
    """
    width, height, fps = _even(base_info.width), _even(base_info.height), base_info.fps or 24.0
    trim = "trim=start_frame=1," if drop_first_frame else ""
    graph = [
        f"[0:v]setpts=PTS-STARTPTS,{_normalize_video(width, height, fps)}[v0]",
        f"[1:v]{trim}setpts=PTS-STARTPTS,{_normalize_video(width, height, fps)}[v1]",
        "[v0][v1]concat=n=2:v=1:a=0[v]",
    ]
    maps = ["-map", "[v]"]
    audio_args: list[str] = ["-an"]
    if keep_audio and base_info.has_audio:
        total = base_info.duration + clip_duration
        graph.append(f"[0:a]{AUDIO_FORMAT},apad=whole_dur={total:.3f}[a]")
        maps += ["-map", "[a]"]
        audio_args = ["-c:a", "aac", "-b:a", "192k"]
    return [FFMPEG, "-y", "-loglevel", "error", "-i", str(base), "-i", str(clip),
            "-filter_complex", ";".join(graph), *maps, *H264_OUTPUT, *audio_args, str(output)]


async def concat_continuation(base: Path, clip: Path, output: Path, keep_audio: bool = True) -> Path:
    base_info = await probe_media(base)
    clip_info = await probe_media(clip)
    await run_ffmpeg(build_concat_command(base, clip, output, base_info, clip_info.duration, keep_audio=keep_audio))
    return output


# ---------------------------------------------------------------------------
# Soundtrack
# ---------------------------------------------------------------------------

def fade_out_seconds(duration: float) -> float:
    return round(min(MAX_FADE_OUT_S, max(0.0, duration) / 4), 3)


def metadata_args(metadata: dict[str, str] | None) -> list[str]:
    """ffmpeg -metadata arguments, each value on one line (no empty tag is written)."""
    args: list[str] = []
    for key, value in (metadata or {}).items():
        text = " ".join(str(value or "").split())[:500]
        if text:
            args += ["-metadata", f"{key}={text}"]
    return args


async def tag_audio_file(path: Path, metadata: dict[str, str]) -> Path:
    """
    Writes title / genre / comment into an audio file in place (stream copy, no re-encoding). The tags the generator
    left (ComfyUI writes its whole workflow) are replaced by these: only coherent metadata stays.
    """
    temporary = path.with_name(f".{path.stem}.tagging{path.suffix}")
    try:
        await run_ffmpeg([FFMPEG, "-y", "-loglevel", "error", "-i", str(path), "-map", "0", "-c", "copy",
                          "-map_metadata", "-1", *metadata_args(metadata), str(temporary)], 120)
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return path


def build_soundtrack_command(video: Path, output: Path, duration: float, music: Path | None = None,
                             narration: Path | None = None, original_audio: bool = False,
                             copy_video: bool = True, metadata: dict[str, str] | None = None) -> list[str]:
    """
    ffmpeg command that mixes the soundtrack and muxes it with the video stream of `video`.
      - every source is padded/trimmed to exactly `duration` (the length of the video)
      - with a narration the music is ducked under the voice (sidechaincompress keyed by the voice)
      - short fade in, fade out over the last seconds, limiter against clipping
      - output: the video stream (copied when already h264/yuv420p) + AAC, with `metadata` (title, genre, comment)
    """
    if not (music or narration or original_audio):
        raise ValueError("no audio source")
    inputs = ["-i", str(video)]
    graph: list[str] = []
    beds: list[str] = []
    fit = f"apad,atrim=0:{duration:.3f},asetpts=PTS-STARTPTS"
    if original_audio:
        graph.append(f"[0:a]{AUDIO_FORMAT},{fit}[orig]")
        beds.append("[orig]")
    music_label = voice_label = None
    if music:
        index = len(inputs) // 2
        inputs += ["-i", str(music)]
        volume = MUSIC_UNDER_VOICE_VOLUME if narration else MUSIC_VOLUME
        graph.append(f"[{index}:a]{AUDIO_FORMAT},{fit},volume={volume}[music]")
        music_label = "[music]"
    if narration:
        index = len(inputs) // 2
        inputs += ["-i", str(narration)]
        graph.append(f"[{index}:a]{AUDIO_FORMAT},adelay={NARRATION_DELAY_MS}:all=1,{fit}[voice]")
        voice_label = "[voice]"
    if music_label and voice_label:
        graph.append("[voice]asplit=2[voice_mix][voice_key]")
        graph.append("[music][voice_key]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=400[ducked]")
        beds += ["[ducked]", "[voice_mix]"]
    else:
        beds += [label for label in (music_label, voice_label) if label]
    fade = fade_out_seconds(duration)
    finish = f"afade=t=in:d={FADE_IN_S}" + (f",afade=t=out:st={duration - fade:.3f}:d={fade}" if fade > 0 else "") + ",alimiter=limit=0.95"
    if len(beds) > 1:
        graph.append(f"{''.join(beds)}amix=inputs={len(beds)}:duration=longest:normalize=0,{finish}[aout]")
    else:
        graph.append(f"{beds[0]}{finish}[aout]")
    video_args = ["-c:v", "copy", "-movflags", "+faststart"] if copy_video else H264_OUTPUT
    return [FFMPEG, "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(graph),
            "-map", "0:v:0", "-map", "[aout]", *video_args, "-c:a", "aac", "-b:a", "192k", "-ar", str(AUDIO_RATE),
            *metadata_args(metadata), "-t", f"{duration:.3f}", str(output)]


async def mux_soundtrack(video: Path, output: Path, music: Path | None = None, narration: Path | None = None,
                         keep_original_audio: bool = False, metadata: dict[str, str] | None = None) -> Path:
    info = await probe_media(video)
    await run_ffmpeg(build_soundtrack_command(video, output, info.duration, music=music, narration=narration,
                                              original_audio=keep_original_audio and info.has_audio,
                                              copy_video=info.browser_friendly, metadata=metadata))
    return output


# ---------------------------------------------------------------------------
# File names
# ---------------------------------------------------------------------------

_SUFFIXES = re.compile(r"(?:_ext(\d+))?(?:_audio\d*)?$")
_AUDIO_SUFFIX = re.compile(r"_audio\d*$")


free_name = free_sibling              # `path`, or <stem>_2, <stem>_3... next to it: an existing file is never replaced


def silent_source(path: Path) -> Path:
    """For a '<name>_audio.mp4' (or _audio2...) made by add_audio, the silent '<name>.mp4' next to it (if it still exists)."""
    match = _AUDIO_SUFFIX.search(path.stem)
    if match:
        sibling = path.with_name(path.stem[: match.start()] + path.suffix)
        if sibling.is_file():
            return sibling
    return path


def extension_name(path: Path) -> Path:
    """'clip.mp4' -> 'clip_ext1.mp4', 'clip_ext1.mp4' -> 'clip_ext2.mp4' (never overwrites an existing file)."""
    match = _SUFFIXES.search(path.stem)
    root = path.stem[: match.start()] if match else path.stem
    number = int(match.group(1)) + 1 if match and match.group(1) else 1
    while (candidate := path.with_name(f"{root}_ext{number}.mp4")).exists():
        number += 1
    return candidate


def audio_version_name(path: Path) -> Path:
    match = _AUDIO_SUFFIX.search(path.stem)
    stem = path.stem[: match.start()] if match else path.stem
    return free_file(path.parent, f"{stem}_audio", ".mp4", separator="", mkdir=False)
