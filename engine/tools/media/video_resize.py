"""
resize_video (GRK-19): a video at a chosen resolution with ffmpeg, never over the original.

  resolution   480p, 720p, 1080p, 1440p or 2160p: the SHORT side of the result (a portrait video stays portrait)
  fit          keep (default): scaled to that short side, proportions kept, no bars and nothing cut
               pad: a 16:9 frame (9:16 for a portrait video) with bars where the proportions differ
               crop: the same frame filled, the edges that do not fit cut off
  The audio is copied as it is (same stream, same timing: in sync and of the same length), the frame rate and the
  file's metadata (the AI mark of a generated video among them) are kept. The result is a NEW file beside the
  original, <name>_<resolution>.mp4 (a free name if that exists), read back with ffprobe before it is reported.

target_size(width, height, short_side, fit) and filter_chain(...) are pure; the tool only runs ffmpeg.
"""

from __future__ import annotations

from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.media.video_editing import (FFMPEG, VideoEditingError, ffmpeg_available, free_name, probe_media,
                                              run_ffmpeg)

RESOLUTIONS = {"480p": 480, "720p": 720, "1080p": 1080, "1440p": 1440, "2160p": 2160}
FITS = ("keep", "pad", "crop")
TIMEOUT_S = 3600                           # a long 4K video takes minutes; the turn's Stop still ends it


def _even(value: float) -> int:
    return max(2, int(round(value / 2)) * 2)


def target_size(width: int, height: int, short_side: int, fit: str) -> tuple[int, int]:
    """The result's size: `keep` scales the short side to `short_side`; `pad` / `crop` give a 16:9 (or 9:16) frame."""
    if width <= 0 or height <= 0:
        raise ValueError("the video has no size")
    portrait = height > width
    if fit == "keep":
        ratio = (width / height) if not portrait else (height / width)
        long_side = _even(short_side * ratio)
        return (short_side, long_side) if portrait else (long_side, short_side)
    long_side = _even(short_side * 16 / 9)
    return (short_side, long_side) if portrait else (long_side, short_side)


def filter_chain(width: int, height: int, fit: str) -> str:
    """The ffmpeg -vf chain for a result of width x height (square pixels)."""
    if fit == "pad":
        return (f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")
    if fit == "crop":
        return (f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,"
                f"crop={width}:{height},setsar=1")
    return f"scale={width}:{height},setsar=1"


def command(source: Path, target: Path, width: int, height: int, fit: str) -> list[str]:
    return [FFMPEG, "-y", "-loglevel", "error", "-i", str(source), "-map", "0:v:0", "-map", "0:a?",
            "-map_metadata", "0", "-vf", filter_chain(width, height, fit),
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "copy", "-movflags", "+faststart", str(target)]


async def resize(source: Path, resolution: str, fit: str = "keep") -> tuple[Path, tuple[int, int], tuple[int, int]]:
    """The resized copy: (its path, its size, the original's size). Raises ValueError / VideoEditingError."""
    if resolution not in RESOLUTIONS:
        raise ValueError(f"resolution: one of {', '.join(RESOLUTIONS)}")
    if fit not in FITS:
        raise ValueError(f"fit: one of {', '.join(FITS)}")
    info = await probe_media(source)
    width, height = target_size(info.width, info.height, RESOLUTIONS[resolution], fit)
    target = free_name(source.with_name(f"{source.stem}_{resolution}.mp4"))
    try:
        await run_ffmpeg(command(source, target, width, height, fit), timeout_s=TIMEOUT_S)
        done = await probe_media(target)
    except BaseException:                    # failed or stopped: no half-written file left behind
        target.unlink(missing_ok=True)
        raise
    if (done.width, done.height) != (width, height) or done.has_audio != info.has_audio:
        target.unlink(missing_ok=True)
        raise VideoEditingError("the resized video did not come out as asked")
    return target, (width, height), (info.width, info.height)


class ResizeVideoTool(Tool):
    path_scope = "file_read"
    name = "resize_video"
    visual_output = "video"                     # looked at before it is told; no repair: an edit of a given file
    group = "media"
    description = (
        "Saves a COPY of a video at another resolution (a portrait video stays portrait). fit: keep (no bars), pad "
        "(16:9 with bars) or crop (16:9, edges cut). Audio and duration unchanged; the original is kept."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Video file"},
            "resolution": {"type": "string", "enum": list(RESOLUTIONS), "description": "Short side"},
            "fit": {"type": "string", "enum": list(FITS), "default": "keep", "description": "Proportions"},
        },
        "required": ["path", "resolution"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Save a {resolution} copy of the video {path}", resolution=arguments.get("resolution"),
                   path=arguments.get("path"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if not ffmpeg_available():
            return ToolResult.failure("ffmpeg is not installed")
        video = resolve_code_path(str(arguments.get("path", "")), context)
        if not video.is_file():
            return ToolResult.failure(f"video not found: {video}")
        try:
            output, size, original = await resize(video, str(arguments.get("resolution") or ""),
                                                  str(arguments.get("fit") or "keep"))
        except (ValueError, VideoEditingError) as exc:
            return ToolResult.failure(str(exc))
        upscaled = size[0] * size[1] > original[0] * original[1]
        note = ("\nNote: larger than the original: the pixels are interpolated, no detail is added."
                if upscaled else "")
        return ToolResult(f"Resized video: {output} ({size[0]}x{size[1]}, from {original[0]}x{original[1]}; "
                          f"audio and duration unchanged; original kept: {video}){note}", files=[output])
