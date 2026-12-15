"""
A closer look at a stretch of a video (A63-12): after the timeline of analyze_video, the model asks for one bounded
range ("range": "7-9", "1:05-1:12") and gets more frames of that range only, chosen where the picture changes.

  parse_range     "start-end" in seconds or mm:ss -> (start, end), None when unreadable
  range_cuts      the picture changes inside the range (ffmpeg's scene score on EVERY frame of the range: a
                  one-frame flash between two samples of the timeline is found)
  range_moments   the changes first, then even steps over the range, within the frame budget
  inspect_range   frames described by the same vision call as the timeline, the speech of the range transcribed by
                  the same speech model, every line with its time to the hundredth of a second

Budgets (settings.video): inspect_max_s seconds decoded per look (a longer range is refused, never cut silently),
inspect_max_calls model calls per look (the frames described plus one transcription). Every line comes from a decoded
frame or the transcript of the range: nothing is told of what was not decoded.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from engine.core.i18n import msg
from engine.core.platform import os_support
from engine.core.service_views import MediaBackends
from engine.tools.code.execution import run_process
from engine.tools.framework.base import ToolContext, ToolResult

_PTS = re.compile(r"pts_time:([0-9.]+)")
_TIME = re.compile(r"^\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*$")


def fine_stamp(seconds: float) -> str:
    return f"{int(seconds // 60):02d}:{seconds % 60:05.2f}"


def _seconds(text: str) -> float | None:
    match = _TIME.match(text)
    if not match:
        return None
    return int(match.group(1) or 0) * 60 + float(match.group(2))


def parse_range(text: str) -> tuple[float, float] | None:
    parts = str(text or "").replace("–", "-").split("-")
    if len(parts) != 2:
        return None
    start, end = _seconds(parts[0]), _seconds(parts[1])
    return None if start is None or end is None else (start, end)


async def range_cuts(path: Path, start: float, end: float, threshold: float, scratch: Path) -> list[float]:
    """Absolute times (s) of the picture changes between start and end; [] when ffmpeg fails."""
    report = scratch / "range_scenes.txt"
    code, _ = await run_process(
        [os_support.program("ffmpeg"), "-hide_banner", "-nostats", "-copyts", "-ss", f"{start:.3f}",
         "-t", f"{end - start:.3f}", "-i", str(path), "-an",
         "-vf", f"scale=160:-2,select='gt(scene,{threshold})',metadata=mode=print:file={report.name}",
         "-f", "null", "-"], scratch, 120)
    if code != 0 or not report.exists():
        return []
    return sorted({round(float(value), 3) for value in _PTS.findall(report.read_text(errors="replace"))
                   if start < float(value) < end})


def range_moments(start: float, end: float, cuts: list[float], budget: int) -> list[float]:
    """The changes (spread evenly when more than the budget), then even steps over the range, in time order."""
    if budget <= 0:
        return []
    if len(cuts) > budget:
        cuts = [cuts[int(index * len(cuts) / budget)] for index in range(budget)]
    steps = budget - len(cuts)
    even = [round(start + (end - start) * (index + 0.5) / steps, 3) for index in range(steps)]
    return sorted(set(cuts) | {moment for moment in even if all(abs(moment - cut) > 0.1 for cut in cuts)})


def _budgets(context: ToolContext) -> tuple[float, int, float]:
    services: MediaBackends = context.services
    video = getattr(getattr(services, "settings", None), "video", None)
    return (float(getattr(video, "inspect_max_s", 20.0)), int(getattr(video, "inspect_max_calls", 7)),
            float(getattr(video, "scene_threshold", 0.3)))


async def inspect_range(path: Path, context: ToolContext, duration: float, text: str, question: str, prompt: str,
                        has_audio: bool, requested_quality, frames_dir: Path) -> ToolResult:
    bounds = parse_range(text)
    if bounds is None:
        return ToolResult.failure(f"range not understood: {text!r} (write start-end in seconds or mm:ss, e.g. 7-9)")
    start, end = bounds
    max_s, max_calls, threshold = _budgets(context)
    if not 0 <= start < min(end, duration) or end > duration + 0.05:
        return ToolResult.failure(f"range {fine_stamp(start)}-{fine_stamp(end)} is not inside the video "
                                  f"(00:00.00-{fine_stamp(duration)})")
    end = min(end, duration)
    if end - start > max_s:
        return ToolResult.failure(f"range too long: {end - start:.1f} s, the decoding budget is {max_s:g} s per look "
                                  "(settings.video.inspect_max_s): ask for a shorter stretch")
    quality = None
    if has_audio:
        from engine.assistant.speech.transcription_quality import decide_async
        decision = await decide_async(context, path, requested_quality)
        if decision.question is not None:
            return decision.question
        quality = decision.quality
    budget = max_calls - (1 if has_audio else 0)
    if budget < 1:
        return ToolResult.failure(f"the model-call budget ({max_calls}, settings.video.inspect_max_calls) "
                                  "leaves no frame to describe")
    cuts = await range_cuts(path, start, end, threshold, frames_dir)
    moments = range_moments(start, end, cuts, budget)
    services: MediaBackends = context.services
    lines: list[tuple[float, int, str]] = []
    for index, moment in enumerate(moments):
        frame = frames_dir / f"look_{index + 1:02d}.jpg"
        await context.status(msg("Watching the video: frame {index} of {total}", index=index + 1, total=len(moments)))
        await run_process([os_support.program("ffmpeg"), "-y", "-loglevel", "error", "-ss", f"{moment:.3f}", "-i",
                           str(path), "-frames:v", "1", "-vf", "scale=768:-2", str(frame)], context.workspace, 120)
        if frame.exists():
            description = await services.vision.describe_path(frame, prompt)
            lines.append((moment, 0, f"[{fine_stamp(moment)}] SEEN: {' '.join(str(description).split())}"))
    heard = ""
    if has_audio:
        heard = await _range_speech(path, context, start, end, quality, frames_dir, lines)
    head = (f"VIDEO: {path.name}, CLOSE LOOK at {fine_stamp(start)}-{fine_stamp(end)}: {end - start:.1f} s decoded, "
            f"{len(cuts)} picture changes found, {sum(1 for line in lines if line[1] == 0)} frames described")
    body = "\n".join(line for _, _, line in sorted(lines)) or "(nothing readable)"
    parts = [head, "SEEN = a frame of the range described, SAID = speech of the range:\n" + body]
    if heard:
        parts.append(heard)
    if question:
        parts.append(f"Use this information to answer the question: {question}")
    return ToolResult("\n\n".join(parts))


async def _range_speech(path: Path, context: ToolContext, start: float, end: float, quality, scratch: Path,
                        lines: list) -> str:
    """The speech of the range added to lines with absolute times; a note when it was not transcribed."""
    from engine.assistant.speech.model_download import ensure_speech_model
    from engine.assistant.speech.transcription_quality import transcribe_kwargs

    refusal = await ensure_speech_model(context, quality)
    if refusal:
        return f"(audio not transcribed: {refusal})"
    audio = scratch / "range.wav"
    await run_process([os_support.program("ffmpeg"), "-y", "-loglevel", "error", "-ss", f"{start:.3f}", "-t",
                       f"{end - start:.3f}", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(audio)],
                      context.workspace, 120)
    if not audio.exists():
        return "(audio of the range not decoded)"
    await context.status(msg("Transcribing the audio of the video"))
    services: MediaBackends = context.services
    stt = services.stt
    options = transcribe_kwargs(quality)
    try:
        segments = await asyncio.to_thread(lambda: stt.transcribe_segments(audio.read_bytes(), None, **options))
    except Exception as exc:                        # no speech or an unusual audio format is not an error
        return f"(transcription failed: {type(exc).__name__})"
    for seg_start, _, said in segments:
        said = " ".join(said.split())
        if said:
            lines.append((start + seg_start, 1, f"[{fine_stamp(start + seg_start)}] SAID: “{said}”"))
    return ""


__all__ = ["fine_stamp", "inspect_range", "parse_range", "range_cuts", "range_moments"]
